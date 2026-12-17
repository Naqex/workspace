"""Frozen T3/C10 qualification: native arithmetic, cost sensitivity, evidence gates.

Native probes execute extracted pure EA functions, never orders or price history.
This is not a whole-EA or broker execution certification.
"""

from __future__ import annotations

import csv
import itertools
import json
import math
import os
import shutil
import subprocess
import time
from pathlib import Path

from quant_core.io_utils import atomic_write_json, sha256_file

from quant_factory.wave5.owner_event_inputs import OUT, load
from quant_factory.wave5.owner_event_kernel import phase_risk_multiplier, round_volume_down

ROOT = Path(__file__).resolve().parents[4]
QUAL = OUT / "qualification"
PROFILES = ("T3_BALANCED_EV", "C10_NEWS_ON")
FACTORS = (1.0, 1.1, 1.2, 1.25, 1.3, 1.4, 1.5, 1.75, 2.0)
EA = ROOT / "tooling/ai-engines/exports/Naqex_Master_Prop7E_v103_ParityResearch.mq5"
GUARD = EA.parent / "Include/Naqex_PropGuard.mqh"
RISK_NAMES = (
    "InpBasePhaseMult",
    "InpTargetProfitPct",
    "InpProfitLockPct",
    "InpProfitLockMult",
    "InpAmberDdPct",
    "InpAmberMult",
    "InpRedDdPct",
    "InpRedMult",
    "InpKillDailyDdPct",
    "InpKillStaticDdPct",
    "InpSizingMode",
    "InpMaxSymbolRiskPct",
    "InpMaxUsdClusterPct",
    "InpMaxJpyClusterPct",
    "InpMaxIdxClusterPct",
    "InpMaxTotalOpenRiskPct",
)


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def extract_function(text, signature):
    start = text.index(signature)
    brace = text.index("{", start)
    depth = 1
    end = brace + 1
    while depth and end < len(text):
        depth += (text[end] == "{") - (text[end] == "}")
        end += 1
    require(depth == 0, "unbalanced source function")
    return text[start:end]


def register():
    """Idempotent fixed experiment registration; refuses altered existing scopes."""
    meta, _ = load()
    result = OUT / "study/results.json"
    base = json.loads(result.read_bytes())
    protocol = {
        "schema": "owner-execution-qualification-v1",
        "profiles": list(PROFILES),
        "capital_usd": 10000,
        "wallet": {
            "budget_vnd": 10000000,
            "excluded_vnd": 5000000,
            "initial_tickets": 2,
            "initial_sale_tickets": 2,
            "exam_cap": 2,
            "reinvest": 0.4,
            "timing": 0,
            "recoup": False,
            "next_package": 10000,
        },
        "cost_factors": list(FACTORS),
        "paths": 1024,
        "horizon": 756,
        "seed": base["protocol"]["seeds"][2],
        "block_len": 5,
        "selection": "Fixed matched controls only; no new optimization or signal/risk variants",
        "endpoint_reuse": "Reuse audited 1.0/1.5 raw archives; same shared bootstrap paths",
        "sources": base["protocol"]["source_sha256"],
        "input_sha256": meta["arrays_sha256"],
        "parent_results_sha256": sha256_file(result),
        "ea_sha256": sha256_file(EA),
        "guard_sha256": sha256_file(GUARD),
        "source_sha256": sha256_file(Path(__file__)),
        "checks": [
            "native formula+volume+inflight functions",
            "historical dry-run intent integration",
            "cost response without monotonicity assumption",
            "prospective quote-only readiness",
        ],
        "pass_policy": "Report independent gates; missing native whole-EA/fill evidence never promotes a profile",
        "data_scope": (
            "Consumed 2018-2024; no 2025+ historical data; "
            "live quote-only is a separate prospective observation"
        ),
        "holdout_rows_analysed": 0,
        "order_send_count": 0,
        "spend_vnd": 0,
    }
    QUAL.mkdir(exist_ok=True)
    path = QUAL / "protocol.json"
    if path.exists():
        require(json.loads(path.read_bytes()) == protocol, "existing qualification registration differs")
    else:
        atomic_write_json(path, protocol)
    return protocol


