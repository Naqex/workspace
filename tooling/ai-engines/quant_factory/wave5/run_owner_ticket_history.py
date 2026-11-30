"""Replay approved wallet cases with per-ticket observation and exact monetary parity."""

from __future__ import annotations

import argparse
import hashlib
import inspect
import io
import json
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import zstandard as zstd
from quant_core.io_utils import atomic_write_text, sha256_file

from quant_factory.wave5 import owner_budget_inputs as inputs
from quant_factory.wave5.owner_budget_simulator import replay_wallet, validate_replay_inputs
from quant_factory.wave5.owner_ticket_history import (
    FIELDS,
    STATUSES,
    history_replay,
    instrument_source,
    summarize_history,
)
from quant_factory.wave5.run_owner_speed_comparison import OUT as SOURCE
from quant_factory.wave5.run_owner_speed_comparison import read_paths
from quant_factory.wave5.spectrum_mc_kernel import make_block_bootstrap_indices

OUT = inputs.RUNTIME / "owner-budget-sequences"


def run(*, max_groups: int | None = None) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    result_path = SOURCE / "results.json"
    result = json.loads(result_path.read_bytes())
    if (
        not result.get("complete")
        or not result.get("cross_cost_verified")
        or result["holdout_rows_analysed"]
        or result["order_send_count"]
    ):
        raise ValueError("Unverified source comparison")
    for name, digest in result["source_sha256"].items():
        if sha256_file(Path(__file__).with_name(name)) != digest:
            raise ValueError("Pinned source changed")
    meta, arrays = inputs.load_inputs(out=SOURCE)
    if result["inputs_sha256"] != meta["arrays_sha256"] or result["variants"] != meta["variants"]:
        raise ValueError("Input/result binding drift")
    p = result["protocol"]
    horizon, n_paths = p["horizon_trading_days"], p["paths"][-1]
    if not 0 < horizon < 32768:
        raise ValueError("Unsupported history horizon")
    indices = make_block_bootstrap_indices(
        len(meta["days"]), horizon=horizon, n_paths=n_paths, block_len=p["bootstrap_block_days"], seed=p["seeds"][-1]
    )
    sources = {
        name: sha256_file(Path(__file__).with_name(name))
        for name in ("owner_ticket_history.py", "run_owner_ticket_history.py")
    }
    generated = instrument_source(inspect.getsource(replay_wallet.py_func))
    protocol = {
        "schema": "owner-ticket-history-protocol-v1",
        "source_results_sha256": sha256_file(result_path),
        "source_execution_sha256": result["source_sha256"],
        "observer_source_sha256": sources,
        "generated_source_sha256": hashlib.sha256(generated.encode()).hexdigest(),
        "inputs_sha256": meta["arrays_sha256"],
        "paths": n_paths,
        "horizon_trading_days": horizon,
        "seed": p["seeds"][-1],
        "block_days": p["bootstrap_block_days"],
        "fields": FIELDS,
        "statuses": STATUSES,
        "retirement_reason": {0: "not_retired", 1: "firm_breach", 2: "internal_static_stop"},
        "ordering": "Immutable purchase ordinal; same-day ties follow canonical slot admission order; "
        "never completion order",
        "patterns": "First three purchased tickets at36m: P=passed both phases (including later funded loss), "
        "F=failed P1/P2, W=pending P1/P2; omitted tail=not purchased",
        "censoring": "Pending is never failure; pending interrupts consecutive failure runs",
        "denominators": "Pattern percentages use all10000 paths of this case. Owner event percentages overlap; "
        "ticket means are counts per path, not ticket win rates",
        "parity": "Every replay must equal all18 original raw columns exactly before publication; "
        "no new strategy/optimizer",
        "scope": "Consumed2018-2024 only; frozen signals/sizing/costs/admissions, "
        "shared market path, no holdout or broker",
    }
    encoded = json.dumps(protocol, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    digest = hashlib.sha256(encoded.encode()).hexdigest()
    path = OUT / "results.json"
    document = {
        "schema": "owner-ticket-history-v1",
        "protocol_sha256": digest,
        "protocol": protocol,
        "groups": [],
        "complete": False,
        "holdout_rows_analysed": 0,
        "order_send_count": 0,
        "spend_vnd": 0,
    }
    if path.exists():
        document = json.loads(path.read_bytes())
        if document["protocol_sha256"] != digest:
            raise ValueError("Cannot resume changed history protocol")
    atomic_write_text(OUT / "instrumented_replay.py", generated)
    atomic_write_text(OUT / "protocol.json", encoded)
    done = {(g["budget"], g["sale"], g["friction"]) for g in document["groups"]}
    started = time.monotonic()
    replay = history_replay()
    warmed = False
    for group in result["groups"]:
        key = group["budget"], group["sale"], group["friction"]
        if key in done:
            saved = next(g for g in document["groups"] if (g["budget"], g["sale"], g["friction"]) == key)
            if sha256_file(OUT / "raw" / saved["history_file"]) != saved["history_sha256"]:
                raise ValueError("Resume archive drift")
            continue
        values = read_paths(group)
        friction = group["friction"]
        net, dd, flag = (arrays[f"{k}_{friction}"] for k in ("net", "dd", "flag"))
        c, policy, dp = arrays["contracts"], arrays["policies"], arrays["dp"]
        wallet = group["budget"] * 1e6 / result["fx"]

        def observe(
            row, values=values, account=(c, policy, dp, net, dd, flag), wallet=wallet, sale=group["sale"], key=key
        ):
            c, policy, dp, net, dd, flag = account
            old = values[row["id"]]
            capacity = int(old[:, 9].max())
            if not row["plan"]:
                history = np.zeros((n_paths, 0, 5), dtype=np.int16)
            else:
                plan = np.array(row["plan"], dtype=np.int32)
                validate_replay_inputs(
                    indices,
                    (c, policy, dp, net, dd, flag),
                    plan,
                    wallet,
                    sale,
                    row["opening"],
                    row["reinvest"],
                    row["reserve"],
                )
                fresh, history = replay(
                    indices,
                    net,
                    dd,
                    flag,
                    c,
                    policy,
                    dp,
                    plan,
                    wallet,
                    sale,
                    row["opening"],
                    row["reinvest"],
                    row["reserve"],
                    True,
                    capacity,
                )
                if not np.array_equal(fresh, old):
                    raise ValueError(f"Monetary replay drift: {key} {row['id']} max={np.max(np.abs(fresh - old))}")
            return row["id"], history, summarize_history(history, old, horizon)

        if not warmed:
            row = next(r for r in group["rows"] if r["plan"])
            plan = np.array(row["plan"], dtype=np.int32)
            replay(
                indices[:1],
                net,
                dd,
                flag,
                c,
                policy,
                dp,
                plan,
                wallet,
                group["sale"],
                row["opening"],
                row["reinvest"],
                row["reserve"],
                True,
                int(values[row["id"]][:, 9].max()),
            )
            warmed = True
        with ThreadPoolExecutor(max_workers=2) as pool:
            observed = list(pool.map(observe, group["rows"]))
        buffer = io.BytesIO()
        np.savez(buffer, **{ident: history for ident, history, _ in observed})
        folder = OUT / "raw"
        folder.mkdir(exist_ok=True)
        archive = folder / f"{group['budget']}-{int(group['sale'])}-{friction}.npz.zst"
        archive.write_bytes(zstd.ZstdCompressor(level=3, threads=2).compress(buffer.getvalue()))
        archive.with_suffix(".zst.sha256").write_text(sha256_file(archive) + "\n")
        document["groups"].append(
            {
                "budget": group["budget"],
                "sale": group["sale"],
                "friction": friction,
                "history_file": archive.name,
                "history_sha256": sha256_file(archive),
                "rows": [{"id": ident, **summary} for ident, _, summary in observed],
                "monetary_parity": "EXACT_ALL18",
            }
        )
        atomic_write_text(path, json.dumps(document, ensure_ascii=False, indent=2, allow_nan=False) + "\n")
        print(
            f"history {len(document['groups'])}/36 {key} cases={len(observed)} "
            f"elapsed={time.monotonic() - started:.1f}s",
            flush=True,
        )
        if max_groups and len(document["groups"]) >= max_groups:
            break
    if sha256_file(result_path) != protocol["source_results_sha256"] or any(
        sha256_file(Path(__file__).with_name(name)) != value for name, value in sources.items()
    ):
        raise ValueError("History sources changed during run")
    document["complete"] = len(document["groups"]) == len(result["groups"])
    atomic_write_text(path, json.dumps(document, ensure_ascii=False, indent=2, allow_nan=False) + "\n")
    if document["complete"]:
        packed = OUT / "results.json.zst"
        packed.write_bytes(zstd.ZstdCompressor(level=3, threads=2).compress(path.read_bytes()))
        packed.with_suffix(".zst.sha256").write_text(sha256_file(packed) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--max-groups", type=int, help="Bounded pilot; incomplete output cannot be published")
    args = parser.parse_args()
    run(max_groups=args.max_groups)
