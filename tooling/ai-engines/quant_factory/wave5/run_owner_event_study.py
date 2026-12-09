"""Bounded interview reranking on corrected event-level account replay."""

from __future__ import annotations

import argparse
import io
import json
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import zstandard as zstd
from quant_core.io_utils import atomic_write_text, sha256_file

from quant_factory.wave5.owner_event_inputs import OUT, load
from quant_factory.wave5.owner_event_kernel import validate_event_inputs
from quant_factory.wave5.owner_event_wallet import replay_event_wallet
from quant_factory.wave5.spectrum_mc_kernel import make_block_bootstrap_indices


def candidates():
    old = json.loads((OUT.parent / "owner-interview/candidates.json").read_bytes())
    # The full old experiment census is known; add only owner-requested sale
    # combinations, and evaluate affordable10m policies on unchanged profiles.
    rows = {}

    def add(profile, budget, cap, timing, share, recoup, package, initial=1, sales=1):
        key = f"b{budget:g}-{profile}-n{cap}-t{timing}-i{share}-r{int(recoup)}-p{package}-a{initial}s{sales}"
        rows[key] = {
            "id": key,
            "profile": profile,
            "budget_m_vnd": budget,
            "exam_cap": cap,
            "timing": timing,
            "reinvest": share,
            "recoup": recoup,
            "next_package": package,
            "initial_tickets": initial,
            "initial_sale_tickets": sales,
        }

    # Screening census inherited from previously confirmed policies, matched
    # across all three profiles so past finalist selection cannot omit a peer.
    confirmed = json.loads((OUT.parent / "owner-interview/results.json").read_bytes())["rows"]
    templates = {
        (r["budget_m_vnd"], r["exam_cap"], r["timing"], r["reinvest"], r["recoup"], r["next_package"])
        for r in confirmed
        if r["budget_m_vnd"] <= 10
    }
    if not old:
        raise ValueError("Missing prior experiment census")
    for template in sorted(templates):
        for profile in ("T2_SAFE_C00", "T3_BALANCED_EV", "C10_NEWS_ON"):
            add(profile, *template)
    for budget in (5, 7.5, 10):
        for profile in ("T2_SAFE_C00", "T3_BALANCED_EV", "C10_NEWS_ON"):
            for cap in (1, 2, 4, 6):
                for share, recoup in ((0.4, False), (0.8, False), (0.4, True)):
                    add(profile, budget, cap, 0, share, recoup, 10000)
            for initial, sales in ((2, 2), (2, 1)):
                for share, recoup in ((0.4, False), (0.8, False), (0.4, True)):
                    add(profile, budget, 2, 0, share, recoup, 10000, initial, sales)
    return list(rows.values())


def summarize(v, m, e, fx):
    if not all(np.isfinite(a).all() for a in (v, m, e)) or np.max(v[:, 8]) > 1e-6:
        raise ValueError("Invalid event cash accounting")
    if np.any(np.diff(m[:, :, 1:], axis=1) < -1e-7) or np.any(m[:, :, 1] > m[:, :, 3] + 1e-7):
        raise ValueError("Invalid withdrawal/refund accumulation")
    if not np.allclose(m[:, -1, 0], v[:, 1], atol=1e-7, rtol=0):
        raise ValueError("Monthly terminal reconciliation")
    first = np.where(v[:, 6] > 0, v[:, 6] * 365.2425 / 252, 1095.7275)
    result = {
        "paths": len(v),
        "first_payout_capped_months": float(np.median(first) / 30.436875),
        "worst_loss_p90_usd": float(np.quantile(-e[:, 0], 0.9)),
        "worst_loss_max_usd": float(-np.min(e[:, 0])),
        "mean_tickets": float(v[:, 9].mean()),
        "mean_fees_usd": float(v[:, 3].mean()),
    }
    for month in (6, 12, 24, 36):
        previous = m[:, month - 7, 1] if month > 6 else 0.0
        income = (m[:, month - 1, 1] - previous) / 6
        result[str(month)] = {
            "median_net_usd": float(np.median(m[:, month - 1, 0])),
            "median_trailing6_monthly_usd": float(np.median(income)),
            "monthly_ge3m_pct": float(100 * np.mean(income * fx >= 3e6)),
            "monthly_ge5m_pct": float(100 * np.mean(income * fx >= 5e6)),
            "loss_pct": float(100 * np.mean(m[:, month - 1, 0] <= 0)),
            "payout_reached_pct": float(100 * np.mean((v[:, 6] > 0) & (v[:, 6] <= month * 21))),
        }
    return result


