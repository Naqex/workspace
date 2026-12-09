"""Registered native real-tick execution-delay diagnostic on consumed October2024.

No broker orders. A Tester-only derivative refuses non-Tester initialization.
Fixed delays emulate terminal execution and do not measure actual network latency.
"""

from __future__ import annotations

import csv
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
from quant_core.io_utils import atomic_write_json, sha256_file

from quant_factory.wave4.same_feed_mt5_parity import DEFAULT_PORTABLE_ROOT, parse_v103_mt5_html_positions
from quant_factory.wave5.owner_execution_qualification import (
    EA,
    GUARD,
    PROFILES,
    QUAL,
    _process_run,
    extract_function,
    require,
)
from quant_factory.wave5.owner_tester_integration import tester_only_source

OUT = QUAL / "native-delay-03"
DELAYS = (0, 100, 200, 500, 1000)
START_UTC = 1728259200  # 2024-10-07 UTC
END_UTC = 1728691200  # 2024-10-12 UTC
SYMBOLS = ("USDJPY", "GBPUSD", "EURJPY", "US100.cash")
ENGINES = frozenset(
    (
        "E1_USDJPY_TOKYO",
        "E2_USDJPY_EXP80",
        "E3_GBPUSD_VH",
        "E4_US100_SESS40",
        "E5_US100_RS1130",
        "E6_EURJPY_VOLCOMP",
        "E7_USDJPY_NY10ET",
    )
)


def percentile(values):
    require(bool(values) and all(np.isfinite(values)), "finite nonempty latency sample required")
    return {
        "n": len(values),
        "p50": float(np.percentile(values, 50)),
        "sample_p95": float(np.percentile(values, 95)),
        "maximum": float(np.max(values)),
    }


def build():
    OUT.mkdir(exist_ok=True)
    require(not (OUT / "results.json").exists(), "completed delay study must not be overwritten")
    require(
        not (OUT / "protocol.json").exists(), "registered delay attempt already exists; inspect instead of overwrite"
    )
    source, guard = tester_only_source()
    # Use the same current fixed EA and exact same signal/lot rules at all delays.
    entry_anchor = "void ProcessIntentAtomicallyV103(const NaqexSignalIntent &it, const double riskMult)\n{"
    require(source.count(entry_anchor) == 1, "entry trace anchor drift")
    source = source.replace(
        entry_anchor,
        entry_anchor + "\n   ulong ownerStartUs=GetMicrosecondCount();"
        "\n   MqlTick ownerBeforeTick; ZeroMemory(ownerBeforeTick); SymbolInfoTick(it.symbol,ownerBeforeTick);",
        1,
    )
    loop_anchor = "         ProcessIntentAtomicallyV103(intents[i], riskMult);"
    require(source.count(loop_anchor) == 1, "decision trace anchor drift")
    source = source.replace(
        loop_anchor,
        "         { g_ownerDecisionTickMs=(long)TimeCurrent()*1000; "
        + "ProcessIntentAtomicallyV103(intents[i], riskMult); }",
        1,
    )
    source = source.replace(
        "CTrade                 g_trade;", "long g_ownerDecisionTickMs=0;\nCTrade                 g_trade;", 1
    )
    anchor = "   RegisterInFlightV103(it, actualRiskPct, 0, true);"
    require(source.count(anchor) == 1, "presend trace anchor drift")
    source = source.replace(anchor, "   double ownerRiskUs=(double)(GetMicrosecondCount()-ownerStartUs);\n" + anchor, 1)
    anchor = "   uint ret = g_trade.ResultRetcode();"
    process = extract_function(source, "void ProcessIntentAtomicallyV103(")
    require(process.count(anchor) == 1, "postsend trace anchor drift")
    trace = r"""
   int oh=FileOpen("OwnerDelayExecutions.csv",FILE_READ|FILE_WRITE|FILE_CSV|FILE_ANSI,',');
   if(oh!=INVALID_HANDLE){
      bool header=(FileSize(oh)==0); FileSeek(oh,0,SEEK_END);
      if(header)FileWrite(oh,"decision_utc","symbol","engine","side","risk_compute_us","native_send_us",
         "retcode","lots","signal_price","fill_price","decision_tick_msc","last_tick_msc","pre_send_tick_msc");
      MqlTick observed; ZeroMemory(observed); SymbolInfoTick(it.symbol,observed);
      FileWrite(oh,(long)it.signal_utc,it.symbol,it.engine_id,it.is_buy?"BUY":"SELL",
        DoubleToString(ownerRiskUs,3),DoubleToString(latMs*1000.,3),(int)g_trade.ResultRetcode(),
        DoubleToString(lots,8),DoubleToString(it.signal_price,8),DoubleToString(g_trade.ResultPrice(),8),
        g_ownerDecisionTickMs,observed.time_msc,ownerBeforeTick.time_msc);
      FileClose(oh);
   }
"""
    source = source.replace(process, process.replace(anchor, anchor + "\n" + trace, 1), 1)
    (OUT / "Include").mkdir(exist_ok=True)
    mq5 = OUT / "OwnerDelayTesterOnly.mq5"
    mq5.write_text(source, encoding="utf-8")
    (OUT / "Include/Naqex_PropGuard.mqh").write_text(guard, encoding="utf-8")
    shutil.copy2(GUARD.with_name("Naqex_Signals_7E.mqh"), OUT / "Include/Naqex_Signals_7E.mqh")
    protocol = {
        "schema": "owner-native-delay-v1",
        "registered_utc": datetime.now(UTC).isoformat(),
        "profiles": list(PROFILES),
        "phase": "P1_FIXED_NOT_LIFECYCLE",
        "from_date": "2024-10-07",
        "to_date": "2024-10-12",
        "model": 4,
        "delays_ms": list(DELAYS),
        "window_selection": "Fixed first full Monday-Friday week of October2024; no strategy tuning",
        "parent_failed_attempt": "../native-delay/protocol.json",
        "attempt_reason": (
            "First monthly0ms job timed out240s during cold tick loading; fail-fast, owned job cleanup, "
            "smaller fixed window registered before any completed delay outcome"
        ),
        "scope": "Native Tester fixed execution-delay scenarios; real tick source evidence audited separately",
        "ea_sha256": sha256_file(EA),
        "source_sha256": sha256_file(Path(__file__)),
        "tester_source_sha256": sha256_file(mq5),
        "guard_sha256": sha256_file(OUT / "Include/Naqex_PropGuard.mqh"),
        "holdout_rows_analysed": 0,
        "broker_order_calls": 0,
        "spend_vnd": 0,
        "claims_forbidden": [
            "native_send_us is not real broker latency",
            "Model4 label alone does not certify complete real ticks",
            "a calendar month cannot qualify long-term expected return",
            "decision_tick_msc is second-resolution chart clock, not a millisecond signal-generation timestamp",
        ],
        "tester_schedule_limit": (
            "Inherited EA Tester OnTick throttles to one cycle per simulated second; live OnTick does not"
        ),
    }
    p = OUT / "protocol.json"
    if p.exists():
        old = json.loads(p.read_bytes())
        protocol["registered_utc"] = old["registered_utc"]
        require(old == protocol, "delay protocol drift: new attempt required")
    else:
        atomic_write_json(p, protocol)
    return mq5, protocol


