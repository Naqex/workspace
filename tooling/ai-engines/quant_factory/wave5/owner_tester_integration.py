"""Tester-only virtual execution of frozen T3/C10 phases with per-entry audit.

Generated EA refuses initialization outside MQL_TESTER. Original source/presets
remain unchanged. Virtual Tester deals are not broker submissions or payouts.
"""

from __future__ import annotations

import csv
import json
import shutil
import time
from pathlib import Path

import numpy as np
from quant_core.io_utils import atomic_write_json, sha256_file

from quant_factory.wave4.same_feed_mt5_parity import DEFAULT_PORTABLE_ROOT, parse_v103_mt5_html_positions
from quant_factory.wave5.owner_event_inputs import OUT, load
from quant_factory.wave5.owner_event_kernel import phase_risk_multiplier, round_volume_down
from quant_factory.wave5.owner_execution_qualification import (
    EA,
    GUARD,
    PROFILES,
    QUAL,
    _process_run,
    extract_function,
    require,
)


def tester_only_source():
    text = EA.read_text(encoding="utf-8")
    old = extract_function(text, "bool IsDryRunFailClosed()")
    text = text.replace(old, "bool IsDryRunFailClosed(){ return !MQLInfoInteger(MQL_TESTER); }")
    needle = "int OnInit()\n{"
    require(needle in text, "EA OnInit anchor drift")
    text = text.replace(needle, needle + "\n   if(!MQLInfoInteger(MQL_TESTER)) return INIT_FAILED;", 1)
    margin_anchor = "   double maxAllowM = freeMargin * 0.85;"
    require(text.count(margin_anchor) == 1, "margin audit anchor drift")
    text = text.replace(margin_anchor, "   double ownerMarginPerLot = reqMargin / lots;\n" + margin_anchor, 1)
    needle = "   RegisterInFlightV103(it, actualRiskPct, 0, true);"
    require(text.count(needle) == 1, "entry audit anchor drift")
    audit = r"""
   int qh=FileOpen("OwnerQualificationEntries.csv",FILE_READ|FILE_WRITE|FILE_CSV|FILE_ANSI,',');
   if(qh!=INVALID_HANDLE) {
      bool header=(FileSize(qh)==0); FileSeek(qh,0,SEEK_END);
      if(header) FileWrite(qh,"utc","engine","balance","equity","anchor","capital","base_pct","mult",
        "raw_loss","sym_headroom","factor_headroom","free_margin","margin_perlot","minimum","step","maximum","lots");
      FileWrite(qh,(long)nowUtc,it.engine_id,DoubleToString(bal,12),DoubleToString(AccountInfoDouble(ACCOUNT_EQUITY),12),
        DoubleToString(g_dayAnchorBal,12),DoubleToString(InpInitialBalanceUSD,12),DoubleToString(it.base_risk_pct,12),
        DoubleToString(riskMult,14),DoubleToString(lossPerLot,14),DoubleToString(symHeadroom,14),
        DoubleToString(factorAndTotalHeadroom,14),DoubleToString(freeMargin,14),DoubleToString(ownerMarginPerLot,14),
        DoubleToString(volMin,8),DoubleToString(volStep,8),DoubleToString(volMax,8),DoubleToString(lots,8));
      FileClose(qh);
   }
"""
    # ProcessIntent's timestamp comes from the immutable signal intent.
    audit = audit.replace("(long)nowUtc", "(long)it.signal_utc")
    text = text.replace(needle, audit + "\n" + needle, 1)
    guard = GUARD.read_text(encoding="utf-8")
    require(guard.count("if(eaDryRun || InpGuardDryRunLogOnly)") == 2, "guard dryrun anchors drift")
    guard = guard.replace(
        "if(eaDryRun || InpGuardDryRunLogOnly)",
        "if(eaDryRun || (InpGuardDryRunLogOnly && !MQLInfoInteger(MQL_TESTER)))",
    )
    return text, guard


