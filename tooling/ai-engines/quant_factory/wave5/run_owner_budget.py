"""Bounded, reproducible budget/package/risk/workflow search on frozen account tapes."""

from __future__ import annotations

import argparse
import hashlib
import io
import itertools
import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import zstandard as zstd
from quant_core.io_utils import sha256_file

from quant_factory.wave5.owner_budget_inputs import OUT, load_inputs
from quant_factory.wave5.owner_budget_simulator import replay_wallet, validate_replay_inputs
from quant_factory.wave5.spectrum_mc_kernel import CALENDAR_DAYS_PER_TRADING_DAY, make_block_bootstrap_indices

PROTOCOL = {
    "version": "owner-budget-v1",
    "budgets_m_vnd": [10, 12, 15, 20, 25, 30, 40, 60, 100],
    "schedules": ["T2_SAFE_C00", "T3_BALANCED_EV", "BELLMAN_DP_6TIER", "C10_NEWS_ON"],
    "packages_usd": [10000, 25000, 50000, 100000, 200000],
    "plan": "one package/risk variant or two different ordered variants, repeated on later purchases",
    "max_active_exams": 2,
    "max_slots": 12,
    "base_cap": 400000,
    "scaled_cap": 2000000,
    "opening_modes": [0, 1, 2],
    "reinvest_fractions": [0.4, 0.8],
    "reserve_retry": [False, True],
    "sale": "all actual day-zero purchases only; every later purchase is regular price",
    "frictions": [1.0, 1.5],
    "horizon_trading_days": 756,
    "bootstrap_block_days": 5,
    "seeds": [20261130, 20261201, 20261202],
    "paths": [128, 1024, 10000],
    "selection": "top 4 per mean36/median36/loss24/payout-capped/p10 at screen, top 2 per metric at refine",
    "preferred": "lowest 24m loss probability among finalists retaining at least 90% of best median36",
    "uncertainty": "paired mean-difference interval and Wilson upper loss bound; not market OOS",
    "retries": "5 trading-day cooldown after eval failure; reserve may be spent when no accounts remain",
    "differences_from_old_fleet": (
        "fixed repeating basket; max 2 exams; permanent internal static halt; "
        "60%/20% withdrawn; no independent own-book returns"
    ),
    "controls": "cash-only baseline; confirm union of each budget/price shortlist under both cost levels",
    "scope": "consumed 2018-2024 only; no new signals, broker calls, holdout, spending or remote compute",
}


def preview(plan, contracts, bankroll, sale, opening, reserve):
    """Actual day-zero basket and cash left, matching admission before any market move."""
    bought, cash = [], bankroll
    for i in range(1 if opening < 2 else 2):
        v = plan[i % len(plan)]
        c = contracts[v]
        fee = c[2 if sale else 1] * (1 + c[3])
        nxt = contracts[plan[(i + 1) % len(plan)]]
        keep = nxt[1] * (1 + nxt[3]) if reserve else 0.0
        if cash + 1e-9 < fee + keep:
            break
        bought.append(v)
        cash -= fee
    return bought, bankroll - cash, cash


def candidates(contracts, bankroll, sale):
    plans = [(i,) for i in range(len(contracts))]
    plans.extend((i, j) for i in range(len(contracts)) for j in range(len(contracts)) if i != j)
    result = []
    for plan, opening, reinvest, reserve in itertools.product(plans, (0, 1, 2), (0.4, 0.8), (False, True)):
        # Two-package plans must be fundable before any payout; this bounds the search explicitly.
        total = sum(
            contracts[v, 2 if sale and (opening == 2 or k == 0) else 1] * (1 + contracts[v, 3])
            for k, v in enumerate(plan)
        )
        if total > bankroll + 1e-9 or sum(contracts[v, 0] for v in plan) > 400000:
            continue
        bought, spent, left = preview(plan, contracts, bankroll, sale, opening, reserve)
        if not bought:
            continue
        key = f"{'-'.join(map(str, plan))}:o{opening}:i{reinvest}:r{int(reserve)}"
        result.append(
            {
                "id": key,
                "plan": list(plan),
                "opening": opening,
                "reinvest": reinvest,
                "reserve": reserve,
                "initial_variants": bought,
                "initial_fees": spent,
                "initial_cash": left,
            }
        )
    return result