def decode(path):
    raw = path.read_bytes()
    return raw.decode("utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig", errors="replace")


def summarize_trace(path):
    with path.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    require(bool(rows), "no native delay entries")
    decisions = []
    for row in rows:
        at = int(row["decision_utc"])
        require(str(at) == row["decision_utc"], "noninteger native decision timestamp")
        require(START_UTC <= at < END_UTC, "delay entry outside fixed sealed development week")
        require(row["symbol"] in SYMBOLS and row["side"] in ("BUY", "SELL"), "unknown delay trace symbol/side")
        require(row["engine"] in ENGINES, "unknown native delay engine")
        for stamp in ("decision_tick_msc", "last_tick_msc", "pre_send_tick_msc"):
            ts = int(row[stamp])
            require(str(ts) == row[stamp], "noninteger native tick timestamp")
            require(START_UTC * 1000 <= ts < END_UTC * 1000, "delay trace tick outside sealed week")
        require(int(row["last_tick_msc"]) >= int(row["pre_send_tick_msc"]), "observed tick precedes pre-send quote")
        require(str(int(row["retcode"])) == row["retcode"], "noninteger native return code")
        require(10004 <= int(row["retcode"]) <= 10046, "unknown native return code")
        for key in ("risk_compute_us", "native_send_us", "lots", "signal_price", "fill_price"):
            value = float(row[key])
            require(np.isfinite(value) and value >= 0, "invalid delay trace numeric")
        require(float(row["lots"]) > 0, "nonpositive delay volume")
        require(float(row["signal_price"]) > 0, "nonpositive native signal price")
        if row["retcode"] in ("10009", "10010"):
            require(float(row["fill_price"]) > 0, "filled result without positive fill price")
        decisions.append((row["engine"], at, row["side"]))
    return {
        "entries": len(rows),
        "decisions": decisions,
        "compute_microseconds_tester_host": percentile([float(r["risk_compute_us"]) for r in rows]),
        "send_microseconds_tester_host": percentile([float(r["native_send_us"]) for r in rows]),
        "retcodes": {code: sum(r["retcode"] == code for r in rows) for code in sorted({r["retcode"] for r in rows})},
        "executed_price_adverse_delta_by_symbol": {
            sym: percentile(
                [
                    (float(r["fill_price"]) - float(r["signal_price"])) * (1 if r["side"] == "BUY" else -1)
                    for r in rows
                    if r["symbol"] == sym and float(r["fill_price"]) > 0
                ]
            )
            for sym in SYMBOLS
            if any(r["symbol"] == sym and float(r["fill_price"]) > 0 for r in rows)
        },
        "warning": "Price deltas retain symbol price units, not portfolio USD cost",
    }


