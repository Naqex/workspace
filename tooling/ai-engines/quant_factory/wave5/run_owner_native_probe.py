"""Run a zero-order, zero-history-function native probe inside bounded MT5 Tester.

Uses pre-existing owned terminal cache on 2024-01-02..03 only. It does not launch
the strategy, certify lifecycle execution, or regenerate historical signals.
"""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

from quant_core.io_utils import atomic_write_json, sha256_file

from quant_factory.wave4.ftmo_m1_exporter import DEFAULT_PORTABLE_ROOT
from quant_factory.wave5.owner_execution_qualification import (
    QUAL,
    _process_run,
    compare_native,
    compare_recovery,
    require,
)


def run():
    folder = QUAL / "native-tester-02"
    folder.mkdir(exist_ok=True)
    require(not (folder / "receipt.json").exists(), "native tester attempt already exists")
    portable = DEFAULT_PORTABLE_ROOT
    source = QUAL / "native"
    common_tag = "OwnerQualification20261202Attempt02"
    common = Path(os.environ["APPDATA"]) / "MetaQuotes/Terminal/Common/Files" / common_tag
    require(not common.exists(), "native tester common path already exists")
    common.mkdir(parents=True)
    shutil.copy2(source / "owner_vectors.csv", common / "owner_vectors.csv")
    text = (source / "OwnerFormulaProbe.mq5").read_text(encoding="utf-8")
    text = text.replace("void OnStart()", "void RunFormulaProbe()")
    # Tester has its own simulated trade permission. This probe has no order
    # function at all; require the Tester sandbox instead of a live-terminal bit.
    text = text.replace("TerminalInfoInteger(TERMINAL_TRADE_ALLOWED)", "!MQLInfoInteger(MQL_TESTER)")
    for name in ("owner_vectors.csv", "owner_native.csv", "owner_recovery.csv"):
        text = text.replace('"' + name + '"', '"' + common_tag + "\\\\" + name + '"')
    text = text.replace("FILE_READ|FILE_CSV|FILE_ANSI", "FILE_READ|FILE_CSV|FILE_ANSI|FILE_COMMON")
    text = text.replace("FILE_WRITE|FILE_CSV|FILE_ANSI", "FILE_WRITE|FILE_CSV|FILE_ANSI|FILE_COMMON")
    text += "\nint OnInit(){ RunFormulaProbe(); return INIT_SUCCEEDED; }\nvoid OnTick(){TesterStop();}\n"
    require(
        not any(t in text for t in ("OrderSend", "CopyRates", "CopyTicks", "HistorySelect")),
        "unsafe native tester probe",
    )
    mq5 = folder / "OwnerFormulaTester.mq5"
    mq5.write_text(text, encoding="utf-8")
    compile_log = folder / "compile.log"
    _process_run(
        [str(portable / "MetaEditor64.exe"), "/portable", f"/compile:{mq5}", f"/log:{compile_log}"], portable, 60
    )
    log = compile_log.read_text(encoding="utf-16")
    require("0 errors, 0 warnings" in log and mq5.with_suffix(".ex5").is_file(), "native tester compile failed")
    experts = portable / "MQL5/Experts/OwnerQualification"
    experts.mkdir(parents=True, exist_ok=True)
    shutil.copy2(mq5.with_suffix(".ex5"), experts / "OwnerFormulaTester.ex5")
    ini = folder / "tester.ini"
    ini.write_text(
        "[Charts]\nProfileLast=OwnerQualification_NoCharts\nMaxBars=1\n"
        "[Experts]\nAllowLiveTrading=0\nAllowDllImport=0\nEnabled=0\n"
        "[Tester]\nExpert=OwnerQualification\\OwnerFormulaTester.ex5\nSymbol=USDJPY\n"
        "Period=M1\nModel=1\nOptimization=0\nFromDate=2024.01.02\nToDate=2024.01.03\n"
        "ForwardMode=0\nDeposit=10000\nCurrency=USD\nLeverage=100\n"
        "Visual=0\nUseLocal=1\nUseRemote=0\nUseCloud=0\nShutdownTerminal=1\n",
        encoding="ascii",
    )
    atomic_write_json(
        folder / "registration.json",
        {
            "source_sha256": sha256_file(Path(__file__)),
            "probe_sha256": sha256_file(mq5),
            "ini_sha256": sha256_file(ini),
            "from_date": "2024-01-02",
            "to_date": "2024-01-03",
            "broker_order_calls": 0,
            "previous_accountless_script_attempt": "../native/native-receipt.json",
        },
    )
    rc, failure = None, None
    try:
        rc = _process_run([str(portable / "terminal64.exe"), "/portable", f"/config:{ini}"], portable, 90)
        for name in ("owner_native.csv", "owner_recovery.csv"):
            shutil.copy2(common / name, folder / name)
        arithmetic = compare_native(folder / "owner_native.csv", json.loads((source / "expected.json").read_bytes()))
        recovery = compare_recovery(folder / "owner_recovery.csv")
    except (ValueError, FileNotFoundError) as exc:
        arithmetic, recovery = {"passed": False}, {"passed": False}
        failure = str(exc)
    receipt = {
        "compiled": True,
        "arithmetic": arithmetic,
        "recovery": recovery,
        "terminal_return_code": rc,
        "failure": failure,
        "broker_order_calls": 0,
        "holdout_rows_analysed": 0,
        "whole_ea_runtime_certified": False,
        "scope": (
            "Extracted pure native functions inside MT5 Strategy Tester; "
            "not strategy execution or native lifecycle"
        ),
    }
    atomic_write_json(folder / "receipt.json", receipt)
    print(json.dumps(receipt), flush=True)


if __name__ == "__main__":
    run()