def audit_entries(path, spec):
    with Path(path).open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    require(bool(rows), "no native entries; no parity claim")
    mismatches, stale = [], []
    for i, row in enumerate(rows):
        x = {k: float(v) for k, v in row.items() if k != "engine"}
        require(all(np.isfinite(v) for v in x.values()), "nonfinite native entry trace")
        require(x["utc"] == int(x["utc"]) and 1704153600 <= x["utc"] < 1735689600,
                "native trace outside registered development window")
        require(row["engine"] in {
            "E1_USDJPY_TOKYO", "E2_USDJPY_EXP80", "E3_GBPUSD_VH", "E4_US100_SESS40",
            "E5_US100_RS1130", "E6_EURJPY_VOLCOMP", "E7_USDJPY_NY10ET",
        }, "unknown native engine")
        require(all(x[k] > 0 for k in ("balance", "equity", "anchor", "capital", "base_pct", "raw_loss",
                                       "margin_perlot", "minimum", "step", "maximum", "lots")),
                "nonpositive native entry input")
        require(all(x[k] >= 0 for k in ("sym_headroom", "factor_headroom", "free_margin", "mult")),
                "negative native entry headroom")
        require(x["maximum"] >= x["minimum"] and x["minimum"] - 1e-9 <= x["lots"] <= x["maximum"] + 1e-9,
                "native lots outside contract")
        require(abs(x["lots"] / x["step"] - round(x["lots"] / x["step"])) < 1e-6,
                "native lots not on step")
        daily = max(0.0, (x["anchor"] - x["equity"]) / x["capital"] * 100)
        static = max(0.0, (x["capital"] - x["equity"]) / x["capital"] * 100)
        profit = max(0.0, (x["equity"] - x["capital"]) / x["capital"] * 100)
        fresh = float(phase_risk_multiplier(daily, static, profit, spec))
        if abs(fresh - x["mult"]) > 1e-9:
            stale.append(
                {
                    "row": i,
                    "utc": int(x["utc"]),
                    "engine": row["engine"],
                    "passed_multiplier": x["mult"],
                    "current_state_multiplier": fresh,
                }
            )
        allowed = min(x["base_pct"] * fresh, x["sym_headroom"], x["factor_headroom"])
        lots = (
            float(
                round_volume_down(
                    x["balance"] * allowed / 100 * 0.95 / x["raw_loss"], x["step"], x["minimum"], x["maximum"]
                )
            )
            if allowed > 0.01
            else 0.0
        )
        if lots * x["margin_perlot"] > x["free_margin"] * 0.85:
            lots = float(
                round_volume_down(x["free_margin"] * 0.85 / x["margin_perlot"], x["step"], x["minimum"], x["maximum"])
            )
        if abs(lots - x["lots"]) > 1e-8:
            mismatches.append(
                {
                    "row": i,
                    "utc": int(x["utc"]),
                    "engine": row["engine"],
                    "native_lots": x["lots"],
                    "current_state_lots": lots,
                }
            )
    return {
        "entries": len(rows),
        "lot_mismatches": mismatches,
        "stale_risk_multipliers": stale,
        "passed": not mismatches and not stale,
        "scope": (
            "Admission arithmetic on native observed entry states; "
            "excluded intents and full model path not reconciled"
        ),
    }