def run_owned(argv, cwd, timeout):
    """Reuse the owned Job Object so timeout cannot orphan MetaTester."""
    require(os.name == "nt", "native delay requires Windows")
    import ctypes

    foundation = DEFAULT_PORTABLE_ROOT.parents[1] / "projects/trader/foundation_v2"
    sys.path.insert(0, str(foundation))
    from trading_workspace_v2.nautilus_worker import _WorkerOwnedJob

    job = _WorkerOwnedJob()
    startup = subprocess.STARTUPINFO()
    startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startup.wShowWindow = 0
    process = None
    try:
        process = subprocess.Popen(
            argv,
            cwd=cwd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            startupinfo=startup,
            creationflags=0x00000004  # CREATE_SUSPENDED; Python does not export this Windows flag.
            | subprocess.CREATE_NO_WINDOW
            | subprocess.BELOW_NORMAL_PRIORITY_CLASS,
        )
        job.assign(process)
        resume = ctypes.WinDLL("ntdll").NtResumeProcess
        resume.argtypes = [ctypes.c_void_p]
        resume.restype = ctypes.c_long
        require(resume(int(process._handle)) == 0, "owned process resume failed")
        return process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        raise ValueError("native delay timed out; owned job tree closed") from None
    finally:
        job.close()
        if process is not None and process.poll() is None:
            process.wait(timeout=10)


