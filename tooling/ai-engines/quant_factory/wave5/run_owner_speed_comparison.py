"""Extend the audited wallet comparison to all eight frozen risk schedules.

Reuse verified old paths; measure new schedules under the same market paths and
fee rules. Aggressive schedules remain research-only, including in the ranking.
"""

from __future__ import annotations

import hashlib
import io
import itertools
import json
import time
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import zstandard as zstd
from quant_core.io_utils import sha256_file

from quant_factory.wave5 import owner_budget_inputs as inputs
from quant_factory.wave5 import run_owner_budget as base
from quant_factory.wave5.spectrum_mc_kernel import make_block_bootstrap_indices

OUT = inputs.RUNTIME / "owner-budget-speeds"
SCHEDULES = inputs.SCHEDULES + ("C00", "T1_ULTRA_SAFE", "T4_TURBO_FAST", "T5_MAX_THROTTLE_YOLO")
RESEARCH = ("T4_TURBO_FAST", "T5_MAX_THROTTLE_YOLO")


def extension_candidates(contracts, wallet, sale):
    return [
        item
        for item in base.candidates(contracts, wallet, sale)
        if max(item["plan"]) >= 20
        and (
            len(item["plan"]) == 1
            or item["plan"][0] // 5 == item["plan"][1] // 5
            or contracts[item["plan"][0], 0] == contracts[item["plan"][1], 0]
        )
    ]


def matched_controls(contracts, wallet, sale):
    controls = []
    for v in range(len(contracts)):
        for opening in (0, 1, 2) if contracts[v, 0] == 10000 else (0,):
            plan = [v]
            bought, fees, cash = base.preview(plan, contracts, wallet, sale, opening, False)
            if not bought:
                continue
            controls.append(
                {
                    "id": f"{v}:o{opening}:i0.4:r0",
                    "plan": plan,
                    "opening": opening,
                    "reinvest": 0.4,
                    "reserve": False,
                    "initial_variants": bought,
                    "initial_fees": fees,
                    "initial_cash": cash,
                }
            )
    return controls


def save_paths(group, values):
    folder = OUT / "confirmed"
    folder.mkdir(exist_ok=True)
    path = folder / f"{group['budget']}-{int(group['sale'])}-{group['friction']}.npz.zst"
    stream = io.BytesIO()
    np.savez(stream, **values)
    path.write_bytes(zstd.ZstdCompressor(level=3, threads=2).compress(stream.getvalue()))
    group["path_file"], group["path_sha256"] = path.name, sha256_file(path)


def read_paths(group):
    path = OUT / "confirmed" / group["path_file"]
    if sha256_file(path) != group["path_sha256"]:
        raise ValueError("Speed path digest drift")
    with np.load(io.BytesIO(zstd.ZstdDecompressor().decompress(path.read_bytes())), allow_pickle=False) as z:
        return {k: z[k] for k in z.files}


def rank_and_tag(group, values, variants):
    for row in group["rows"]:
        row["research_only"] = any(variants[v]["schedule"] in RESEARCH for v in row["plan"])
    group["rows"].sort(key=lambda r: (-r["median36"], r["loss24"], r["id"]))
    operational = [r for r in group["rows"] if not r["research_only"]]
    best = max(r["median36"] for r in operational)
    floor = best - 0.1 * abs(best)
    preferred = min(
        (r for r in operational if r["median36"] >= floor), key=lambda r: (r["loss24"], -r["median36"], r["id"])
    )
    group["preferred"] = preferred["id"]
    reference = values[preferred["id"]][:, 1]
    for row in group["rows"]:
        delta = values[row["id"]][:, 1] - reference
        mean, half = float(np.mean(delta)), 1.96 * float(np.std(delta, ddof=1)) / np.sqrt(len(delta))
        row["paired_mean_delta_vs_preferred"] = [mean - half, mean + half]
    group["confirmed"] = len(group["rows"])


