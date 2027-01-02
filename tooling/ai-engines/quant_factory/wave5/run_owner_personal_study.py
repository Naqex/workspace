"""Interview-bound workflow comparison; no new strategy or holdout data."""

from __future__ import annotations

import argparse
import io
import itertools
import json
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import zstandard as zstd
from quant_core.io_utils import atomic_write_text, sha256_file

from quant_factory.wave5.owner_budget_inputs import RUNTIME, load_inputs
from quant_factory.wave5.owner_personal_policy import (
    EXTRA_FIELDS,
    MONTHLY_FIELDS,
    personal_replay,
    personal_source,
    summarize,
    validate_controls,
)
from quant_factory.wave5.spectrum_mc_kernel import make_block_bootstrap_indices

OUT = RUNTIME / "owner-interview"
INPUT = RUNTIME / "owner-budget-speeds"
PROFILES = ("T2_SAFE_C00", "T3_BALANCED_EV", "C10_NEWS_ON")


def candidates(variants):
    rows = []
    timings = [(1, 0)] + [(cap, when) for cap in (2, 3, 4, 6) for when in (0, 1, 2)]
    for budget, sid, (cap, timing), (share, recoup), next_cap in itertools.product(
        (5.0, 7.5, 10.0, 15.0),
        PROFILES,
        timings,
        ((0.4, False), (0.8, False), (0.4, True)),
        (10000, 25000, 50000, 100000, 200000),
    ):
        plan = [
            next(i for i, v in enumerate(variants) if v == {"schedule": sid, "capital_usd": capital})
            for capital in (10000, next_cap)
        ]
        ident = f"b{budget:g}-{sid}-n{cap}-t{timing}-i{share}-r{int(recoup)}-p{next_cap}"
        rows.append(
            {
                "id": ident,
                "budget_m_vnd": budget,
                "profile": sid,
                "exam_cap": cap,
                "timing": timing,
                "reinvest": share,
                "recoup": recoup,
                "next_package": next_cap,
                "plan": plan,
            }
        )
    return rows


def shortlist(rows, n):
    chosen = {}

    def add(items):
        for r in items:
            chosen[r["id"]] = r

    metrics = [
        lambda r: -r["12"]["monthly_ge5m_pct"],
        lambda r: -r["12"]["median_net_usd"],
        lambda r: r["12"]["loss_pct"],
        lambda r: r["first_payout_capped_days"],
        lambda r: -r["24"]["monthly_ge5m_pct"],
        lambda r: -r["24"]["median_net_usd"] / r["budget_m_vnd"],
    ]
    for budget in (5.0, 7.5, 10.0, 15.0):
        subset = [r for r in rows if r["budget_m_vnd"] == budget]
        for metric in metrics:
            add(sorted(subset, key=lambda r: (metric(r), r["id"]))[:n])
    return list(chosen.values())