def summarize(values):
    net = values[:, 1]
    paid = values[:, 6] > 0
    days = values[:, 6] * CALENDAR_DAYS_PER_TRADING_DAY
    loss = values[:, 0] <= 0
    n, phat = len(net), float(np.mean(loss))
    z = 1.959963984540054
    upper = (phat + z * z / (2 * n) + z * np.sqrt(phat * (1 - phat) / n + z * z / (4 * n * n))) / (1 + z * z / n)
    if np.max(values[:, 8]) > 1e-6 or np.max(values[:, 11]) > 400000 + 1e-6 or np.max(values[:, 12]) > 2000000 + 1e-6:
        raise ValueError("Wallet accounting or nominal capacity invariant failed")
    return {
        "paths": n,
        "mean36": float(np.mean(net)),
        "median36": float(np.median(net)),
        "p10": float(np.quantile(net, 0.1)),
        "p90": float(np.quantile(net, 0.9)),
        "median24": float(np.median(values[:, 0])),
        "loss24": phat * 100,
        "loss24_upper95": upper * 100,
        "loss36": float(np.mean(net <= 0)) * 100,
        "payout_probability36": float(np.mean(paid)) * 100,
        "payout_cond_days": float(np.median(days[paid])) if paid.any() else None,
        "payout_capped_days": float(np.median(np.where(paid, np.minimum(days, 730), 730))),
        "payout12": float(np.mean(paid & (values[:, 6] <= 252))) * 100,
        "stopped": float(np.mean(values[:, 7])) * 100,
        "mean_withdrawn": float(np.mean(values[:, 2])),
        "mean_fees": float(np.mean(values[:, 3])),
        "mean_tickets": float(np.mean(values[:, 9])),
        "initial_fees": float(values[0, 13]),
        "max_cash_error": float(np.max(values[:, 8])),
        "max_base": float(np.max(values[:, 11])),
    }


def shortlist(rows, count):
    chosen = {}
    for key, direction in (("mean36", -1), ("median36", -1), ("loss24", 1), ("payout_capped_days", 1), ("p10", -1)):
        for row in sorted(rows, key=lambda r: (direction * r[key], -r["median36"], r["id"]))[:count]:
            chosen[row["id"]] = row
    return list(chosen.values())


def rank_final(group, values):
    group["rows"].sort(key=lambda r: (-r["median36"], r["loss24"], r["id"]))
    best = group["rows"][0]["median36"]
    floor = best - 0.1 * abs(best)
    preferred = min(
        (r for r in group["rows"] if r["median36"] >= floor), key=lambda r: (r["loss24"], -r["median36"], r["id"])
    )
    group["preferred"] = preferred["id"]
    reference = values[preferred["id"]][:, 1]
    for row in group["rows"]:
        delta = values[row["id"]][:, 1] - reference
        mean = float(np.mean(delta))
        half = 1.96 * float(np.std(delta, ddof=1)) / np.sqrt(len(delta))
        row["paired_mean_delta_vs_preferred"] = [mean - half, mean + half]
    group["confirmed"] = len(group["rows"])


def save_paths(group, values, suffix):
    folder = OUT / ("confirmed" + suffix)
    folder.mkdir(exist_ok=True)
    path = folder / f"{group['budget']}-{int(group['sale'])}-{group['friction']}.npz.zst"
    stream = io.BytesIO()
    np.savez(stream, **values)
    path.write_bytes(zstd.ZstdCompressor(level=3, threads=2).compress(stream.getvalue()))
    group["path_file"] = path.name
    group["path_sha256"] = sha256_file(path)