def fixtures():
    meta, arrays = load()
    rows, expected = [], []
    for profile in PROFILES:
        vi = meta["variants"].index({"profile": profile, "capital_usd": 10000})
        for pi, phase in enumerate(("P1", "P2", "FUNDED")):
            s = arrays["profiles"][vi, pi]
            for daily, static, profit, kind in itertools.product(
                (0.0, 2.49, 3.5, 4.249999, 4.25),
                (0.0, 4.499999, 4.5, 7.0, 9.5),
                (0.0, 3.0, 8.0, 9.99999, 10.0),
                range(4),
            ):
                balance = (9500.0, 10000.0, 10900.0, 10000.0)[kind]
                base_pct = (0.5, 0.16, 0.75, 0.01)[kind]
                raw_loss = (100.0, 650.0, 900.0, 10000.0)[kind]
                remaining = (3.0, 0.012, 0.2, 3.0)[kind]
                free = (10000.0, 2.0, 20.0, 10000.0)[kind]
                margin = (1000.0, 1000.0, 1000.0, 1000.0)[kind]
                mult = float(phase_risk_multiplier(daily, static, profit, s))
                allowed = min(base_pct * mult, remaining)
                lots = float(round_volume_down(balance * allowed / 100 * 0.95 / raw_loss, 0.01, 0.01, 100.0))
                if allowed <= 0.01 or free <= 0:
                    lots = 0.0
                elif lots * margin > free * 0.85:
                    lots = float(round_volume_down(lots * free * 0.85 / (lots * margin), 0.01, 0.01, 100.0))
                row_id = len(rows)
                rows.append([row_id, daily, static, profit, balance, base_pct, raw_loss, remaining, free, margin, *s])
                expected.append(
                    {
                        "id": row_id,
                        "profile": profile,
                        "phase": phase,
                        "multiplier": mult,
                        "allowed_pct": allowed,
                        "lots": lots,
                    }
                )
    return rows, expected