def run():
    OUT.mkdir(parents=True, exist_ok=True)
    old_meta, old_arrays = inputs.load_inputs()
    meta, arrays = inputs.load_inputs(out=OUT)
    if tuple(dict.fromkeys(v["schedule"] for v in meta["variants"])) != SCHEDULES:
        raise ValueError("Expected all eight unique schedules")
    if old_meta["days"] != meta["days"] or old_meta["variants"] != meta["variants"][:20]:
        raise ValueError("Baseline variant/date identity changed")
    for name, old in old_arrays.items():
        actual = arrays[name][:, :20] if name.startswith(("net_", "dd_", "flag_")) else arrays[name][:20]
        if not np.array_equal(old, actual):
            raise ValueError(f"Baseline tape drift: {name}")
    old_result_path = inputs.OUT / "results.json"
    old_result = json.loads(old_result_path.read_bytes())
    if not old_result["complete"] or not old_result.get("cross_cost_verified"):
        raise ValueError("Baseline run incomplete")
    if old_result["inputs_sha256"] != old_meta["arrays_sha256"]:
        raise ValueError("Baseline path inputs do not match reused tapes")
    for field in ("seeds", "paths", "horizon_trading_days", "bootstrap_block_days"):
        if old_result["protocol"][field] != base.PROTOCOL[field]:
            raise ValueError(f"Baseline bootstrap setting drift: {field}")
    old_screen_path = inputs.OUT / "screen.json.zst"
    if sha256_file(old_screen_path) != old_screen_path.with_suffix(".zst.sha256").read_text().strip():
        raise ValueError("Baseline screening archive drift")
    old_screens = json.loads(zstd.ZstdDecompressor().decompress(old_screen_path.read_bytes()))
    protocol = dict(base.PROTOCOL)
    protocol.update(
        {
            "version": "owner-budget-eight-speeds-v2",
            "schedules": list(SCHEDULES),
            "baseline_results_sha256": sha256_file(old_result_path),
            "baseline_screen_sha256": sha256_file(old_screen_path),
            "extension_plans": "new single variants + same-speed package pairs + same-package speed pairs; "
            "preserve all prior four-speed mixed plans",
            "matched_controls": "all affordable packages x eight speeds, opening0/reinvest0.4/reserveFalse; "
            "10K additionally opening1 and2, under both costs",
            "research_only": list(RESEARCH),
            "preferred": "90%-median/lower-loss comparison rule, excludes research-only T4/T5",
            "reuse": "old finalized paths retained after exact equality of baseline20 tapes; same market seeds",
        }
    )
    serialized = json.dumps(protocol, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    (OUT / "protocol.json").write_text(serialized, encoding="utf-8")
    source_sha = {
        name: sha256_file(Path(__file__).with_name(name))
        for name in (
            "run_owner_speed_comparison.py",
            "owner_budget_inputs.py",
            "owner_budget_simulator.py",
            "run_owner_budget.py",
        )
    }
    index_sets = [
        make_block_bootstrap_indices(len(meta["days"]), n_paths=n, seed=seed)
        for n, seed in zip(protocol["paths"], protocol["seeds"], strict=True)
    ]
    c, p, dp = arrays["contracts"], arrays["policies"], arrays["dp"]
    groups, screens = [], []
    document = {
        "schema": "owner-budget-results-v2-eight-speeds",
        "generated_utc": datetime.now(UTC).isoformat(),
        "protocol": protocol,
        "protocol_sha256": hashlib.sha256(serialized.encode()).hexdigest(),
        "inputs_sha256": meta["arrays_sha256"],
        "fx": meta["fx"],
        "variants": meta["variants"],
        "groups": groups,
        "complete": False,
        "cross_cost_verified": False,
        "holdout_rows_analysed": 0,
        "order_send_count": 0,
        "spend_vnd": 0,
    }

    def write_checkpoint():
        (OUT / "results.json").write_text(
            json.dumps(document, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8"
        )

    started = time.monotonic()
    for budget, sale, friction in itertools.product(protocol["budgets_m_vnd"], (False, True), protocol["frictions"]):
        wallet = budget * 1e6 / meta["fx"]
        net, dd, flag = (arrays[f"{k}_{friction}"] for k in ("net", "dd", "flag"))
        account = c, p, dp, net, dd, flag

        def key(g, budget=budget, sale=sale, friction=friction):
            return g["budget"] == budget and g["sale"] == sale and g["friction"] == friction

        old_group, old_screen = next(g for g in old_result["groups"] if key(g)), next(g for g in old_screens if key(g))
        plans = extension_candidates(c, wallet, sale)
        rows = [
            {**item, **base.summarize(value)}
            for item, value in zip(plans, base.batch(plans, index_sets[0], account, wallet, sale), strict=True)
        ]
        screens.append({"budget": budget, "sale": sale, "friction": friction, "rows": rows})
        selected = base.shortlist(rows, 4)
        for si in range(4, 8):
            family = [r for r in rows if len(r["plan"]) == 1 and r["plan"][0] // 5 == si]
            if family:
                extra = max(family, key=lambda r: r["median36"])
                if not any(r["id"] == extra["id"] for r in selected):
                    selected.append(extra)
        refined = [
            {**item, **base.summarize(value)}
            for item, value in zip(selected, base.batch(selected, index_sets[1], account, wallet, sale), strict=True)
        ]
        final_items = {r["id"]: r for r in base.shortlist(refined, 2)}
        for si in range(4, 8):
            family = [r for r in refined if len(r["plan"]) == 1 and r["plan"][0] // 5 == si]
            if family:
                extra = max(family, key=lambda r: r["median36"])
                final_items[extra["id"]] = extra
        for control in matched_controls(c, wallet, sale):
            final_items[control["id"]] = control
        values = base.read_paths(old_group, "")
        final_rows = {r["id"]: dict(r) for r in old_group["rows"]}
        todo = [r for r in final_items.values() if r["id"] not in values]
        outputs = base.batch(todo, index_sets[2], account, wallet, sale) if todo else []
        for item, value in zip(todo, outputs, strict=True):
            values[item["id"]] = value
            final_rows[item["id"]] = {**item, **base.summarize(value)}
        group = {
            "budget": budget,
            "sale": sale,
            "friction": friction,
            "screened": len(old_screen["rows"]) + len(plans),
            "extension_screened": len(plans),
            "refined": len(selected),
            "rows": list(final_rows.values()),
        }
        rank_and_tag(group, values, meta["variants"])
        save_paths(group, values)
        groups.append(group)
        write_checkpoint()
        print(
            f"{budget}m sale={sale} {friction}x new_screen={len(plans)} confirmed={group['confirmed']} "
            f"elapsed={time.monotonic() - started:.1f}s",
            flush=True,
        )
    for group in groups:
        other = next(
            g
            for g in groups
            if g["budget"] == group["budget"] and g["sale"] == group["sale"] and g["friction"] != group["friction"]
        )
        values = read_paths(group)
        ids = {r["id"] for r in group["rows"]}
        missing = [r for r in other["rows"] if r["id"] not in ids]
        if missing:
            friction = group["friction"]
            net, dd, flag = (arrays[f"{k}_{friction}"] for k in ("net", "dd", "flag"))
            outputs = base.batch(
                missing, index_sets[2], (c, p, dp, net, dd, flag), group["budget"] * 1e6 / meta["fx"], group["sale"]
            )
            for item, value in zip(missing, outputs, strict=True):
                values[item["id"]] = value
                group["rows"].append({**item, **base.summarize(value)})
        rank_and_tag(group, values, meta["variants"])
        save_paths(group, values)
        print(
            f"cross-cost {group['budget']}m sale={group['sale']} {group['friction']}x confirmed={group['confirmed']}",
            flush=True,
        )
    if any(sha256_file(Path(__file__).with_name(name)) != digest for name, digest in source_sha.items()):
        raise ValueError("Source changed during run")
    document.update(
        complete=True, cross_cost_verified=True, source_sha256=source_sha, generated_utc=datetime.now(UTC).isoformat()
    )
    write_checkpoint()
    path = OUT / "extension-screen.json.zst"
    path.write_bytes(zstd.ZstdCompressor(level=3, threads=2).compress(json.dumps(screens, allow_nan=False).encode()))
    path.with_suffix(".zst.sha256").write_text(sha256_file(path) + "\n")


if __name__ == "__main__":
    run()