def selected(rows, count=1):
    chosen = {}
    for profile in ("T2_SAFE_C00", "T3_BALANCED_EV", "C10_NEWS_ON"):
        metrics = [
            lambda r: -r["24"]["monthly_ge5m_pct"],
            lambda r: -r["24"]["median_net_usd"],
            lambda r: r["24"]["loss_pct"],
            lambda r: r["first_payout_capped_months"],
        ]
        for friction in (1.0, 1.5):
            subset = [r for r in rows if r["profile"] == profile and r["friction"] == friction]
            for metric in metrics:
                for row in sorted(subset, key=lambda r: (metric(r), r["id"]))[:count]:
                    chosen[row["id"]] = row
    return list(chosen.values())


def main(preregister=False):
    meta, arrays = load()
    items = candidates()
    source_names = (
        "owner_event_inputs.py",
        "owner_event_kernel.py",
        "owner_event_wallet.py",
        "run_owner_event_study.py",
    )
    source_sha = {name: sha256_file(Path(__file__).with_name(name)) for name in source_names}
    protocol = {
        "schema": "owner-corrected-event-study-v1",
        "candidate_count": len(items),
        "source_sha256": source_sha,
        "inputs_sha256": meta["arrays_sha256"],
        "owner_cash_loss_limit_vnd": 10000000,
        "owner_cash_excluded_vnd": 5000000,
        "profiles": ["T2_SAFE_C00", "T3_BALANCED_EV", "C10_NEWS_ON"],
        "screen_paths": 16,
        "refine_paths": 128,
        "final_paths": 1024,
        "seeds": [2026120201, 2026120202, 2026120203],
        "horizon_days": 756,
        "block_days": 5,
        "friction": [1.0, 1.5],
        "decision": "Separate net, income, target, loss and first payout ranks; no weighted/global optimum.",
        "selection": (
            "Screen all policies at both costs; per-profile/per-cost top1 by24m net,target5m,loss,firstcash. "
            "Refine these plus fixed9controls; apply same selection for final plus fixed9controls. "
            "Every selected policy always retains BOTH costs; no deletion of unfavorable fees."
        ),
        "fixed_controls": (
            "Everyprofile at10m40%,next10K,recoupfalse: cap1 single sale; "
            "cap2 two sale same day;cap2 one sale+regularnextday"
        ),
        "scope": "Consumed2018-2024 shared market; corrected event model, not native fills or new OOS.",
        "runtime": "At most2CPUthreads BelowNormal0GPU; no network/broker/node1/paidoperations",
        "known_limits": meta["limits"],
        "holdout_rows_analysed": 0,
        "order_send_count": 0,
        "spend_vnd": 0,
    }
    study = OUT / "study"
    study.mkdir(exist_ok=True)
    if (study / "results.json").exists():
        raise ValueError("Completed study exists; do not overwrite historical outcomes")
    atomic_write_text(study / "protocol.json", json.dumps(protocol, indent=2) + "\n")
    atomic_write_text(study / "candidates.json", json.dumps(items, indent=2) + "\n")
    if preregister:
        print(f"REGISTERED {len(items)} policies; no outcomes")
        return
    validate_event_inputs(
        0, 10000.0, 10000.0, arrays["profiles"][0, 0], 1.0, arrays["day_meta"], arrays["trade_meta"], arrays["marks"]
    )
    fixed = [
        r
        for r in items
        if r["budget_m_vnd"] == 10
        and r["next_package"] == 10000
        and r["reinvest"] == 0.4
        and not r["recoup"]
        and r["timing"] == 0
        and (
            (r["exam_cap"] == 1 and r["initial_tickets"] == 1)
            or (r["exam_cap"] == 2 and (r["initial_tickets"], r["initial_sale_tickets"]) in ((1, 1), (2, 2)))
        )
    ]
    if len(fixed) != 9:
        raise ValueError("Fixed profile control census mismatch")
    started = time.monotonic()

    def evaluate(policies, paths, seed, phase):
        idx = make_block_bootstrap_indices(len(meta["days"]), horizon=756, n_paths=paths, seed=seed, block_len=5)
        jobs = [(policy, friction) for policy in policies for friction in (1.0, 1.5)]

        def one(job):
            policy, friction = job
            initial = meta["variants"].index({"profile": policy["profile"], "capital_usd": 10000})
            later = meta["variants"].index({"profile": policy["profile"], "capital_usd": policy["next_package"]})
            v, m, e = replay_event_wallet(
                idx,
                arrays["contracts"],
                arrays["profiles"],
                arrays["day_meta"],
                arrays["trade_meta"],
                arrays["marks"],
                initial,
                later,
                policy["budget_m_vnd"] * 1e6 / meta["fx"],
                policy["initial_tickets"],
                policy["initial_sale_tickets"],
                policy["exam_cap"],
                policy["timing"],
                policy["reinvest"],
                policy["recoup"],
                friction,
            )
            if np.min(e[:, 0]) < -policy["budget_m_vnd"] * 1e6 / meta["fx"] - 1e-6:
                raise ValueError("Owner loss ceiling exceeded")
            if np.any(e[:, 3] != policy["initial_tickets"]):
                raise ValueError("Initial purchase batch drift")
            row = {
                **{
                    k: val
                    for k, val in policy.items()
                    if k not in ("6", "12", "24", "36", "friction", "paths", "raw_file", "raw_sha256")
                },
                "friction": friction,
                **summarize(v, m, e, meta["fx"]),
            }
            if phase == "final":
                buffer = io.BytesIO()
                np.savez(buffer, values=v, monthly=m, extra=e)
                folder = study / "confirmed"
                folder.mkdir(exist_ok=True)
                packed = folder / f"{policy['id']}-{friction}.npz.zst"
                packed.write_bytes(zstd.ZstdCompressor(level=3, threads=1).compress(buffer.getvalue()))
                row.update(raw_file=packed.name, raw_sha256=sha256_file(packed))
            return row

        # Compile once serially; two workers then share read-only admitted arrays.
        results = [one(jobs[0])]
        with ThreadPoolExecutor(max_workers=2) as pool:
            for i, row in enumerate(pool.map(one, jobs[1:]), 2):
                results.append(row)
                progress = {
                    "phase": phase,
                    "done": i,
                    "total": len(jobs),
                    "elapsed_seconds": time.monotonic() - started,
                }
                atomic_write_text(study / "progress.json", json.dumps(progress) + "\n")
                if i % 10 == 0 or i == len(jobs):
                    print(json.dumps(progress), flush=True)
        atomic_write_text(study / f"{phase}.json", json.dumps(results, indent=2, allow_nan=False) + "\n")
        return results

    screen = evaluate(items, protocol["screen_paths"], protocol["seeds"][0], "screen")
    refined_policies = {r["id"]: r for r in fixed + selected(screen)}
    refined = evaluate(list(refined_policies.values()), protocol["refine_paths"], protocol["seeds"][1], "refine")
    final_policies = {r["id"]: r for r in fixed + selected(refined)}
    final = evaluate(list(final_policies.values()), protocol["final_paths"], protocol["seeds"][2], "final")
    if any(sha256_file(Path(__file__).with_name(n)) != h for n, h in source_sha.items()):
        raise ValueError("Numerical source changed during study")
    result = {
        "complete": True,
        "protocol": protocol,
        "protocol_sha256": sha256_file(study / "protocol.json"),
        "fx": meta["fx"],
        "screened_policies": len(items),
        "refined_policies": len(refined_policies),
        "confirmed_policies": len(final_policies),
        "rows": final,
        "elapsed_seconds": time.monotonic() - started,
        "holdout_rows_analysed": 0,
        "order_send_count": 0,
        "spend_vnd": 0,
    }
    target = study / "results.json"
    atomic_write_text(target, json.dumps(result, indent=2, allow_nan=False) + "\n")
    packed = target.with_suffix(".json.zst")
    packed.write_bytes(zstd.ZstdCompressor(level=3, threads=2).compress(target.read_bytes()))
    packed.with_suffix(".zst.sha256").write_text(sha256_file(packed) + "\n")
    print(f"COMPLETE elapsed={time.monotonic() - started:.1f}s", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--preregister-only", action="store_true")
    main(parser.parse_args().preregister_only)
