"""Bounded cash-policy comparison with explicit unresolved native-parity gate.

Uses sealed consumed event arrays only; never loads MT5 or downloads quotes.
The opt-in risk view corrects source constants without rewriting frozen tapes.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import io
import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import zstandard as zstd

from quant_factory.wave5.owner_event_inputs import load
from quant_factory.wave5.owner_event_wallet import replay_event_wallet
from quant_factory.wave5.run_owner_event_study import summarize
from quant_factory.wave5.spectrum_mc_kernel import make_block_bootstrap_indices

ROOT = Path(__file__).resolve().parents[4]
OUT = ROOT / ".runtime/offensive5/owner-event-repair/qualification/wallet-parity-20261208"
SIGNALS = ROOT / "tooling/ai-engines/exports/Include/Naqex_Signals_7E.mqh"
PARENT = ROOT / "tooling/ai-engines/quant_factory/offensive3/m1_v103_sprint_optimizer.py"


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def risk_mapping(source_text, native_text):
    """Read literal weights and unique engine comments; no execution of source text."""
    assignments = {}
    for node in ast.parse(source_text).body:
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            if node.target.id in ("CORE7_BASE_RISK_FRAC", "ENGINE_ASSET_MAP"):
                assignments[node.target.id] = ast.literal_eval(node.value)
    native = re.findall(r"m_baseRisk\[(\d+)\]\s*=\s*([0-9.]+)\s*;\s*//\s*(E[1-7]_\w+)", native_text)
    if len(native) != 7 or len({x[2] for x in native}) != 7:
        raise ValueError("Expected exactly7 unique frozen native core weights")
    old = assignments["CORE7_BASE_RISK_FRAC"]
    assets = assignments["ENGINE_ASSET_MAP"]
    if set(old) != {x[2] for x in native} or set(assets) != set(old):
        raise ValueError("Engine identity differs across source constants")
    ids = {"USDJPY": 0, "GBPUSD": 1, "US100": 2, "EURJPY": 3}
    rows = []
    for _, pct, engine in native:
        before, after = float(old[engine]), float(pct) / 100.0
        if not np.isfinite([before, after]).all() or not 0 < before < 1 or not 0 < after < 1:
            raise ValueError("Invalid risk constant")
        rows.append(
            {"engine": engine, "asset_id": ids[assets[engine]], "parent_fraction": before, "native_fraction": after}
        )
    return rows


def native_risk_view(trades, mapping):
    if not isinstance(trades, np.ndarray) or trades.ndim != 2 or trades.shape[1] != 20 or not np.isfinite(trades).all():
        raise ValueError("Expected finite20column admitted trade array")
    result = trades.copy()
    admitted = np.zeros(len(trades), dtype=bool)
    changes = []
    targets = {}
    for row in mapping:
        key = (row["asset_id"], row["parent_fraction"])
        if key in targets and targets[key] != row["native_fraction"]:
            raise ValueError("Packed rows cannot distinguish engines with different native risks")
        targets[key] = row["native_fraction"]
    for (asset, old), new in targets.items():
        mask = (trades[:, 0] == asset) & (trades[:, 2] == old)
        admitted |= mask
        result[mask, 2] = new
        if old != new:
            changes.append({"asset_id": asset, "old_fraction": old, "new_fraction": new, "rows": int(mask.sum())})
    if not admitted.all():
        raise ValueError("Unrecognized packed engine/risk identity")
    return result, changes


def policies():
    return [
        {"id": name, "profile": profile, "initial_tickets": initial, "exam_cap": cap, "timing": timing}
        for profile in ("T3_BALANCED_EV", "C10_NEWS_ON")
        for name, initial, cap, timing in (
            ("single", 1, 1, 0),
            ("two_now_one_sale", 2, 2, 0),
            ("second_at_p2", 1, 2, 1),
            ("second_after_cash", 1, 2, 2),
            ("up_to_four", 1, 4, 0),
        )
    ]


def run(paths=64, horizon=504, register_only=False, output=None):
    meta, arrays = load()
    if type(paths) is not int or not 1 <= paths <= 1024 or horizon != 504:
        raise ValueError("Fixed bounded24month study only")
    mapping = risk_mapping(PARENT.read_text(encoding="utf8"), SIGNALS.read_text(encoding="utf8"))
    corrected, delta = native_risk_view(arrays["trade_meta"], mapping)
    folder = OUT / "cash-study" if output is None else Path(output).resolve()
    if not folder.resolve().is_relative_to(OUT.resolve()):
        raise ValueError("Study output must stay within its private evidence root")
    folder.mkdir(exist_ok=True)
    protocol = {
        "schema": "owner-wallet-review-v1",
        "budget_vnd": 15000000,
        "max_net_pocket_loss_vnd": 10000000,
        "initial_sale_tickets": 1,
        "reinvest": 0.4,
        "recoup": False,
        "next_package": 10000,
        "policies": policies(),
        "cost_factors": [1.0, 1.5],
        "paths": paths,
        "horizon_days": horizon,
        "seed": 2026120801,
        "block_days": 5,
        "fx_scenario_vnd_per_usd": meta["fx"],
        "pricing_status": "FROZEN_HISTORICAL_SCENARIO_NOT_CURRENT_CHECKOUT_VERIFIED",
        "parent_inputs_sha256": meta["arrays_sha256"],
        "signals_sha256": sha(SIGNALS),
        "source_sha256": {
            p.name: sha(p)
            for p in (
                Path(__file__),
                Path(__file__).with_name("owner_event_wallet.py"),
                Path(__file__).with_name("owner_event_kernel.py"),
            )
        },
        "risk_delta": delta,
        "scenarios": (
            "Native risk constants on parent candidate/path pack; "
            "extra parent-risk single-ticket controls for sensitivity."
        ),
        "gate": "FULL_NATIVE_PARITY_NOT_ESTABLISHED; no investment-ready winner or calibrated pass probability",
        "native_candidate_gap_2024": {"packed_candidates": 426, "native_accepted_per_profile": 469},
        "sampling": (
            "Shared5day block resampling of consumed2018-2024; "
            "two accounts share the same market path, not independent trials."
        ),
        "scope_limits": meta["limits"],
        "holdout_rows_analysed": 0,
        "order_send_count": 0,
        "spend_vnd": 0,
    }
    p = folder / "protocol.json"
    if p.exists() and json.loads(p.read_bytes()) != protocol:
        raise ValueError("Registered study changed")
    p.write_text(json.dumps(protocol, indent=2), encoding="utf8")
    if register_only:
        print("REGISTERED_ONLY_NO_OUTCOMES", flush=True)
        return
    if (folder / "results.json").exists():
        raise ValueError("Completed study exists; do not rerun")
    idx = make_block_bootstrap_indices(
        len(meta["days"]), horizon=horizon, n_paths=paths, seed=protocol["seed"], block_len=5
    )
    jobs = [(p, f, "native_risk") for p in policies() for f in (1.0, 1.5)]
    jobs += [(p, f, "parent_risk") for p in policies() if p["id"] == "single" for f in (1.0, 1.5)]
    started = time.monotonic()

    def one(job):
        policy, friction, view = job
        vi = meta["variants"].index({"profile": policy["profile"], "capital_usd": 10000})
        trades = corrected if view == "native_risk" else arrays["trade_meta"]
        v, m, e = replay_event_wallet(
            idx,
            arrays["contracts"],
            arrays["profiles"],
            arrays["day_meta"],
            trades,
            arrays["marks"],
            vi,
            vi,
            15e6 / meta["fx"],
            policy["initial_tickets"],
            1,
            policy["exam_cap"],
            policy["timing"],
            0.4,
            False,
            friction,
            max_loss_usd=10e6 / meta["fx"],
        )
        if np.min(e[:, 0]) < -10e6 / meta["fx"] - 1e-7:
            raise ValueError("Pocket loss cap violated")
        # The24month view must not treat unobserved months25-36 as new evidence.
        metrics = summarize(v, m, e, meta["fx"])
        metrics.pop("36", None)
        metrics.pop("first_payout_capped_months", None)
        observed = v[:, 6] > 0
        metrics["first_cash_observed_pct"] = float(observed.mean() * 100.0)
        metrics["median_first_cash_months_conditional"] = (
            float(np.median(v[observed, 6]) / 21.0) if observed.any() else None
        )
        metrics["no_cash_by24_pct"] = float((~observed).mean() * 100.0)
        raw = io.BytesIO()
        np.savez(raw, values=v, monthly=m[:, :24], extra=e)
        name = f"{policy['profile']}-{policy['id']}-{friction}-{view}.npz.zst"
        artifact = folder / name
        artifact.write_bytes(zstd.ZstdCompressor(level=3).compress(raw.getvalue()))
        return {
            **policy,
            "friction": friction,
            "risk_view": view,
            **metrics,
            "raw_file": name,
            "raw_sha256": sha(artifact),
        }

    rows = []
    # Compile once before sharing the admitted, read-only market arrays.
    rows.append(one(jobs[0]))
    print("FINISHED1/" + str(len(jobs)), flush=True)
    with ThreadPoolExecutor(max_workers=2) as pool:
        for row in pool.map(one, jobs[1:]):
            rows.append(row)
            status = {"completed": len(rows), "total": len(jobs), "elapsed_seconds": time.monotonic() - started}
            (folder / "progress.json").write_text(json.dumps(status), encoding="utf8")
            print(json.dumps(status), flush=True)
    result = {
        "protocol": protocol,
        "rows": rows,
        "elapsed_seconds": time.monotonic() - started,
        "status": "CONDITIONAL_MODEL_COMPARISON_NOT_NATIVE_QUALIFIED",
    }
    (folder / "results.json").write_text(json.dumps(result, indent=2), encoding="utf8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--paths", type=int, default=64)
    parser.add_argument("--register-only", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if os.name == "nt":
        import ctypes

        ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x4000)
    run(paths=args.paths, register_only=args.register_only, output=args.output)
