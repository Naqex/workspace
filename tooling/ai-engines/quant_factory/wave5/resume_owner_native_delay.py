"""Resume only four missing delay cases; keep six completed cases hash-bound.

No signal/risk change. Clear StartUp script explicitly to isolate Tester from
previous read-only script configuration. Never overwrite the failed attempt.
"""

from __future__ import annotations

import json
import shutil
import time
from pathlib import Path

from quant_core.io_utils import atomic_write_json, sha256_file

from quant_factory.wave4.same_feed_mt5_parity import DEFAULT_PORTABLE_ROOT, parse_v103_mt5_html_positions
from quant_factory.wave5.owner_execution_qualification import PROFILES, QUAL, require
from quant_factory.wave5.owner_native_delay import run_owned, summarize_trace
from quant_factory.wave5.owner_readonly_observation import terminal_identities

OUT = QUAL / "native-delay-04"


def run():
    require(not terminal_identities(), "native terminal busy")
    OUT.mkdir(exist_ok=True)
    require(not (OUT / "protocol.json").exists(), "resume registration exists; no overwrite")
    parent = QUAL / "native-delay-03"
    protocol = json.loads((parent / "protocol.json").read_bytes())
    compiled = parent / "OwnerDelayTesterOnly.ex5"
    source = parent / "OwnerDelayTesterOnly.mq5"
    require(sha256_file(source) == protocol["tester_source_sha256"], "parent MQL drift")
    rows = []
    for path in parent.glob("*/result.json"):
        row = json.loads(path.read_bytes())
        if not row.get("completed"):
            continue
        folder = path.parent
        reports = list(folder.glob("*.htm"))
        require(
            len(reports) == 1 and sha256_file(reports[0]) == row["report_sha256"], "completed report binding mismatch"
        )
        require(sha256_file(folder / "entries.csv") == row["entries_sha256"], "completed entry binding mismatch")
        require(sha256_file(folder / "agent.log") == row["agent_log_sha256"], "completed log binding mismatch")
        rows.append({**row, "raw_attempt": "native-delay-03", "reused_completed_case": True})
    require(len(rows) == 6, "expected six completed 0/100/200 peers")
    require(
        {(r["profile"], r["delay_ms"]) for r in rows}
        == {(profile, delay) for profile in PROFILES for delay in (0, 100, 200)},
        "completed peers must be the exact unique baseline grid",
    )
    atomic_write_json(
        OUT / "protocol.json",
        {
            "schema": "owner-delay-resume-v1",
            "parent_protocol_sha256": sha256_file(parent / "protocol.json"),
            "parent_tester_source_sha256": sha256_file(source),
            "compiled_ex5_sha256": sha256_file(compiled),
            "runner_sha256": sha256_file(Path(__file__)),
            "reused_cases": [(r["profile"], r["delay_ms"]) for r in rows],
            "remaining_cases": [(p, d) for d in (500, 1000) for p in PROFILES],
            "reason": (
                "Terminal exited0 during synchronization at500ms, no report; "
                "preserve failure, bounded retry only missing peers"
            ),
            "changes": "Clear StartUp Expert/Script and disable StartUp ShutdownTerminal, keeping Tester shutdown1",
            "signal_risk_fill_model_unchanged": True,
            "broker_order_calls": 0,
            "holdout_rows_analysed": 0,
        },
    )
    dest = DEFAULT_PORTABLE_ROOT / "MQL5/Experts/OwnerQualification" / compiled.name
    require(dest.is_file() and sha256_file(dest) == sha256_file(compiled), "compiled native tester changed")
    started = time.monotonic()
    for delay in (500, 1000):
        for profile in PROFILES:
            require(not terminal_identities(), "terminal cleanup incomplete before case")
            tag = profile + "_" + str(delay) + "ms"
            folder = OUT / tag
            folder.mkdir()
            setname = "owner_delay04_" + tag + ".set"
            preset = DEFAULT_PORTABLE_ROOT / "MQL5/Profiles/Tester" / setname
            shutil.copy2(QUAL.parent / "presets" / f"{profile}_P1_RESEARCH_ONLY.set", preset)
            stem = "owner_delay04_" + tag
            ini = folder / "tester.ini"
            ini.write_text(
                "[Common]\nNewsEnable=0\n[Charts]\nProfileLast=OwnerQualification_NoCharts\nMaxBars=1\n"
                "[StartUp]\nExpert=\nScript=\nShutdownTerminal=0\n"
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
            wall = time.time()
            rc = None
            try:
                rc = run_owned(
                    [str(DEFAULT_PORTABLE_ROOT / "terminal64.exe"), "/portable", f"/config:{ini}"],
                    DEFAULT_PORTABLE_ROOT,
                    600,
                )
                report = DEFAULT_PORTABLE_ROOT / (stem + ".htm")
                require(report.is_file() and report.stat().st_mtime >= wall - 1, "fresh native report missing")
                shutil.copy2(report, folder / report.name)
                parsed = parse_v103_mt5_html_positions(folder / report.name)
                require(parsed.get("ok") is True and parsed["positions_count"] > 0, "native positions missing")
                atomic_write_json(folder / "positions.json", parsed)
                traces = list(agents.glob("Agent-*/MQL5/Files/OwnerDelayExecutions.csv"))
                require(len(traces) == 1, "delay trace missing/ambiguous")
                shutil.copy2(traces[0], folder / "entries.csv")
                trace = summarize_trace(folder / "entries.csv")
                chunks = []
                for path in agents.glob("Agent-*/logs/*.log"):
                    raw = path.read_bytes()
                    offset = before.get(path, 0)
                    if len(raw) > offset:
                        chunks.append(raw[offset:].decode("utf-16-le", errors="replace"))
                text = "\n".join(chunks)
                (folder / "agent.log").write_text(text, encoding="utf-8")
                issues = [
                    line
                    for line in text.splitlines()
                    if any(
                        s in line.lower()
                        for s in (
                            "ticks absent",
                            "real ticks discarded",
                            "no real ticks",
                            "generated ticks",
                            "ticks mismatch",
                        )
                    )
                ]
                row = {
                    "profile": profile,
                    "delay_ms": delay,
                    "completed": True,
                    "summary": parsed["summary"],
                    "positions": parsed["positions_count"],
                    "trace": trace,
                    "return_code": rc,
                    "elapsed_seconds": time.monotonic() - at,
                    "report_sha256": sha256_file(folder / report.name),
                    "entries_sha256": sha256_file(folder / "entries.csv"),
                    "agent_log_sha256": sha256_file(folder / "agent.log"),
                    "tick_quality_issues": issues,
                    "raw_attempt": "native-delay-04",
                    "reused_completed_case": False,
                    "complete_real_tick_coverage_certified": False,
                    "virtual_tester_only": True,
                }
            except (ValueError, FileNotFoundError) as exc:
                row = {
                    "profile": profile,
                    "delay_ms": delay,
                    "completed": False,
                    "failure": str(exc),
                    "return_code": rc,
                    "elapsed_seconds": time.monotonic() - at,
                }
            atomic_write_json(folder / "result.json", row)
            rows.append(row)
            print(
                json.dumps({"case": tag, "completed": row["completed"], "seconds": row["elapsed_seconds"]}), flush=True
            )
            if not row["completed"]:
                atomic_write_json(OUT / "incomplete.json", {"rows": rows, "complete": False})
                return
    result = {
        "complete": True,
        "rows": rows,
        "protocol_sha256": sha256_file(OUT / "protocol.json"),
        "elapsed_seconds": time.monotonic() - started,
        "reused_completed_cases": 6,
        "new_cases": 4,
        "broker_order_calls": 0,
        "holdout_rows_analysed": 0,
        "spend_vnd": 0,
        "measured_real_execution_latency": False,
    }
    atomic_write_json(OUT / "results.json", result)
    print(json.dumps({"complete": True, "cases": len(rows)}), flush=True)
    return result


if __name__ == "__main__":
    run()