def run(*, preregister_only=False):
    OUT.mkdir(exist_ok=True)
    meta, arr = load_inputs(out=INPUT)
    base = json.loads((INPUT / "results.json").read_bytes())
    if meta["arrays_sha256"] != base["inputs_sha256"]:
        raise ValueError("Input binding drift")
    for name, digest in base["source_sha256"].items():
        if sha256_file(Path(__file__).with_name(name)) != digest:
            raise ValueError("Canonical source drift")
    sources = {
        n: sha256_file(Path(__file__).with_name(n)) for n in ("owner_personal_policy.py", "run_owner_personal_study.py")
    }
    protocol = {
        "schema": "owner-interview-workflows-v1",
        "owner_target_monthly_vnd": [3000000, 5000000],
        "max_bankroll_vnd": 15000000,
        "fee_loss_tolerance": "Not independently specified; report frontier, do not infer15m acceptable loss",
        "input_sha256": meta["arrays_sha256"],
        "base_results_sha256": sha256_file(INPUT / "results.json"),
        "base_source_sha256": base["source_sha256"],
        "sources": sources,
        "budgets_m_vnd": [5, 7.5, 10, 15],
        "profiles": PROFILES,
        "candidate_count": 2340,
        "later_packages_usd": [10000, 25000, 50000, 100000, 200000],
        "active_exams": [1, 2, 3, 4, 6],
        "max_active_slots": 12,
        "dayzero": "Exactlyone10Ksale ticket, regardlesscap; no other dayzero admission",
        "timing": {
            0: "Oneinitialticket; cap allowed next trading day",
            1: "Expand when existingexam reachesP2/funded",
            2: "Expand after actual firstpayout; retry allowed if no accounts remain",
        },
        "later_package": (
            "Before firstpayout, only10K retries/expansion; afteractualfirstpayout, only "
            "registered nextpackage. If unaffordable, wait, no fallback."
        ),
        "reinvestment": [[0.4, False], [0.8, False], [0.4, True]],
        "purchase_cash_ceiling": (
            "Canonical bucket retains at most three regularfees of the largest package in plan. "
            "Registering a futurelargerpackage also raises thisceiling beforeupgrade; "
            "package comparisons are wholepolicies, not isolated accountsizeeffects."
        ),
        "recoup": (
            "Fromeachincoming payout+refund, firstwithdraw "
            "min(incoming,max(0,totalfees-cumulativewithdrawn)); applyshare toremainder"
        ),
        "profit_only_withdrawal": (
            "Allocate incoming profit and refund proportionally between reservedcash and "
            "ownerwithdrawal; exclude refund from all income metrics"
        ),
        "cashflow": (
            "No own topups; unusedcash+withdrawn count as realownerwealth; allsimulated "
            "accountcapital/unpaidprofits excluded"
        ),
        "income": (
            "At6/12/24/36months, prior6wholemonths actualprofitwithdrawals dividedby6; zero months included, not salary"
        ),
        "risk": (
            "Maxunrecoveredowncashloss measured aftereveryticketfee, beforefurtherreceipts. "
            "Stop/riskbrakes frozen; sharedmarkets acrossaccounts"
        ),
        "horizon_days": 756,
        "days_per_month": 21,
        "block_days": 5,
        "seeds": [20261203, 20261204, 20261205],
        "paths": [128, 1024, 10000],
        "selection": (
            "Perbudget top4 screen/top2 refine by12m target5m,12m net,12m loss,firstpayout,24m "
            "target5m,24m efficiency; plus48mandatoryT3 controls"
        ),
        "controls": "T3 everybudget x cap1/2/4/6 x flat40/flat80/recoup40,10Klater; timingafterP2forcap>1",
        "scope": "Consumed2018-2024; no broker/no2025+; basecost ownerrequest; no new signal/risk parameter search",
        "limits": (
            "Dailyapproximation, nonlinear livecost/margincapacity unknown, pricecatalog26Nov "
            "frozen, prospectivegates unchanged; no purchaseauthority"
        ),
        "monthly_fields": MONTHLY_FIELDS,
        "extra_fields": EXTRA_FIELDS,
    }
    atomic_write_text(OUT / "protocol.json", json.dumps(protocol, ensure_ascii=False, indent=2) + "\n")
    atomic_write_text(OUT / "instrumented_personal.py", personal_source())
    all_rows = candidates(meta["variants"])
    atomic_write_text(OUT / "candidates.json", json.dumps(all_rows, indent=2) + "\n")
    if len(all_rows) != protocol["candidate_count"]:
        raise ValueError("Candidate census drift")
    if preregister_only:
        print(f"PRE-REGISTERED {len(all_rows)} cases; no outcome computation")
        return
    c, p, dp = arr["contracts"], arr["policies"], arr["dp"]
    net, dd, flag = (arr[f"{k}_1.0"] for k in ("net", "dd", "flag"))
    account = c, p, dp, net, dd, flag
    replay = personal_replay()
    started = time.monotonic()

    def evaluate(items, n, seed, raw=False):
        idx = make_block_bootstrap_indices(len(meta["days"]), horizon=756, n_paths=n, seed=seed, block_len=5)

        def one(item):
            plan = np.array(item["plan"], dtype=np.int32)
            wallet = item["budget_m_vnd"] * 1e6 / meta["fx"]
            validate_controls(
                idx, account, plan, wallet, item["reinvest"], item["exam_cap"], item["timing"], item["recoup"]
            )
            v, m, e = replay(
                idx,
                net,
                dd,
                flag,
                c,
                p,
                dp,
                plan,
                wallet,
                True,
                0,
                item["reinvest"],
                False,
                True,
                item["exam_cap"],
                item["timing"],
                item["recoup"],
                True,
            )
            s = {
                **{k: v for k, v in item.items() if k not in ("6", "12", "24", "36")},
                **summarize(v, m, e, meta["fx"]),
            }
            if np.min(e[:, 0]) < -wallet - 1e-6 or np.max(v[:, 11]) > 400000.000001:
                raise ValueError("Ownercash/capital invariant")
            if raw:
                folder = OUT / "confirmed"
                folder.mkdir(exist_ok=True)
                archive = folder / (item["id"] + ".npz.zst")
                b = io.BytesIO()
                np.savez(b, values=v, monthly=m, extra=e)
                archive.write_bytes(zstd.ZstdCompressor(level=3, threads=1).compress(b.getvalue()))
                s["raw_file"] = archive.name
                s["raw_sha256"] = sha256_file(archive)
            return s

        # Compile once, then share frozen arrays with at most two concurrent calls.
        one(items[0])
        rows = []
        with ThreadPoolExecutor(max_workers=2) as pool:
            for i, row in enumerate(pool.map(one, items), 1):
                rows.append(row)
                if i % 100 == 0 or i == len(items):
                    print(f"paths{n} {i}/{len(items)} elapsed={time.monotonic() - started:.1f}s", flush=True)
                if raw and i % 10 == 0:
                    atomic_write_text(
                        OUT / "final-progress.json",
                        json.dumps(
                            {"complete": False, "rows": rows, "protocol": protocol}, ensure_ascii=False, indent=2
                        )
                        + "\n",
                    )
        return rows

    screen = evaluate(all_rows, 128, protocol["seeds"][0])
    packed = OUT / "screen.json.zst"
    packed.write_bytes(zstd.ZstdCompressor(level=3, threads=2).compress(json.dumps(screen).encode()))
    packed.with_suffix(".zst.sha256").write_text(sha256_file(packed) + "\n")
    controls = [
        r
        for r in all_rows
        if r["profile"] == "T3_BALANCED_EV"
        and r["next_package"] == 10000
        and r["exam_cap"] in (1, 2, 4, 6)
        and r["timing"] == (0 if r["exam_cap"] == 1 else 1)
    ]
    selected = {r["id"]: r for r in shortlist(screen, 4) + controls}
    refined = evaluate(list(selected.values()), 1024, protocol["seeds"][1])
    atomic_write_text(OUT / "refined.json", json.dumps(refined, ensure_ascii=False, indent=2) + "\n")
    finals = {r["id"]: r for r in shortlist(refined, 2) + controls}
    confirmed = evaluate(list(finals.values()), 10000, protocol["seeds"][2], raw=True)
    if any(sha256_file(Path(__file__).with_name(n)) != s for n, s in sources.items()):
        raise ValueError("Source changed duringstudy")
    if any(sha256_file(Path(__file__).with_name(n)) != s for n, s in base["source_sha256"].items()):
        raise ValueError("Canonical source changed duringstudy")
    if (
        sha256_file(INPUT / "account_tapes.npz.zst") != meta["arrays_sha256"]
        or sha256_file(INPUT / "results.json") != protocol["base_results_sha256"]
    ):
        raise ValueError("Input/result changed duringstudy")
    document = {
        "schema": "owner-interview-result-v1",
        "complete": True,
        "protocol": protocol,
        "protocol_sha256": sha256_file(OUT / "protocol.json"),
        "fx": meta["fx"],
        "screened": len(screen),
        "refined": len(refined),
        "confirmed": len(confirmed),
        "rows": confirmed,
        "holdout_rows_analysed": 0,
        "order_send_count": 0,
        "spend_vnd": 0,
    }
    atomic_write_text(OUT / "results.json", json.dumps(document, ensure_ascii=False, indent=2, allow_nan=False) + "\n")
    packed = OUT / "results.json.zst"
    packed.write_bytes(zstd.ZstdCompressor(level=3, threads=2).compress((OUT / "results.json").read_bytes()))
    packed.with_suffix(".zst.sha256").write_text(sha256_file(packed) + "\n")
    print(f"COMPLETE confirmed={len(confirmed)} elapsed={time.monotonic() - started:.1f}s", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--preregister-only", action="store_true")
    run(preregister_only=parser.parse_args().preregister_only)