def write_native_probe():
    register()
    folder = QUAL / "native"
    folder.mkdir(exist_ok=True)
    source = EA.read_text(encoding="utf-8")
    guard = GUARD.read_text(encoding="utf-8")
    risk = extract_function(source, "double ComputePhaseRiskMultiplierV103(")
    resolution = extract_function(source, "int InFlightResolutionV103(")
    rounder = extract_function(guard, "static double RoundVolumeDownToStep(").replace("static double", "double", 1)
    digits = extract_function(guard, "static int ComputeVolumeDigits(").replace("static int", "int", 1)
    declarations = "\n".join("double " + name + ";" for name in RISK_NAMES)
    assignments = "\n".join(f"{name}=FileReadNumber(f);" for name in RISK_NAMES)
    # Input target is stored as a fraction, while the EA input is a percent.
    assignments += "\nInpTargetProfitPct *= 100.0;"
    declarations += "\nint InpProfitLockBasisMode=0;"
    body = r"""
void OnStart()
{
  if(TerminalInfoInteger(TERMINAL_TRADE_ALLOWED)) { Print("OWNER_PROBE_UNSAFE"); return; }
  int f=FileOpen("owner_vectors.csv", FILE_READ|FILE_CSV|FILE_ANSI, ',');
  if(f==INVALID_HANDLE) { Print("OWNER_PROBE_MISSING_INPUT"); return; }
  int out=FileOpen("owner_native.csv", FILE_WRITE|FILE_CSV|FILE_ANSI, ',');
  if(out==INVALID_HANDLE) { FileClose(f); return; }
  FileWrite(out,"id","multiplier","allowed_pct","lots");
  int count=0;
  while(!FileIsEnding(f)) {
    int id=(int)FileReadNumber(f);
    double daily=FileReadNumber(f),stat=FileReadNumber(f),profit=FileReadNumber(f);
    double bal=FileReadNumber(f),baseRisk=FileReadNumber(f),lossPerLot=FileReadNumber(f);
    double headroom=FileReadNumber(f),freeMargin=FileReadNumber(f),marginPerLot=FileReadNumber(f);
    __ASSIGN__
    string regime="";
    double mult=ComputePhaseRiskMultiplierV103(daily,stat,profit,profit,regime);
    double allowedRiskPct=MathMin(baseRisk*mult,headroom);
    double riskMoney = bal * (allowedRiskPct / 100.0) * 0.95;
    double lots=RoundVolumeDownToStep(riskMoney/lossPerLot,.01,.01,100.);
    if(allowedRiskPct<=.01 || freeMargin<=0.) lots=0.;
    else if(lots*marginPerLot>freeMargin*.85)
      lots=RoundVolumeDownToStep(lots*(freeMargin*.85)/(lots*marginPerLot),.01,.01,100.);
    FileWrite(out,id,DoubleToString(mult,14),DoubleToString(allowedRiskPct,14),DoubleToString(lots,8));
    count++;
  }
  FileClose(f); FileClose(out);
  int rec=FileOpen("owner_recovery.csv",FILE_WRITE|FILE_CSV|FILE_ANSI,',');
  FileWrite(rec,"id","resolution");
  int rid=0;
  for(int connected=0;connected<=1;connected++)
  for(int snapshot=0;snapshot<=1;snapshot++)
  for(int binding=0;binding<=1;binding++)
  for(int active=0;active<=1;active++)
  for(int ticket=0;ticket<=1;ticket++)
  for(int history=0;history<=1;history++)
  for(int state=0;state<5;state++)
  for(int fill=0;fill<=1;fill++) {
    long states[5]={ORDER_STATE_FILLED,ORDER_STATE_CANCELED,ORDER_STATE_REJECTED,
                    ORDER_STATE_EXPIRED,ORDER_STATE_PARTIAL};
    FileWrite(rec,rid++,InFlightResolutionV103((bool)connected,(bool)snapshot,(bool)binding,
              (bool)active,(ulong)ticket,(bool)history,states[state],(bool)fill));
  }
  FileClose(rec);
  PrintFormat("OWNER_NATIVE_DONE rows=%d recovery=%d",count,rid);
}
""".replace("__ASSIGN__", assignments)
    text = (
        "#property strict\n"
        + declarations
        + "\n"
        + risk
        + "\n"
        + digits
        + "\n"
        + rounder
        + "\n"
        + resolution
        + "\n"
        + body
    )
    require(
        not any(token in text for token in ("OrderSend", "CopyRates", "CopyTicks", "HistorySelect", "WebRequest")),
        "unsafe native probe",
    )
    (folder / "OwnerFormulaProbe.mq5").write_text(text, encoding="utf-8")
    rows, expected = fixtures()
    with (folder / "owner_vectors.csv").open("w", newline="", encoding="ascii") as handle:
        csv.writer(handle).writerows(rows)
    atomic_write_json(folder / "expected.json", expected)
    atomic_write_json(
        folder / "probe-source.json",
        {
            "ea_sha256": sha256_file(EA),
            "guard_sha256": sha256_file(GUARD),
            "pure_functions_extracted": [
                "ComputePhaseRiskMultiplierV103",
                "ComputeVolumeDigits",
                "RoundVolumeDownToStep",
                "InFlightResolutionV103",
            ],
            "generated_sha256": sha256_file(folder / "OwnerFormulaProbe.mq5"),
            "vectors": len(rows),
            "scope": "Extracted native arithmetic/recovery; not whole-EA order or lifecycle parity",
        },
    )
    return folder