def run():
    folder = QUAL / "ea-integration"
    folder.mkdir(exist_ok=True)
    require(not (folder / "receipt.json").exists(), "native EA integration already complete")
    portable = DEFAULT_PORTABLE_ROOT
    src, guard = tester_only_source()
    (folder / "Include").mkdir(exist_ok=True)
    mq5 = folder / "OwnerTesterOnly.mq5"
    mq5.write_text(src, encoding="utf-8")
    (folder / "Include/Naqex_PropGuard.mqh").write_text(guard, encoding="utf-8")
    shutil.copy2(GUARD.with_name("Naqex_Signals_7E.mqh"), folder / "Include/Naqex_Signals_7E.mqh")
    log = folder / "compile.log"
    _process_run(
        [str(portable / "MetaEditor64.exe"), "/portable", f"/compile:{mq5}",
         f"/include:{portable / 'MQL5'}", f"/log:{log}"],
        portable,
        60,
    )
    require("0 errors, 0 warnings" in log.read_text(encoding="utf-16"), "Tester-only integration compile failed")
    exp = portable / "MQL5/Experts/OwnerQualification"
    exp.mkdir(parents=True, exist_ok=True)
    shutil.copy2(mq5.with_suffix(".ex5"), exp / mq5.with_suffix(".ex5").name)
    files = portable / "MQL5/Files"
    files.mkdir(parents=True, exist_ok=True)
    news = EA.parent / "Files/naqex_red_news_utc.csv"
    destination = files / news.name
    if destination.exists():
        require(sha256_file(destination) == sha256_file(news), "existing portable news changed; do not overwrite")
    else:
        shutil.copy2(news, destination)
    meta, arrays = load()
    registration = {
        "source_sha256": sha256_file(Path(__file__)),
        "parent_ea_sha256": sha256_file(EA),
        "tester_ea_sha256": sha256_file(mq5),
        "tester_guard_sha256": sha256_file(folder / "Include/Naqex_PropGuard.mqh"),
        "window": ["2024-01-02", "2024-12-31"],
        "profiles": list(PROFILES),
        "phases": ["P1", "P2", "FUNDED"],
        "zero_broker_orders": True,
        "virtual_tester_orders": True,
        "automatic_phase_transition": False,
        "scope": (
            "Fixed-phase native integration and entry-state audit; "
            "not same-feed whole-tape reconciliation or payout proof"
        ),
    }
    atomic_write_json(folder / "registration.json", registration)
    started = time.monotonic()
    results = []
    for profile in PROFILES:
        vi = meta["variants"].index({"profile": profile, "capital_usd": 10000})
        for pi, phase in enumerate(("P1", "P2", "FUNDED")):
            tag = profile + "_" + phase
            runfolder = folder / tag
            runfolder.mkdir(exist_ok=True)
            if (runfolder / "result.json").exists():
                results.append(json.loads((runfolder / "result.json").read_bytes()))
                continue
            preset = OUT / f"presets/{profile}_{phase}_RESEARCH_ONLY.set"
            setname = "owner_qualification_" + tag + ".set"
            setfile = portable / "MQL5/Profiles/Tester" / setname
            setfile.parent.mkdir(parents=True, exist_ok=True)
            require(
                all(
                    k + "=true" in preset.read_text(encoding="utf-8")
                    for k in ("InpDryRunLogOnly", "InpGuardDryRunLogOnly", "InpShadowCompareMode")
                ),
                "research preset guards drift",
            )
            setfile.write_bytes(preset.read_bytes())
            report_stem = "owner_qualification_" + tag
            ini = runfolder / "tester.ini"
            ini.write_text(
                "[Charts]\nProfileLast=OwnerQualification_NoCharts\nMaxBars=1\n"
                "[Experts]\nAllowLiveTrading=0\nAllowDllImport=0\nEnabled=0\n"
                "[Tester]\nExpert=OwnerQualification\\OwnerTesterOnly.ex5\n"
                f"ExpertParameters={setname}\nSymbol=USDJPY\nPeriod=M5\nModel=1\nExecutionMode=0\n"
                "Optimization=0\nFromDate=2024.01.02\nToDate=2024.12.31\nForwardMode=0\n"
                "Deposit=10000\nCurrency=USD\nProfitInPips=0\nLeverage=1:100\n"
                f"Report={report_stem}\nReplaceReport=0\nVisual=0\nUseLocal=1\nUseRemote=0\nUseCloud=0\nShutdownTerminal=1\n",
                encoding="ascii",
            )
            # Remove only this probe's previous trace, never terminal/user logs.
            traces = list((portable / "Tester").glob("Agent-*/MQL5/Files/OwnerQualificationEntries.csv"))
            for trace in traces:
                trace.unlink()
            began = time.monotonic()
            rc, failure = None, None
            try:
                rc = _process_run([str(portable / "terminal64.exe"), "/portable", f"/config:{ini}"], portable, 300)
                reports = [
                    p for p in (portable / (report_stem + ".htm"), portable / (report_stem + ".html")) if p.is_file()
                ]
                require(len(reports) == 1, "native HTML report missing")
                report = runfolder / reports[0].name
                shutil.copy2(reports[0], report)
                parsed = parse_v103_mt5_html_positions(report)
                require(
                    parsed.get("ok") is True and parsed["positions_count"] > 0,
                    "native report has no parseable positions",
                )
                require(str(parsed["max_deal_date"])[:4] <= "2024", "native date outside sealed development")
                atomic_write_json(runfolder / "positions.json", parsed)
                traces = list((portable / "Tester").glob("Agent-*/MQL5/Files/OwnerQualificationEntries.csv"))
                require(len(traces) == 1, "native entry trace missing or ambiguous")
                tracefile = runfolder / "entries.csv"
                shutil.copy2(traces[0], tracefile)
                comparison = audit_entries(tracefile, arrays["profiles"][vi, pi])
                row = {
                    "profile": profile,
                    "phase": phase,
                    "native_run_completed": True,
                    "native_report_sha256": sha256_file(report),
                    "positions": parsed["positions_count"],
                    "summary": parsed["summary"],
                    "entry_audit": comparison,
                    "terminal_return_code": rc,
                }
            except (ValueError, FileNotFoundError) as exc:
                failure = str(exc)
                row = {"profile": profile, "phase": phase, "native_run_completed": False, "failure": failure}
            row["elapsed_seconds"] = time.monotonic() - began
            atomic_write_json(runfolder / "result.json", row)
            results.append(row)
            print(
                json.dumps(
                    {
                        "profile": profile,
                        "phase": phase,
                        "completed": row["native_run_completed"],
                        "failure": failure,
                        "elapsed": row["elapsed_seconds"],
                    }
                ),
                flush=True,
            )
    receipt = {
        "rows": results,
        "elapsed_seconds": time.monotonic() - started,
        "all_runs_completed": all(r["native_run_completed"] for r in results),
        "whole_ea_model_parity_certified": False,
        "broker_order_calls": 0,
        "holdout_rows_analysed": 0,
        "spend_vnd": 0,
        "limits": [
            "Tester-only derivative; live flags remain true and non-Tester OnInit is rejected",
            "Fixed phase runs do not prove automatic phase transitions, wallet or payouts",
            "Native broker-feed signals differ from the admitted historical mark cohort; "
            "no unqualified PnL equivalence claim",
        ],
    }
    atomic_write_json(folder / "receipt.json", receipt)
    return receipt


if __name__ == "__main__":
    run()