def read_paths(group, suffix):
    path = OUT / ("confirmed" + suffix) / group["path_file"]
    if sha256_file(path) != group["path_sha256"]:
        raise ValueError("Confirmed path archive drift")
    with np.load(io.BytesIO(zstd.ZstdDecompressor().decompress(path.read_bytes())), allow_pickle=False) as z:
        return {k: z[k] for k in z.files}


def batch(items, indices, account_arrays, wallet, sale):
    c, p, dp, net, dd, flag = account_arrays

    def invoke(item):
        return replay_wallet(
            indices,
            net,
            dd,
            flag,
            c,
            p,
            dp,
            np.array(item["plan"], dtype=np.int32),
            wallet,
            sale,
            item["opening"],
            item["reinvest"],
            item["reserve"],
        )

    first = items[0]
    validate_replay_inputs(
        indices,
        account_arrays,
        np.array(first["plan"], dtype=np.int32),
        wallet,
        sale,
        first["opening"],
        first["reinvest"],
        first["reserve"],
    )
    with ThreadPoolExecutor(max_workers=2) as pool:
        return list(pool.map(invoke, items))


def cash_control(n, wallet):
    values = np.zeros((n, 18))
    values[:, 6] = -1
    values[:, 14] = -1
    item = {
        "id": "hold-cash",
        "plan": [],
        "opening": 0,
        "reinvest": 0.0,
        "reserve": False,
        "initial_variants": [],
        "initial_fees": 0.0,
        "initial_cash": wallet,
    }
    return {**item, **summarize(values)}, values