def compare_native(output, expected):
    with Path(output).open(encoding="utf-8-sig", newline="") as handle:
        actual = list(csv.DictReader(handle))
    require(len(actual) == len(expected), "native vector coverage")
    max_error = 0.0
    for row, want in zip(actual, expected, strict=True):
        require(int(row["id"]) == want["id"], "native identity/order mismatch")
        for key in ("multiplier", "allowed_pct", "lots"):
            value = float(row[key])
            require(math.isfinite(value), "nonfinite native result")
            error = abs(value - want[key])
            max_error = max(max_error, error)
            require(error <= (1e-10 if key != "lots" else 1e-8), "native " + key + " mismatch")
    return {"passed": True, "vectors": len(expected), "max_absolute_error": max_error}


def compare_recovery(path):
    with Path(path).open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    params = itertools.product(range(2), range(2), range(2), range(2), range(2), range(2), range(5), range(2))
    require(len(rows) == 640, "recovery coverage")
    for i, (connected, snapshot, binding, active, ticket, history, state, fill) in enumerate(params):
        expected = 0
        if connected and snapshot and binding and not active and ticket and history:
            expected = 1 if state == 0 or (state in (1, 2, 3) and fill) else 2 if state in (1, 2, 3) else 0
        require(int(rows[i]["id"]) == i and int(rows[i]["resolution"]) == expected, "recovery mismatch")
    return {"passed": True, "vectors": len(rows), "filesystem_crash_restart_tested": False}


