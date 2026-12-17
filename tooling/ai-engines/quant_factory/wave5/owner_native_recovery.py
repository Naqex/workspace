"""Native file-journal restart and weekly session/spec probe; no order functions.

Only extracted journal functions run on the explicitly bound Demo account. Test
files use a unique prefix; the real EA journal and all trading state are untouched.
"""

from __future__ import annotations

import json
import math
import shutil
import time
from pathlib import Path

from quant_core.io_utils import atomic_write_json, sha256_file

from quant_factory.wave4.ftmo_m1_exporter import DEFAULT_PORTABLE_ROOT
from quant_factory.wave5.owner_execution_qualification import (
    EA,
    GUARD,
    QUAL,
    ROOT,
    _process_run,
    extract_function,
    require,
)


def validate_sessions(value):
    require(
        set(value.get("symbols", {})) == {"USDJPY", "GBPUSD", "EURJPY", "US100.cash"},
        "native session symbol coverage incomplete",
    )
    for row in value["symbols"].values():
        for side in ("buy", "sell"):
            require(row.get("margin_" + side + "_ok") is True, "native margin calculation failed")
            margin = row.get("margin_" + side + "_1lot_usd")
            require(
                type(margin) in (int, float) and math.isfinite(margin) and margin > 0,
                "native margin must be positive finite",
            )
        for name in ("sessions_quote", "sessions_trade"):
            sessions = row.get(name)
            require(isinstance(sessions, list) and bool(sessions), "native sessions missing")
            require({s.get("weekday") for s in sessions} >= {1, 2, 3, 4, 5}, "weekday session coverage missing")
            for s in sessions:
                require(type(s.get("weekday")) is int and 0 <= s["weekday"] <= 6, "invalid native session weekday")
                require(
                    all(
                        type(s.get(k)) is int and 0 <= s[k] <= 86400
                        for k in ("from_server_seconds", "to_server_seconds")
                    ),
                    "invalid native session seconds",
                )
    return {"weekly_sessions_and_current_margin_observed": True, "historical_holidays_certified": False}