def run():
    if os.name == "nt":
        from quant_factory.wave5.owner_readonly_observation import terminal_identities

        require(not terminal_identities(), "native terminal busy; respect serialized lease")
    mq5, protocol = build()
    log = OUT / "compile.log"
    _process_run(
        [
            str(DEFAULT_PORTABLE_ROOT / "MetaEditor64.exe"),
            "/portable",
            f"/compile:{mq5}",
            f"/include:{DEFAULT_PORTABLE_ROOT / 'MQL5'}",
            f"/log:{log}",
        ],
        DEFAULT_PORTABLE_ROOT,
        60,
    )
    require("0 errors, 0 warnings" in decode(log), "delay derivative failed native compile")
    experts = DEFAULT_PORTABLE_ROOT / "MQL5/Experts/OwnerQualification"
    experts.mkdir(exist_ok=True)
    shutil.copy2(mq5.with_suffix(".ex5"), experts / mq5.with_suffix(".ex5").name)
    started = time.monotonic()
    results = []
    # Alternate profile order at each delay; common historical feed/window.
    for i, delay in enumerate(DELAYS):
        for profile in PROFILES if i % 2 == 0 else tuple(reversed(PROFILES)):
            tag = profile + "_" + str(delay) + "ms"
            folder = OUT / tag
            folder.mkdir(exist_ok=True)
            require(not (folder / "result.json").exists(), "native delay case already exists; no unbound resume")
            setname = "owner_delay_" + tag + ".set"
            preset = DEFAULT_PORTABLE_ROOT / "MQL5/Profiles/Tester" / setname
            preset.write_bytes((QUAL.parent / "presets" / f"{profile}_P1_RESEARCH_ONLY.set").read_bytes())
            stem = "owner_delay03_" + tag
            require(not (DEFAULT_PORTABLE_ROOT / (stem + ".htm")).exists(), "stale delay report")
            ini = folder / "tester.ini"
            ini.write_text(
                "[Charts]\nProfileLast=OwnerQualification_NoCharts\nMaxBars=1\n"
                "[Experts]\nEnabled=0\nAllowLiveTrading=0\nAllowDllImport=0\n"
                "[Tester]\nExpert=OwnerQualification\\OwnerDelayTesterOnly.ex5\n"
                f"ExpertParameters={setname}\nSymbol=USDJPY\nPeriod=M5\nModel=4\nExecutionMode={delay}\n"
                "Optimization=0\nFromDate=2024.10.07\nToDate=2024.10.12\nForwardMode=0\nDeposit=10000\n"
                f"Currency=USD\nLeverage=1:100\nReport={stem}\nReplaceReport=0\nVisual=0\nUseLocal=1\n"
                "UseRemote=0\nUseCloud=0\nShutdownTerminal=1\n",
                encoding="ascii",
            )
            agents = DEFAULT_PORTABLE_ROOT / "Tester"
            for trace in agents.glob("Agent-*/MQL5/Files/OwnerDelayExecutions.csv"):
                trace.unlink()
            before = {p: p.stat().st_size for p in agents.glob("Agent-*/logs/*.log")}
            at = time.monotonic()
            try:
                rc = run_owned(
                    [str(DEFAULT_PORTABLE_ROOT / "terminal64.exe"), "/portable", f"/config:{ini}"],
                    DEFAULT_PORTABLE_ROOT,
                    600,
                )
                report = DEFAULT_PORTABLE_ROOT / (stem + ".htm")
                require(report.is_file(), "native real-tick report missing")
                shutil.copy2(report, folder / report.name)
                parsed = parse_v103_mt5_html_positions(folder / report.name)
                require(parsed.get("ok") is True and parsed["positions_count"] > 0, "no native delay positions")
                atomic_write_json(folder / "positions.json", parsed)
                traces = list(agents.glob("Agent-*/MQL5/Files/OwnerDelayExecutions.csv"))
                require(len(traces) == 1, "delay trace missing/ambiguous")
                shutil.copy2(traces[0], folder / "entries.csv")
                trace = summarize_trace(folder / "entries.csv")
                log_chunks = []
                for lp in agents.glob("Agent-*/logs/*.log"):
                    raw = lp.read_bytes()
                    start = before.get(lp, 0)
                    if len(raw) > start:
                        chunk = raw[start:]
                        log_chunks.append(chunk.decode("utf-16-le", errors="replace"))
                auditlog = "\n".join(log_chunks)
                (folder / "agent.log").write_text(auditlog, encoding="utf-8")
                real = {
                    sym: bool(re.search(re.escape(sym) + r".*(?:real ticks|ticks synchronized)", auditlog, re.I))
                    for sym in SYMBOLS
                }
                issues = [
                    line
                    for line in auditlog.splitlines()
                    if re.search(
                        r"(?:ticks absent|real ticks discarded|no real ticks|generated ticks|ticks mismatch)",
                        line,
                        re.I,
                    )
                ]
                row = {
                    "profile": profile,
                    "delay_ms": delay,
                    "completed": True,
                    "virtual_tester_only": True,
                    "summary": parsed["summary"],
                    "positions": parsed["positions_count"],
                    "trace": trace,
                    "return_code": rc,
                    "elapsed_seconds": time.monotonic() - at,
                    "report_sha256": sha256_file(folder / report.name),
                    "entries_sha256": sha256_file(folder / "entries.csv"),
                    "agent_log_sha256": sha256_file(folder / "agent.log"),
                    "real_tick_log_evidence": real,
                    "tick_quality_issues": issues,
                    "complete_real_tick_coverage_certified": False,
                }
            except (ValueError, FileNotFoundError) as exc:
                row = {
                    "profile": profile,
                    "delay_ms": delay,
                    "completed": False,
                    "failure": str(exc),
                    "elapsed_seconds": time.monotonic() - at,
                }
            atomic_write_json(folder / "result.json", row)
            results.append(row)
            atomic_write_json(
                OUT / "progress.json",
                {"done": len(results), "total": 10, "last_case": tag, "elapsed_seconds": time.monotonic() - started},
            )
            print(
                json.dumps({"case": tag, "completed": row["completed"], "seconds": row["elapsed_seconds"]}), flush=True
            )
            if not row["completed"]:
                atomic_write_json(
                    OUT / "incomplete.json",
                    {
                        "rows": results,
                        "complete": False,
                        "reason": "Stopped at first failed case; inspect before retry",
                        "broker_order_calls": 0,
                        "holdout_rows_analysed": 0,
                    },
                )
                return None
    require(sha256_file(EA) == protocol["ea_sha256"], "EA drift during delay study")
    result = {
        "protocol_sha256": sha256_file(OUT / "protocol.json"),
        "rows": results,
        "complete": all(r["completed"] for r in results),
        "elapsed_seconds": time.monotonic() - started,
        "broker_order_calls": 0,
        "holdout_rows_analysed": 0,
        "spend_vnd": 0,
        "measured_real_execution_latency": False,
    }
    atomic_write_json(OUT / "results.json", result)
    return result


if __name__ == "__main__":
    run()