def _process_run(argv, cwd, timeout):
    kernel = None
    job_handle = None
    suspended = False
    startup = subprocess.STARTUPINFO() if os.name == "nt" else None
    if startup is not None:
        startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startup.wShowWindow = 0
    flags = (subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS) if os.name == "nt" else 0
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        class JobBasicLimits(ctypes.Structure):
            _fields_ = [
                ("process_time", ctypes.c_longlong),
                ("job_time", ctypes.c_longlong),
                ("flags", wintypes.DWORD),
                ("minimum_working_set", ctypes.c_size_t),
                ("maximum_working_set", ctypes.c_size_t),
                ("active_process_limit", wintypes.DWORD),
                ("affinity_mask", ctypes.c_size_t),
                ("priority_class", wintypes.DWORD),
                ("scheduling_class", wintypes.DWORD),
            ]

        class JobIoCounters(ctypes.Structure):
            _fields_ = [
                (name, ctypes.c_ulonglong)
                for name in ("read", "write", "other", "read_bytes", "write_bytes", "other_bytes")
            ]

        class JobExtendedLimits(ctypes.Structure):
            _fields_ = [
                ("basic", JobBasicLimits),
                ("io", JobIoCounters),
                ("process_memory_limit", ctypes.c_size_t),
                ("job_memory_limit", ctypes.c_size_t),
                ("peak_process_memory_used", ctypes.c_size_t),
                ("peak_job_memory_used", ctypes.c_size_t),
            ]

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        kernel.CreateJobObjectW.restype = wintypes.HANDLE
        kernel.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        kernel.SetInformationJobObject.restype = wintypes.BOOL
        kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        kernel.AssignProcessToJobObject.restype = wintypes.BOOL
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        job_handle = kernel.CreateJobObjectW(None, None)
        if not job_handle:
            raise ctypes.WinError(ctypes.get_last_error())
        limits = JobExtendedLimits()
        limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not kernel.SetInformationJobObject(job_handle, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
            error = ctypes.get_last_error()
            kernel.CloseHandle(job_handle)
            raise ctypes.WinError(error)
        suspended = True
        flags |= 0x00000004  # CREATE_SUSPENDED
    process = None
    try:
        process = subprocess.Popen(
            argv, cwd=cwd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, startupinfo=startup, creationflags=flags
        )
        if suspended and kernel is not None and job_handle is not None:
            process_handle = wintypes.HANDLE(int(process._handle))
            if not kernel.AssignProcessToJobObject(job_handle, process_handle):
                raise ctypes.WinError(ctypes.get_last_error())
            resume = ctypes.WinDLL("ntdll").NtResumeProcess
            resume.argtypes = [ctypes.c_void_p]
            resume.restype = ctypes.c_long
            if resume(int(process._handle)) != 0:
                raise OSError("NtResumeProcess failed")
        return process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
        raise ValueError("owned native process timed out") from None
    finally:
        if kernel is not None and job_handle is not None:
            kernel.CloseHandle(job_handle)
        if process is not None and process.poll() is None:
            process.terminate()
            process.wait(timeout=10)


def run_native_probe():
    from quant_factory.wave4.ftmo_m1_exporter import DEFAULT_PORTABLE_ROOT

    folder = write_native_probe()
    portable = folder / "portable"
    require(not (folder / "native-receipt.json").exists(), "native receipt exists; inspect instead of rerun")
    portable.mkdir(exist_ok=True)
    source = DEFAULT_PORTABLE_ROOT
    for name in ("terminal64.exe", "metaeditor64.exe", "metatester64.exe"):
        if not (portable / name).exists():
            shutil.copy2(source / name, portable / name)
    scripts = portable / "MQL5/Scripts"
    files = portable / "MQL5/Files"
    scripts.mkdir(parents=True, exist_ok=True)
    files.mkdir(parents=True, exist_ok=True)
    mq5 = scripts / "OwnerFormulaProbe.mq5"
    shutil.copy2(folder / mq5.name, mq5)
    shutil.copy2(folder / "owner_vectors.csv", files / "owner_vectors.csv")
    logfile = folder / "compile.log"
    rc = _process_run(
        [str(portable / "metaeditor64.exe"), "/portable", f"/compile:{mq5}", f"/log:{logfile}"], portable, 60
    )
    raw = logfile.read_bytes()
    log = raw.decode("utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig", errors="replace")
    require("0 errors, 0 warnings" in log and mq5.with_suffix(".ex5").is_file(), "native compilation failed")
    ini = folder / "startup.ini"
    ini.write_text(
        "[Common]\nKeepPrivate=0\nNewsEnable=0\n[Charts]\nMaxBars=1\n"
        "[Experts]\nEnabled=1\nAllowLiveTrading=0\nAllowDllImport=0\n"
        "[StartUp]\nScript=OwnerFormulaProbe\nSymbol=EURUSD\nPeriod=M1\nShutdownTerminal=1\n",
        encoding="ascii",
    )
    started = time.monotonic()
    terminal_rc = None
    failure = None
    try:
        terminal_rc = _process_run([str(portable / "terminal64.exe"), "/portable", f"/config:{ini}"], portable, 50)
        expected = json.loads((folder / "expected.json").read_bytes())
        arithmetic = compare_native(files / "owner_native.csv", expected)
        recovery = compare_recovery(files / "owner_recovery.csv")
    except (ValueError, FileNotFoundError) as exc:
        arithmetic, recovery = {"passed": False}, {"passed": False}
        failure = str(exc)
    receipt = {
        "compiled": True,
        "compile_return_code": rc,
        "terminal_return_code": terminal_rc,
        "arithmetic": arithmetic,
        "recovery": recovery,
        "failure": failure,
        "elapsed_seconds": time.monotonic() - started,
        "probe_sha256": sha256_file(mq5),
        "compiled_sha256": sha256_file(mq5.with_suffix(".ex5")),
        "terminal_sha256": sha256_file(portable / "terminal64.exe"),
        "history_calls": 0,
        "broker_order_calls": 0,
        "holdout_rows_analysed": 0,
        "whole_ea_runtime_certified": False,
    }
    atomic_write_json(folder / "native-receipt.json", receipt)
    print(json.dumps(receipt), flush=True)
    return receipt


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("register", "native"))
    args = parser.parse_args()
    if args.action == "register":
        print(json.dumps(register(), indent=2))
    else:
        run_native_probe()