def run(smoke=False):
    OUT.mkdir(parents=True, exist_ok=True)
    manifest, arrays = load_inputs()
    source_sha = {
        name: sha256_file(Path(__file__).with_name(name))
        for name in ("run_owner_budget.py", "owner_budget_simulator.py", "owner_budget_inputs.py")
    }
    protocol = dict(PROTOCOL)
    if smoke:
        protocol.update(budgets_m_vnd=[10], paths=[4, 8, 16], frictions=[1.0])
    serialized = json.dumps(protocol, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    protocol_sha = hashlib.sha256(serialized.encode()).hexdigest()
    suffix = "-smoke" if smoke else ""
    (OUT / f"protocol{suffix}.json").write_text(serialized, encoding="utf-8")
    index_sets = [
        make_block_bootstrap_indices(len(manifest["days"]), n_paths=n, seed=seed)
        for n, seed in zip(protocol["paths"], protocol["seeds"], strict=True)
    ]
    final_groups, screen_rows = [], []
    start = time.monotonic()
    c, p, dp = arrays["contracts"], arrays["policies"], arrays["dp"]
    checkpoint = {
        "schema": "owner-budget-results-v1",
        "generated_utc": datetime.now(UTC).isoformat(),
        "protocol": protocol,
        "protocol_sha256": protocol_sha,
        "inputs_sha256": manifest["arrays_sha256"],
        "fx": manifest["fx"],
        "variants": manifest["variants"],
        "groups": final_groups,
        "complete": False,
        "holdout_rows_analysed": 0,
        "order_send_count": 0,
        "spend_vnd": 0,
    }

    def checkpoint_write():
        (OUT / f"results{suffix}.json").write_text(
            json.dumps(checkpoint, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8"
        )

    for budget, sale, friction in itertools.product(protocol["budgets_m_vnd"], (False, True), protocol["frictions"]):
        wallet = budget * 1e6 / manifest["fx"]
        net, dd, flag = (arrays[f"{k}_{friction}"] for k in ("net", "dd", "flag"))
        account_arrays = (c, p, dp, net, dd, flag)
        plans = candidates(c, wallet, sale)
        if smoke:
            plans = plans[:6]
        rows = [
            {**item, **summarize(value)}
            for item, value in zip(plans, batch(plans, index_sets[0], account_arrays, wallet, sale), strict=True)
        ]
        screen_rows.append({"budget": budget, "sale": sale, "friction": friction, "rows": rows})
        selected = shortlist(rows, 4)
        # Preserve an unmixed control from every risk family in the comparison.
        for si in range(4):
            controls = [r for r in rows if len(r["plan"]) == 1 and r["plan"][0] // 5 == si]
            if controls:
                control = max(controls, key=lambda r: r["median36"])
                if not any(r["id"] == control["id"] for r in selected):
                    selected.append(control)
        refined = [
            {**item, **summarize(value)}
            for item, value in zip(selected, batch(selected, index_sets[1], account_arrays, wallet, sale), strict=True)
        ]
        finalists = shortlist(refined, 2)
        for si in range(4):
            controls = [r for r in refined if len(r["plan"]) == 1 and r["plan"][0] // 5 == si]
            if controls:
                control = max(controls, key=lambda r: r["median36"])
                if not any(r["id"] == control["id"] for r in finalists):
                    finalists.append(control)
        values = dict(
            zip(
                [r["id"] for r in finalists], batch(finalists, index_sets[2], account_arrays, wallet, sale), strict=True
            )
        )
        final = [{**item, **summarize(values[item["id"]])} for item in finalists]
        hold, hold_values = cash_control(len(index_sets[2]), wallet)
        final.append(hold)
        values[hold["id"]] = hold_values
        group = {
            "budget": budget,
            "sale": sale,
            "friction": friction,
            "screened": len(plans),
            "refined": len(selected),
            "rows": final,
        }
        rank_final(group, values)
        save_paths(group, values, suffix)
        final_groups.append(group)
        checkpoint_write()
        preferred = next(r for r in group["rows"] if r["id"] == group["preferred"])
        print(
            f"{budget}m sale={sale} friction={friction}: screen={len(plans)} final={len(final)} "
            f"median={preferred['median36']:.2f} loss24={preferred['loss24']:.2f}% "
            f"elapsed={time.monotonic() - start:.1f}s",
            flush=True,
        )
    # Evaluate each finalist under BOTH costs; a base-cost favorite must have an actual stress result.
    if not smoke:
        for group in final_groups:
            other = next(
                g
                for g in final_groups
                if g["budget"] == group["budget"] and g["sale"] == group["sale"] and g["friction"] != group["friction"]
            )
            existing = {r["id"] for r in group["rows"]}
            missing = [r for r in other["rows"] if r["id"] not in existing]
            values = read_paths(group, suffix)
            if missing:
                friction = group["friction"]
                net, dd, flag = (arrays[f"{k}_{friction}"] for k in ("net", "dd", "flag"))
                outputs = batch(
                    missing,
                    index_sets[2],
                    (c, p, dp, net, dd, flag),
                    group["budget"] * 1e6 / manifest["fx"],
                    group["sale"],
                )
                for item, value in zip(missing, outputs, strict=True):
                    values[item["id"]] = value
                    group["rows"].append({**item, **summarize(value)})
            rank_final(group, values)
            save_paths(group, values, suffix)
            print(
                f"cross-cost {group['budget']}m sale={group['sale']} {group['friction']}x "
                f"confirmed={group['confirmed']}",
                flush=True,
            )
    checkpoint["cross_cost_verified"] = not smoke
    checkpoint["complete"] = True
    checkpoint["generated_utc"] = datetime.now(UTC).isoformat()
    if any(sha256_file(Path(__file__).with_name(name)) != digest for name, digest in source_sha.items()):
        raise ValueError("Simulator source changed during the run")
    checkpoint["source_sha256"] = source_sha
    checkpoint_write()
    payload = json.dumps(screen_rows, separators=(",", ":"), allow_nan=False).encode()
    archive = OUT / f"screen{suffix}.json.zst"
    archive.write_bytes(zstd.ZstdCompressor(level=3, threads=2).compress(payload))
    archive.with_suffix(archive.suffix + ".sha256").write_text(sha256_file(archive) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--smoke", action="store_true")
    run(smoke=parser.parse_args().smoke)