def build():
    folder = QUAL / "native-restart-05"
    folder.mkdir(exist_ok=True)
    source, guard = EA.read_text(encoding="utf-8"), GUARD.read_text(encoding="utf-8")
    structure = extract_function(source, "struct NaqexV103InFlightOrder") + ";"
    helpers = "\n".join(
        extract_function(guard, name)
        for name in ("static long CurrentAccountLogin()", "static uint CurrentAccountServerHash()")
    )
    names = (
        "int CountActiveInFlightV103()",
        "bool InFlightBindingMatchesV103(",
        "bool InFlightSafeTextV103(",
        "bool InFlightRowValidV103(",
        "int InFlightResolutionV103(",
        "uint InFlightChecksumV103(",
        "string InFlightHeaderV103()",
        "string InFlightRowV103(",
        "bool SaveInFlightJournalV103()",
        "bool LoadInFlightJournalV103()",
    )
    functions = "\n".join(extract_function(source, name) for name in names)
    preamble = r"""
#property strict
#property script_show_inputs
input long ExpectedLogin=0;
input string ExpectedServer="";
input int Phase=1;
const long InpMagicRangeMin=20261122,InpMagicRangeMax=20261129;
const bool InpResearchInitializeEmptyJournal=true;
#define NAQEX_V103_MAX_INFLIGHT 32
"""
    globals_ = r"""
NaqexV103InFlightOrder g_inFlight[NAQEX_V103_MAX_INFLIGHT];
bool g_inFlightJournalReady=false;
long g_inFlightBoundLogin=0;
string g_inFlightBoundServer="";
int g_inFlightWriterLock=INVALID_HANDLE;
string InFlightJournalFileV103(){ return "OwnerQualificationRestart20261202Attempt05.txt"; }
"""
    session_source = ROOT / "tooling/ai-engines/mt5_readonly_sessions.mq5"
    sessions = extract_function(session_source.read_text(encoding="utf-8"), "string Sessions(")
    body = r"""
void OnStart()
{
 ulong readyDeadline=GetTickCount64()+20000;
 while(TerminalInfoInteger(TERMINAL_CONNECTED)==0 && GetTickCount64()<readyDeadline) Sleep(100);
 if(TerminalInfoInteger(TERMINAL_CONNECTED)==0 || TerminalInfoInteger(TERMINAL_TRADE_ALLOWED)!=0 ||
    AccountInfoInteger(ACCOUNT_TRADE_MODE)!=ACCOUNT_TRADE_MODE_DEMO ||
    AccountInfoInteger(ACCOUNT_LOGIN)!=ExpectedLogin || AccountInfoString(ACCOUNT_SERVER)!=ExpectedServer ||
    PositionsTotal()!=0 || OrdersTotal()!=0) {
      int bad=FileOpen("OwnerQualificationRestartAbort.json",FILE_WRITE|FILE_TXT|FILE_ANSI,0,CP_UTF8);
      if(bad!=INVALID_HANDLE){FileWriteString(bad,StringFormat(
        "{\"connected\":%d,\"autotrading\":%d,\"expected_identity_configured\":%d,\"login_match\":%d,\"server_match\":%d}",
        (int)TerminalInfoInteger(TERMINAL_CONNECTED),(int)TerminalInfoInteger(TERMINAL_TRADE_ALLOWED),
        (int)(ExpectedLogin>0),(int)(AccountInfoInteger(ACCOUNT_LOGIN)==ExpectedLogin),
        (int)(AccountInfoString(ACCOUNT_SERVER)==ExpectedServer)));FileClose(bad);}
      Print("OWNER_RESTART_IDENTITY_OR_READONLY_ABORT"); return;
 }
 if(Phase==3) {
   string names[4]={"USDJPY","GBPUSD","EURJPY","US100.cash"};
   string out=StringFormat("{\"observed_server_time\":%I64d,\"observed_gmt_time\":%I64d,\"symbols\":{",
                           (long)TimeTradeServer(),(long)TimeGMT());
   for(int i=0;i<4;i++) {
     if(i>0) out+=",";
     double buy=0,sell=0;
     bool bok=OrderCalcMargin(ORDER_TYPE_BUY,names[i],1.,SymbolInfoDouble(names[i],SYMBOL_ASK),buy);
     bool sok=OrderCalcMargin(ORDER_TYPE_SELL,names[i],1.,SymbolInfoDouble(names[i],SYMBOL_BID),sell);
     out+="\""+names[i]+"\":{\"sessions_quote\":"+Sessions(names[i],false)+",\"sessions_trade\":"+Sessions(names[i],true);
     out+=StringFormat(",\"margin_buy_1lot_usd\":%.8f,\"margin_sell_1lot_usd\":%.8f,\"margin_buy_ok\":%s,\"margin_sell_ok\":%s}",buy,sell,bok?"true":"false",sok?"true":"false");
   }
   out+="}}";
   int f=FileOpen("OwnerQualificationSessions.json",FILE_WRITE|FILE_TXT|FILE_ANSI,0,CP_UTF8);
   if(f!=INVALID_HANDLE){FileWriteString(f,out);FileClose(f);} return;
 }
 ResetLastError(); bool preexists=FileIsExist(InFlightJournalFileV103(),FILE_COMMON);
 int preerror=GetLastError();
 bool loaded=LoadInFlightJournalV103();
 int loaderror=GetLastError();
 bool saved=false,restored=false,corruptionRejected=false;
 if(Phase==1 && loaded && CountActiveInFlightV103()==0) {
   g_inFlight[0].active=true; g_inFlight[0].intent_id="owner-native-restart-unknown";
   g_inFlight[0].magic=InpMagicRangeMin;g_inFlight[0].symbol="USDJPY";g_inFlight[0].is_buy=true;
   g_inFlight[0].est_risk_pct=.16;g_inFlight[0].order_ticket=0;
   g_inFlight[0].sent_utc=TimeGMT()-3600;g_inFlight[0].session_day_key=TimeGMT();
   g_inFlight[0].unknown_state=true;saved=SaveInFlightJournalV103();
 }
 if(Phase==2 && loaded && CountActiveInFlightV103()==1) {
   restored=(g_inFlight[0].unknown_state && g_inFlight[0].order_ticket==0 &&
       (TimeGMT()-g_inFlight[0].sent_utc)>=3600 &&
       InFlightResolutionV103(true,true,true,false,0,false,ORDER_STATE_STARTED,false)==0);
   saved=SaveInFlightJournalV103();
   if(g_inFlightWriterLock!=INVALID_HANDLE){FileClose(g_inFlightWriterLock);g_inFlightWriterLock=INVALID_HANDLE;}
   string name=InFlightJournalFileV103();
   FileCopy(name,FILE_COMMON,name+".verified-copy",FILE_COMMON);
   int bad=FileOpen(name,FILE_WRITE|FILE_TXT|FILE_ANSI|FILE_COMMON,0,CP_UTF8);
   if(bad!=INVALID_HANDLE){FileWriteString(bad,"CORRUPT_TEST_ONLY\n");FileClose(bad);}
   corruptionRejected=!LoadInFlightJournalV103();
   if(g_inFlightWriterLock!=INVALID_HANDLE){FileClose(g_inFlightWriterLock);g_inFlightWriterLock=INVALID_HANDLE;}
   FileCopy(name+".verified-copy",FILE_COMMON,name,FILE_COMMON|FILE_REWRITE);
 }
 int f=FileOpen(StringFormat("OwnerQualificationRestart%d.json",Phase),FILE_WRITE|FILE_TXT|FILE_ANSI,0,CP_UTF8);
 if(f!=INVALID_HANDLE){
   FileWriteString(f,StringFormat("{\"phase\":%d,\"loaded\":%s,\"saved\":%s,\"unknown_restored\":%s,\"corruption_rejected\":%s,\"pre_file_error\":%d,\"load_error\":%d}",Phase,loaded?"true":"false",saved?"true":"false",restored?"true":"false",corruptionRejected?"true":"false",preerror,loaderror));
   FileClose(f);
 }
 if(g_inFlightWriterLock!=INVALID_HANDLE)FileClose(g_inFlightWriterLock);
}
"""
    text = (
        preamble
        + structure
        + "\nclass CNaqexPropGuard { public:\n"
        + helpers
        + "\n};\n"
        + globals_
        + functions
        + sessions
        + body
    )
    require(
        not any(x in text for x in ("OrderSend", "HistorySelect", "CopyRates", "CopyTicks", "CTrade", "WebRequest")),
        "unsafe native restart probe",
    )
    text = text.replace("OwnerQualificationRestart%d.json", "OwnerQualificationR5Restart%d.json")
    text = text.replace("OwnerQualificationSessions.json", "OwnerQualificationR5Sessions.json")
    mq5 = folder / "OwnerReadOnlyRestart5.mq5"
    mq5.write_text(text, encoding="utf-8")
    return folder, mq5


