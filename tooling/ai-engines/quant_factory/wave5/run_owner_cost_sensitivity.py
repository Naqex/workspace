"""Fixed T3/C10 cost response on the corrected, already-consumed event paths."""

from __future__ import annotations

import io
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import zstandard as zstd
from quant_core.io_utils import atomic_write_json, sha256_file

from quant_factory.wave5.owner_event_inputs import OUT, load
from quant_factory.wave5.owner_event_wallet import replay_event_wallet
from quant_factory.wave5.owner_execution_qualification import FACTORS, PROFILES, QUAL, register, require
from quant_factory.wave5.run_owner_event_study import summarize
from quant_factory.wave5.spectrum_mc_kernel import make_block_bootstrap_indices


def fixed_control(row):
    return (
        row["budget_m_vnd"] == 10
        and row["exam_cap"] == 2
        and row["initial_tickets"] == 2
        and row["initial_sale_tickets"] == 2
        and row["reinvest"] == 0.4
        and not row["recoup"]
        and row["timing"] == 0
        and row["next_package"] == 10000
        and row["profile"] in PROFILES
    )


def run():
    os.environ.setdefault("NUMBA_NUM_THREADS", "1")
    if os.name == "nt":
        import ctypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.GetCurrentProcess.restype = ctypes.c_void_p
        kernel.SetPriorityClass.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        kernel.SetPriorityClass.restype = ctypes.c_int
        require(bool(kernel.SetPriorityClass(kernel.GetCurrentProcess(), 0x4000)), "BelowNormal required")
    protocol = register()
    output = QUAL / "cost"
    output.mkdir(exist_ok=True)
    require(not (output / "results.json").exists(), "cost study already complete; do not overwrite")
    source_hash = sha256_file(Path(__file__))
    registration = {"protocol_sha256": sha256_file(QUAL / "protocol.json"), "runner_sha256": source_hash}
    registration_path = output / "registration.json"
    if registration_path.exists():
        require(json.loads(registration_path.read_bytes()) == registration, "cost runner drift; new attempt required")
    else:
        atomic_write_json(registration_path, registration)
    meta, a = load()
    idx = make_block_bootstrap_indices(
        len(meta["days"]),
        horizon=protocol["horizon"],
        n_paths=protocol["paths"],
        seed=protocol["seed"],
        block_len=protocol["block_len"],
    )
    parent = json.loads((OUT / "study/results.json").read_bytes())
    folder = output / "raw"
    folder.mkdir(exist_ok=True)
    started = time.monotonic()

    def one(job):
        profile, friction = job
        target = folder / f"{profile}-{friction:g}.npz.zst"
        reused = None
        if friction in (1.0, 1.5):
            peers = [
                r for r in parent["rows"] if fixed_control(r) and r["profile"] == profile and r["friction"] == friction
            ]
            require(len(peers) == 1, "audited endpoint missing or ambiguous")
            peer = peers[0]
            source = OUT / "study/confirmed" / peer["raw_file"]
            require(sha256_file(source) == peer["raw_sha256"], "endpoint archive drift")
            packed = source.read_bytes()
            reused = str(source.relative_to(OUT))
        elif target.exists():
            packed = target.read_bytes()
        else:
            variant = meta["variants"].index({"profile": profile, "capital_usd": 10000})
            v, m, e = replay_event_wallet(
                idx,
                a["contracts"],
                a["profiles"],
                a["day_meta"],
                a["trade_meta"],
                a["marks"],
                variant,
                variant,
                1e7 / meta["fx"],
                2,
                2,
                2,
                0,
                0.4,
                False,
                friction,
            )
            require(np.min(e[:, 0]) >= -1e7 / meta["fx"] - 1e-7, "cash loss budget violated")
            buf = io.BytesIO()
            np.savez(buf, values=v, monthly=m, extra=e)
            packed = zstd.ZstdCompressor(level=3, threads=1).compress(buf.getvalue())
            target.write_bytes(packed)
        with np.load(io.BytesIO(zstd.ZstdDecompressor().decompress(packed)), allow_pickle=False) as raw:
            v, m, e = raw["values"], raw["monthly"], raw["extra"]
            stats = summarize(v, m, e, meta["fx"])
        if reused:
            for month in ("12", "24", "36"):
                require(stats[month] == peer[month], "reused endpoint summary mismatch")
            rawfile, digest = reused, peer["raw_sha256"]
        else:
            rawfile, digest = str(target.relative_to(QUAL)), sha256_file(target)
        return {
            "profile": profile,
            "friction": friction,
            **stats,
            "raw_file": rawfile,
            "raw_sha256": digest,
            "reused_parent": reused is not None,
        }

    jobs = [(p, f) for p in PROFILES for f in FACTORS]
    # Endpoints reuse their audited archives; first new job compiles serially.
    rows = [one(jobs[0])]
    with ThreadPoolExecutor(max_workers=2) as pool:
        for i, row in enumerate(pool.map(one, jobs[1:]), 2):
            rows.append(row)
            atomic_write_json(
                output / "progress.json", {"done": i, "total": len(jobs), "elapsed_seconds": time.monotonic() - started}
            )
            print(
                json.dumps({"done": i, "total": len(jobs), "profile": row["profile"], "cost": row["friction"]}),
                flush=True,
            )
    require(source_hash == sha256_file(Path(__file__)), "cost source changed while running")
    result = {
        "complete": True,
        "protocol_sha256": sha256_file(QUAL / "protocol.json"),
        "registration": registration,
        "rows": rows,
        "fx": meta["fx"],
        "grid_note": "Observed grid points only; no interpolation, monotonicity or future-probability claim",
        "whole_ea_parity_certified": False,
        "holdout_rows_analysed": 0,
        "order_send_count": 0,
        "spend_vnd": 0,
        "elapsed_seconds": time.monotonic() - started,
    }
    atomic_write_json(output / "results.json", result)
    packed = output / "results.json.zst"
    packed.write_bytes(zstd.ZstdCompressor(level=3, threads=1).compress((output / "results.json").read_bytes()))
    (Path(str(packed) + ".sha256")).write_text(sha256_file(packed) + "\n", encoding="ascii")
    print(json.dumps({"complete": True, "cases": len(rows), "elapsed_seconds": result["elapsed_seconds"]}), flush=True)
    return result


if __name__ == "__main__":
    run()