def run():
    import ftmo_connection

    require(not (QUAL / "native-restart-05/receipt.json").exists(),
            "restart attempt already complete; do not rewrite its probe")
    folder, mq5 = build()
    require(not (folder / "receipt.json").exists(), "restart attempt already complete")
    portable = DEFAULT_PORTABLE_ROOT
    compile_log = folder / "compile.log"
    _process_run(
        [str(portable / "MetaEditor64.exe"), "/portable", f"/compile:{mq5}", f"/log:{compile_log}"], portable, 60
    )
    require("0 errors, 0 warnings" in compile_log.read_text(encoding="utf-16"), "restart probe compilation failed")
    scripts = portable / "MQL5/Scripts"
    scripts.mkdir(parents=True, exist_ok=True)
    shutil.copy2(mq5.with_suffix(".ex5"), scripts / mq5.with_suffix(".ex5").name)
    values = ftmo_connection.credentials(ROOT / "config/ftmo_free_trial.env")
    require(values is not None, "explicit expected account credentials required")
    atomic_write_json(
        folder / "registration.json",
        {
            "runner_sha256": sha256_file(Path(__file__)),
            "probe_sha256": sha256_file(mq5),
            "parent_ea_sha256": sha256_file(EA),
            "journal_prefix": "OwnerQualificationRestart20261202Attempt05",
            "order_calls": 0,
            "history_calls": 0,
            "phases": ["persist_unknown", "restart_restore_and_corruption", "weekly_sessions_and_margin"],
        },
    )
    results = []
    for phase in (1, 2, 3):
        name = "OwnerQualificationR5Sessions.json" if phase == 3 else f"OwnerQualificationR5Restart{phase}.json"
        source = portable / "MQL5/Files" / name
        require(not source.exists(), "native probe output already exists; stale reuse forbidden")
        setname = f"OwnerQualificationRestart{phase}.set"
        presets = portable / "MQL5/Presets"
        presets.mkdir(parents=True, exist_ok=True)
        preset = presets / setname
        preset.write_text(
            f"ExpectedLogin={values['FTMO_MT5_LOGIN']}\nExpectedServer={values['FTMO_MT5_SERVER']}\nPhase={phase}\n",
            encoding="utf-8",
        )
        ini = folder / f"phase{phase}.ini"
        ini.write_text(
            "[Common]\nKeepPrivate=0\nNewsEnable=0\n[Charts]\nMaxBars=1\nProfileLast=OwnerQualification_NoCharts\n"
            "[Experts]\nEnabled=0\nAllowLiveTrading=0\nAllowDllImport=0\n"
            "[StartUp]\nScript=OwnerReadOnlyRestart5\n"
            f"ScriptParameters={setname}\nSymbol=USDJPY\nPeriod=M1\nShutdownTerminal=1\n",
            encoding="ascii",
        )
        try:
            began = time.time()
            rc = _process_run([str(portable / "terminal64.exe"), "/portable", f"/config:{ini}"], portable, 60)
            require(
                source.is_file() and source.stat().st_mtime >= began - 1,
                "native output missing/stale after startup guard",
            )
            shutil.copy2(source, folder / name)
            value = json.loads(source.read_bytes())
            if phase == 3:
                validation = validate_sessions(value)
            else:
                require(type(value.get("phase")) is int and value["phase"] == phase, "native phase identity mismatch")
                validation = {}
            results.append({"phase": phase, "return_code": rc, "result": value, "validation": validation})
        except (ValueError, FileNotFoundError) as exc:
            results.append({"phase": phase, "passed": False, "failure": str(exc)})
            break
        finally:
            preset.unlink(missing_ok=True)
    passed = (
        len(results) == 3
        and all("result" in r for r in results)
        and results[0]["result"].get("saved") is True
        and results[1]["result"].get("unknown_restored") is True
        and results[1]["result"].get("corruption_rejected") is True
    )
    receipt = {
        "passed": passed,
        "rows": results,
        "broker_order_calls": 0,
        "holdout_rows_analysed": 0,
        "spend_vnd": 0,
        "scope": "Native save/load across terminal restart, aged unknown reservation, corruption and weekly sessions",
        "crash_mid_atomic_rename_tested": False,
        "full_ea_phase_or_broker_recovery_certified": False,
    }
    atomic_write_json(folder / "receipt.json", receipt)
    print(json.dumps({"native_restart_passed": passed, "phases": len(results)}), flush=True)
    return receipt


if __name__ == "__main__":
    run()
