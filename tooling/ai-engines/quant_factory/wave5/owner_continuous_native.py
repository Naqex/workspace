"""One-ticket native MT5 lifecycle on the unchanged historical signal/risk functions.

The generated derivative can initialize only in Strategy Tester. Phase changes,
balance resets and cash rewards are explicitly simulated external lifecycle
rules, not automatic native FTMO account provisioning or a real withdrawal.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import shutil
import time
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
from quant_core.io_utils import atomic_write_json, sha256_file

from quant_factory.wave4.same_feed_mt5_parity import (
    DEFAULT_FTMO_M1_DIR,
    DEFAULT_PORTABLE_ROOT,
    parse_v103_mt5_html_positions,
)
from quant_factory.wave4.ftmo_m1_exporter import EXPECTED_SERVER, PRIMARY_DEMO_LOGIN
from quant_factory.wave5.owner_event_inputs import OUT, load
from quant_factory.wave5.owner_execution_qualification import (
    EA,
    GUARD,
    PROFILES,
    QUAL,
    RISK_NAMES,
    _process_run,
    extract_function,
    require,
)
from quant_factory.wave5.owner_tester_integration import audit_entries, tester_only_source

LIFE = QUAL / "lifecycle-03"
DEFAULT_TESTER_TIMEOUT_SECONDS = 900
HISTORY_SYNC_SYMBOLS = (
    "USDJPY",
    "GBPUSD",
    "EURJPY",
    "US100.cash",
    "US500.cash",
    "EURUSD",
    "AUDUSD",
    "USDCAD",
)


def registered(tester_timeout_seconds=DEFAULT_TESTER_TIMEOUT_SECONDS):
    meta, arrays = load()
    policies = {}
    for name in PROFILES:
        i = meta["variants"].index({"profile": name, "capital_usd": 10000})
        policies[name] = {"phases": arrays["profiles"][i].tolist(), "contract": arrays["contracts"][i].tolist()}
    protocol = {
        "schema": "owner-one-ticket-native-lifecycle-v1",
        "profiles": policies,
        "window": ["2024-01-02", "2024-12-31"],
        "model": 1,
        "execution_mode_ms": 0,
        "capital_usd": 10000,
        "entry_fee_usd": 68.7 * 1.025,
        "minimum_phase_trading_days": 4,
        "phase_handoff": (
            "Target reached with zero positions, orders, unresolved intents; "
            "next reset day; TesterWithdrawal resets 10K"
        ),
        "payout": (
            "Every10weekdayfundedcycle, flat only, profit*80%>=50USD; "
            "withdraw gross, cash80% minus1.5%; one refund paid fee"
        ),
        "retirement": "Firm daily5%, static10%, or profile internal static threshold; no retry/topup",
        "scope": "One native account per profile; no portfolio/wallet reinvest, scaling or actual payout",
        "historical_feed": "Existing native FTMO terminal M1 OHLC; all decisions from same native EA run",
        "source_sha256": sha256_file(Path(__file__)),
        "parent_ea_sha256": sha256_file(EA),
        "guard_sha256": sha256_file(GUARD),
        "input_sha256": meta["arrays_sha256"],
        "broker_order_calls": 0,
        "holdout_rows_analysed": 0,
        "spend_vnd": 0,
        "tester_timeout_seconds": tester_timeout_seconds,
    }
    LIFE.mkdir(exist_ok=True)
    path = LIFE / "protocol.json"
    if path.exists():
        require(json.loads(path.read_bytes()) == protocol, "lifecycle protocol changed; use a new registered attempt")
    else:
        atomic_write_json(path, protocol)
    return protocol


def source_for(
    policy,
    *,
    allowed_magics: set[int] | None = None,
    narrow_symbols: bool | str = False,
):
    text, guard = tester_only_source()
    # Mutable only in the Tester derivative, assigned from the frozen matrix.
    for name in (*RISK_NAMES, "InpGuardMaxDailyLossPct", "InpGuardMaxSymbolRiskPct"):
        pattern = r"^input\s+(\w+)\s+(" + name + r")\s*="
        text, count = re.subn(pattern, r"\1 \2 =", text, flags=re.M)
        require(count == 1, "missing phase input: " + name)
    assignments = "\n".join(f"{name}=g_ownerProfile[phase][{i}];" for i, name in enumerate(RISK_NAMES))
    assignments = assignments.replace(
        "InpSizingMode=g_ownerProfile[phase][10];", "InpSizingMode=(int)g_ownerProfile[phase][10];"
    )
    assignments += (
        "\nInpTargetProfitPct*=100.; InpGuardMaxDailyLossPct=InpKillDailyDdPct; "
        "InpGuardMaxSymbolRiskPct=InpMaxSymbolRiskPct;"
    )
    matrix = "{" + ",".join("{" + ",".join(format(v, ".17g") for v in row) + "}" for row in policy["phases"]) + "}"
    helper = (
        r"""
double g_ownerProfile[3][16]=__MATRIX__;
int g_ownerPhase=0,g_ownerPhaseTraded=0,g_ownerLastTradeDay=-1,g_ownerPhasePassDay=-1;
int g_ownerPendingPhase=-1,g_ownerFundedDays=0,g_ownerLastCycleDay=-1;
long g_ownerEntryDeals=0;
long g_ownerTracePositionIds[];
long g_ownerTraceEntryTypes[];
ulong g_ownerTraceEntryDeals[];
double g_ownerTraceEntryPrices[];
double g_ownerRewards=0.,g_ownerRefund=0.;
bool g_ownerRetired=false;
double g_ownerMinEq=10000.,g_ownerMaxDailyLoss=0.;
int g_ownerLastMarkMinute=-1;
int g_ownerEventFile=INVALID_HANDLE;

void OwnerDealTrace(const MqlTradeTransaction &trans)
{
 if(trans.type!=TRADE_TRANSACTION_DEAL_ADD || trans.deal==0 || !HistoryDealSelect(trans.deal)) return;
 long typ=HistoryDealGetInteger(trans.deal,DEAL_TYPE);
 long entry=HistoryDealGetInteger(trans.deal,DEAL_ENTRY);
 long magic=HistoryDealGetInteger(trans.deal,DEAL_MAGIC);
 if((typ!=DEAL_TYPE_BUY && typ!=DEAL_TYPE_SELL) ||
    magic<InpMagicRangeMin || magic>InpMagicRangeMax) return;
 long positionId=HistoryDealGetInteger(trans.deal,DEAL_POSITION_ID);
 if(entry==DEAL_ENTRY_IN){
   int n=ArraySize(g_ownerTracePositionIds);
   ArrayResize(g_ownerTracePositionIds,n+1);ArrayResize(g_ownerTraceEntryTypes,n+1);
   ArrayResize(g_ownerTraceEntryDeals,n+1);ArrayResize(g_ownerTraceEntryPrices,n+1);
   g_ownerTracePositionIds[n]=positionId;g_ownerTraceEntryTypes[n]=typ;
   g_ownerTraceEntryDeals[n]=trans.deal;
   g_ownerTraceEntryPrices[n]=HistoryDealGetDouble(trans.deal,DEAL_PRICE);
   return;
 }
 if(entry!=DEAL_ENTRY_OUT && entry!=DEAL_ENTRY_OUT_BY) return;
 string symbol=HistoryDealGetString(trans.deal,DEAL_SYMBOL);
 double exitPrice=HistoryDealGetDouble(trans.deal,DEAL_PRICE);
 double volume=HistoryDealGetDouble(trans.deal,DEAL_VOLUME);
 double profit=HistoryDealGetDouble(trans.deal,DEAL_PROFIT);
 double commission=HistoryDealGetDouble(trans.deal,DEAL_COMMISSION);
 ulong entryDeal=0;
 double entryPrice=0.;
 long entryType=-1;
 for(int i=ArraySize(g_ownerTracePositionIds)-1;i>=0;i--){
   if(g_ownerTracePositionIds[i]!=positionId) continue;
   entryDeal=g_ownerTraceEntryDeals[i];entryPrice=g_ownerTraceEntryPrices[i];
   entryType=g_ownerTraceEntryTypes[i];break;
 }
 if(entryDeal==0){Print("OWNER_DEAL_TRACE_MISSING_ENTRY");TesterStop();return;}
 double contract=SymbolInfoDouble(symbol,SYMBOL_TRADE_CONTRACT_SIZE);
 double quotePnl=(entryType==DEAL_TYPE_BUY)
   ? (exitPrice-entryPrice)*contract*volume
   : (entryPrice-exitPrice)*contract*volume;
 double impliedRate=(profit!=0.)?quotePnl/profit:0.;
 double ujBid=SymbolInfoDouble("USDJPY",SYMBOL_BID);
 double ujAsk=SymbolInfoDouble("USDJPY",SYMBOL_ASK);
 double ujTickLoss=SymbolInfoDouble("USDJPY",SYMBOL_TRADE_TICK_VALUE_LOSS);
 int f=FileOpen("OwnerDealTrace.csv",FILE_READ|FILE_WRITE|FILE_CSV|FILE_ANSI,',');
 if(f==INVALID_HANDLE){PrintFormat("OWNER_DEAL_TRACE_OPEN_FAILED error=%d",GetLastError());TesterStop();return;}
 bool header=(FileSize(f)==0);FileSeek(f,0,SEEK_END);
 if(header)FileWrite(f,"deal_server_time","deal_server_msc","phase","position_id","entry_deal","deal","magic","symbol",
   "entry_type","entry_price","exit_price","volume","quote_pnl","profit","commission","implied_rate",
   "symbol_bid","symbol_ask","symbol_tick_loss","usdjpy_bid","usdjpy_ask","usdjpy_tick_loss",
   "server_now","timer_utc");
 FileWrite(f,(long)HistoryDealGetInteger(trans.deal,DEAL_TIME),
   HistoryDealGetInteger(trans.deal,DEAL_TIME_MSC),g_ownerPhase,positionId,entryDeal,trans.deal,magic,symbol,
   entryType,DoubleToString(entryPrice,12),DoubleToString(exitPrice,12),DoubleToString(volume,8),
   DoubleToString(quotePnl,12),DoubleToString(profit,12),DoubleToString(commission,12),
   DoubleToString(impliedRate,12),DoubleToString(SymbolInfoDouble(symbol,SYMBOL_BID),12),
   DoubleToString(SymbolInfoDouble(symbol,SYMBOL_ASK),12),
   DoubleToString(SymbolInfoDouble(symbol,SYMBOL_TRADE_TICK_VALUE_LOSS),14),
   DoubleToString(ujBid,12),DoubleToString(ujAsk,12),DoubleToString(ujTickLoss,14),
   (long)TimeCurrent(),(long)g_guard.NowUTC());
 FileClose(f);
}

void OwnerSetPhase(const int phase)
{
 __ASSIGN__
 g_ownerPhase=phase; g_ownerPhaseTraded=0;g_ownerLastTradeDay=-1;
 g_ownerMinEq=10000.;g_ownerMaxDailyLoss=0.;g_ownerFundedDays=0;
 g_ownerLastCycleDay=CurrentResetDayKeyV103();
}

void OwnerEvent(const string event,const double amount=0.,const double cash=0.,const double refund=0.)
{
 bool header=false;
 if(g_ownerEventFile==INVALID_HANDLE){
   g_ownerEventFile=FileOpen("OwnerLifecycle.csv",FILE_WRITE|FILE_CSV|FILE_ANSI|FILE_SHARE_READ,',');
   header=true;
 }
 int f=g_ownerEventFile;
 if(f==INVALID_HANDLE){PrintFormat("OWNER_LIFECYCLE_TRACE_OPEN_FAILED error=%d",GetLastError());TesterStop();return;}
 if(header)FileWrite(f,"utc","event","phase","balance","equity","anchor","positions","orders","inflight",
   "traded_days","cycle_days","amount","cash","refund","rewards_total","refund_total","minimum_equity","max_daily_loss_pct");
 FileWrite(f,(long)g_guard.NowUTC(),event,g_ownerPhase,DoubleToString(AccountInfoDouble(ACCOUNT_BALANCE),12),
   DoubleToString(AccountInfoDouble(ACCOUNT_EQUITY),12),DoubleToString(g_dayAnchorBal,12),
   PositionsTotal(),OrdersTotal(),CountActiveInFlightV103(),g_ownerPhaseTraded,g_ownerFundedDays,
   DoubleToString(amount,12),DoubleToString(cash,12),DoubleToString(refund,12),
   DoubleToString(g_ownerRewards,12),DoubleToString(g_ownerRefund,12),
   DoubleToString(g_ownerMinEq,12),DoubleToString(g_ownerMaxDailyLoss,12));
 if(event!="MARK")FileFlush(f);
}

bool OwnerFlat()
{return PositionsTotal()==0 && OrdersTotal()==0 && CountActiveInFlightV103()==0;}

void OwnerOnEntryDeal(const MqlTradeTransaction &trans)
{
 if(trans.type!=TRADE_TRANSACTION_DEAL_ADD || trans.deal==0 || !HistoryDealSelect(trans.deal)) return;
 long typ=HistoryDealGetInteger(trans.deal,DEAL_TYPE);
 long magic=HistoryDealGetInteger(trans.deal,DEAL_MAGIC);
 if((typ!=DEAL_TYPE_BUY && typ!=DEAL_TYPE_SELL) || magic<InpMagicRangeMin || magic>InpMagicRangeMax ||
    HistoryDealGetInteger(trans.deal,DEAL_ENTRY)!=DEAL_ENTRY_IN)return;
 int day=CurrentResetDayKeyV103();g_ownerEntryDeals++;
 if(day!=g_ownerLastTradeDay){g_ownerPhaseTraded++;g_ownerLastTradeDay=day;}
 OwnerEvent("ENTRY_DEAL");
}

void OwnerCycle()
{
 if(g_ownerRetired)return;
 int day=CurrentResetDayKeyV103();
 // Day-reset reconstruction must precede every owner breach precheck.
 RestoreOrInitDayAnchorV103();
 if(g_ownerPendingPhase>=0){
   if(day==g_ownerPhasePassDay)return;
   if(!OwnerFlat()){OwnerEvent("HANDOFF_NOT_FLAT");g_ownerRetired=true;TesterStop();return;}
   int next=g_ownerPendingPhase;g_ownerPendingPhase=-1;OwnerSetPhase(next);
   g_dayKey=-1;g_dayAnchorBal=10000.;g_dayAnchorEq=10000.;g_autoKillActive=false;g_anchorUnrecovered=false;
   g_guard.Init(g_trade,g_signals.SymbolAt(SYM_USDJPY),InpMagicRangeMin,InpKillDailyDdPct);
   OwnerEvent("PHASE_STARTED");
 }
 double beforeEq=AccountInfoDouble(ACCOUNT_EQUITY);
 g_ownerMinEq=MathMin(g_ownerMinEq,beforeEq);
 if(g_dayAnchorBal>0.)g_ownerMaxDailyLoss=MathMax(g_ownerMaxDailyLoss,MathMax(0.,(g_dayAnchorBal-beforeEq)/100.));
 if(beforeEq<=10000.*(1.-InpKillStaticDdPct/100.)+1e-8 ||
    beforeEq<=9000.+1e-8 || (g_dayAnchorBal>0. && beforeEq<=g_dayAnchorBal-500.+1e-8)){
   string why=(beforeEq<=9000.+1e-8 || (g_dayAnchorBal>0. && beforeEq<=g_dayAnchorBal-500.+1e-8))
      ?"FIRM_BREACH":"INTERNAL_STATIC_RETIRE";
   OwnerEvent(why);ClosePositionsByReasonV103(g_guard.NowUTC(),true,"OWNER_LIFECYCLE_RETIRE");
   CancelPendingOrdersByReasonV103(g_guard.NowUTC(),true,"OWNER_LIFECYCLE_RETIRE");
   g_ownerRetired=true;OwnerEvent("RETIRED");TesterStop();return;
 }
 RunMasterCycleV103();
 double bal=AccountInfoDouble(ACCOUNT_BALANCE),eq=AccountInfoDouble(ACCOUNT_EQUITY);
 g_ownerMinEq=MathMin(g_ownerMinEq,eq);
 g_ownerMaxDailyLoss=MathMax(g_ownerMaxDailyLoss,MathMax(0.,(g_dayAnchorBal-eq)/100.));
 int minute=(int)(g_guard.NowUTC()/60);
 if(minute!=g_ownerLastMarkMinute){g_ownerLastMarkMinute=minute;OwnerEvent("MARK");}
 // A profile internal static stop retires the ticket even if native closing
 // realized a slightly different balance than its sampled trigger equity.
 if(eq<=10000.*(1.-InpKillStaticDdPct/100.)+1e-8){
   OwnerEvent("INTERNAL_STATIC_RETIRE");g_ownerRetired=true;TesterStop();return;
 }
 if(g_ownerPhase<2 && bal>=10000.*(1.+InpTargetProfitPct/100.)-1e-8 &&
    g_ownerPhaseTraded>=4 && OwnerFlat()){
   double excess=bal-10000.;OwnerEvent("PHASE_PASS",excess);
   if(!TesterWithdrawal(excess)){OwnerEvent("RESET_WITHDRAWAL_FAILED");g_ownerRetired=true;TesterStop();return;}
   if(MathAbs(AccountInfoDouble(ACCOUNT_BALANCE)-10000.)>1e-6){OwnerEvent("RESET_BALANCE_FAILED");g_ownerRetired=true;TesterStop();return;}
   OwnerEvent("EVAL_PROFIT_DISCARDED",excess);
   g_ownerPendingPhase=g_ownerPhase+1;g_ownerPhasePassDay=day;return;
 }
 if(g_ownerPhase==2){
   if(day!=g_ownerLastCycleDay){
     // Count weekdays between reset dates, retaining zero-signal weekdays.
     datetime first=StringToTime(StringFormat("%04d.01.01",g_ownerLastCycleDay/1000))+(g_ownerLastCycleDay%1000)*86400;
     datetime last=StringToTime(StringFormat("%04d.01.01",day/1000))+(day%1000)*86400;
     for(datetime at=first+86400;at<=last;at+=86400){
       MqlDateTime dt;TimeToStruct(at,dt);
       if(dt.day_of_week>0&&dt.day_of_week<6)g_ownerFundedDays++;
     }
     g_ownerLastCycleDay=day;
   }
   if(g_ownerFundedDays>=10 && OwnerFlat()){
     double profit=bal-10000.;
     if(profit*.8>=50.-1e-8){
       double cash=profit*.8*(1.-.015),refund=(g_ownerRefund==0.)?__FEE__:0.;
       OwnerEvent("PAYOUT_ELIGIBLE",profit,cash,refund);
       if(!TesterWithdrawal(profit)){OwnerEvent("PAYOUT_WITHDRAWAL_FAILED");g_ownerRetired=true;TesterStop();return;}
       g_ownerRewards+=cash;g_ownerRefund+=refund;
       g_dayAnchorBal-=profit;g_dayAnchorEq-=profit;
       OwnerEvent("VIRTUAL_PAYOUT",profit,cash,refund);
     }
     g_ownerFundedDays=0;OwnerEvent("PAYOUT_CYCLE_RESET");
   }
 }
}
""".replace("__MATRIX__", matrix)
        .replace("__ASSIGN__", assignments)
        .replace("__FEE__", format(68.7 * 1.025, ".17g"))
    )
    # Lifecycle audit columns are attached to the existing successful-admission audit.
    text = text.replace('"utc","engine","balance"', '"utc","phase","engine","balance"')
    text = text.replace(
        "FileWrite(qh,(long)it.signal_utc,it.engine_id", "FileWrite(qh,(long)it.signal_utc,g_ownerPhase,it.engine_id"
    )
    admission_timing = r"""
   MqlTick ownerTick; bool ownerTickOk=SymbolInfoTick(it.symbol,ownerTick);
   int th=FileOpen("OwnerAdmissionTiming.csv",FILE_READ|FILE_WRITE|FILE_CSV|FILE_ANSI,',');
   if(th!=INVALID_HANDLE){
      bool timingHeader=(FileSize(th)==0);FileSeek(th,0,SEEK_END);
      if(timingHeader)FileWrite(th,"signal_utc","process_utc","server_time","tick_server_time","tick_server_msc","phase",
        "engine","symbol","bid","ask","usdjpy_bid","usdjpy_ask","usdjpy_tick_loss");
      FileWrite(th,(long)it.signal_utc,(long)g_guard.NowUTC(),(long)TimeCurrent(),
        ownerTickOk?(long)ownerTick.time:0,ownerTickOk?(long)ownerTick.time_msc:0,
        g_ownerPhase,it.engine_id,it.symbol,
        DoubleToString(ownerTickOk?ownerTick.bid:0.,12),DoubleToString(ownerTickOk?ownerTick.ask:0.,12),
        DoubleToString(SymbolInfoDouble("USDJPY",SYMBOL_BID),12),
        DoubleToString(SymbolInfoDouble("USDJPY",SYMBOL_ASK),12),
        DoubleToString(SymbolInfoDouble("USDJPY",SYMBOL_TRADE_TICK_VALUE_LOSS),14));
      FileClose(th);
   }
"""
    admission_anchor = "   RegisterInFlightV103(it, actualRiskPct, 0, true);"
    require(text.count(admission_anchor) == 1, "owner admission timing anchor drift")
    text = text.replace(admission_anchor, admission_timing + "\n" + admission_anchor, 1)
    # Add prototypes and helpers after all existing globals/functions, but before OnInit.
    init = "int OnInit()\n{"
    require(text.count(init) == 1, "native lifecycle OnInit anchor drift")
    text = text.replace(init, helper + "\n" + init + "\n   OwnerSetPhase(0);", 1)
    # The first original cycle is started only through the lifecycle controller.
    body = extract_function(text, "int OnInit()")
    text = text.replace(body, body.replace("RunMasterCycleV103();", 'OwnerEvent("PHASE_STARTED"); OwnerCycle();'), 1)
    for signature in ("void OnTick()", "void OnTimer()"):
        body = extract_function(text, signature)
        text = text.replace(body, body.replace("RunMasterCycleV103();", "OwnerCycle();"), 1)
    body = extract_function(text, "void OnTradeTransaction(")
    text = text.replace(
        body,
        body[:-1] + "\n   OwnerOnEntryDeal(trans); OwnerDealTrace(trans);\n}",
        1,
    )
    deinit = extract_function(text, "void OnDeinit(")
    text = text.replace(
        deinit,
        deinit.replace(
            "EventKillTimer();",
            'OwnerEvent("END"); if(g_ownerEventFile!=INVALID_HANDLE){'
            "FileFlush(g_ownerEventFile);FileClose(g_ownerEventFile);"
            "g_ownerEventFile=INVALID_HANDLE;} EventKillTimer();",
        ),
        1,
    )
    # The added phase variable is referenced by ProcessIntent, before helper definitions.
    text = text.replace("int g_ownerPhase=0,g_ownerPhaseTraded=0", "int g_ownerPhaseTraded=0")
    text = text.replace("//--- In-flight order ledger", "int g_ownerPhase=0;\n\n//--- In-flight order ledger", 1)
    for sig in ("double ComputePhaseRiskMultiplierV103(", "void ProcessIntentAtomicallyV103("):
        if sig.startswith("double"):
            require(
                extract_function(EA.read_text(encoding="utf-8"), sig) == extract_function(text, sig),
                "risk formula changed",
            )
    if narrow_symbols:
        old_init = (
            "g_signals.Init(InpSymUSDJPY, InpSymGBPUSD, InpSymEURJPY, InpSymUS100, InpSymUS500,\n"
            "                      InpSymEURUSD, InpSymAUDUSD, InpSymUSDCAD, InpMaxBreakoutTickLagMs, InpEnableS6Shadow,"
        )
        if narrow_symbols == "e3":
            new_init = (
                "g_signals.Init(InpSymGBPUSD, InpSymGBPUSD, InpSymGBPUSD, InpSymGBPUSD, InpSymGBPUSD,\n"
                "                      InpSymGBPUSD, InpSymGBPUSD, InpSymGBPUSD, InpMaxBreakoutTickLagMs, "
                "InpEnableS6Shadow,"
            )
        else:
            new_init = (
                "g_signals.Init(InpSymUSDJPY, InpSymEURJPY, InpSymEURJPY, InpSymUSDJPY, InpSymUSDJPY,\n"
                "                      InpSymUSDJPY, InpSymUSDJPY, InpSymUSDJPY, InpMaxBreakoutTickLagMs, "
                "InpEnableS6Shadow,"
            )
        require(old_init in text, "narrow symbol initialization anchor drift")
        text = text.replace(old_init, new_init, 1)
    if allowed_magics is not None:
        process = extract_function(text, "void ProcessIntentAtomicallyV103(")
        magic_terms = " && ".join(f"it.magic!={magic}" for magic in sorted(allowed_magics))
        guarded = process.replace(
            "{\n",
            "{\n   if(" + magic_terms + ") return;\n",
            1,
        )
        text = text.replace(process, guarded, 1)
    return text, guard


def audit_lifecycle(path, entry_path, phases):
    with Path(path).open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    require(rows and rows[0]["event"] == "PHASE_STARTED" and rows[-1]["event"] == "END", "lifecycle start/end missing")
    previous_utc = 0
    current_phase = 0
    pass_pending = None
    entry_days = {0: set(), 1: set(), 2: set()}
    pass_count = 0
    payout_count = 0
    rewards = 0.0
    refund_total = 0.0
    retired = False
    payout_pending = None
    reset_pending = None
    previous_event = None
    pass_day = None
    cycle_start = None
    zone = ZoneInfo("Europe/Prague")
    allowed_events = {
        "PHASE_STARTED",
        "ENTRY_DEAL",
        "MARK",
        "PHASE_PASS",
        "EVAL_PROFIT_DISCARDED",
        "PAYOUT_ELIGIBLE",
        "VIRTUAL_PAYOUT",
        "PAYOUT_CYCLE_RESET",
        "INTERNAL_STATIC_RETIRE",
        "FIRM_BREACH",
        "RETIRED",
        "END",
    }
    for row in rows:
        utc = int(row["utc"])
        phase = int(row["phase"])
        event = row["event"]
        require(event in allowed_events, "unknown/failure lifecycle event")
        require(1704146400 <= utc < 1735689600 and utc >= previous_utc, "noncausal/out-of-scope lifecycle time")
        previous_utc = utc
        require(phase in (0, 1, 2), "invalid phase")
        local_day = datetime.fromtimestamp(utc, UTC).astimezone(zone).date()
        if event == "PHASE_STARTED" and phase > 0:
            require(pass_pending == phase - 1 and phase == current_phase + 1, "phase sequence invalid")
            require(pass_day is not None and local_day > pass_day, "phase handoff must wait for next reset day")
        else:
            require(phase == current_phase, "phase changed without handoff witness")
        require(not retired or event in ("RETIRED", "END"), "activity continued after retirement")
        for key in (
            "balance",
            "equity",
            "anchor",
            "amount",
            "cash",
            "refund",
            "rewards_total",
            "refund_total",
            "minimum_equity",
            "max_daily_loss_pct",
        ):
            require(np.isfinite(float(row[key])), "nonfinite lifecycle value")
        require(int(row["traded_days"]) >= 0 and int(row["cycle_days"]) >= 0, "negative lifecycle counters")
        require(all(int(row[k]) >= 0 for k in ("positions", "orders", "inflight")), "negative native position counts")
        flat = all(int(row[k]) == 0 for k in ("positions", "orders", "inflight"))
        if event == "ENTRY_DEAL":
            entry_days[phase].add(local_day)
            require(int(row["traded_days"]) == len(entry_days[phase]), "native traded-day counter mismatch")
        if event == "PHASE_PASS":
            require(phase == current_phase and phase < 2 and flat, "phase passed without flat predecessor")
            require(
                int(row["traded_days"]) == len(entry_days[phase]) and len(entry_days[phase]) >= 4,
                "phase passed without four witnessed trading days",
            )
            require(float(row["balance"]) >= 10000 * (1 + phases[phase][1]) - 1e-6, "phase target not reached")
            require(pass_pending is None, "duplicate phase pass")
            pass_pending = phase
            pass_count += 1
            pass_day = local_day
            reset_pending = float(row["balance"]) - 10000
        if event == "EVAL_PROFIT_DISCARDED":
            require(
                pass_pending == phase
                and previous_event == "PHASE_PASS"
                and flat
                and abs(float(row["balance"]) - 10000) < 1e-6,
                "phase balance reset invalid",
            )
            require(
                reset_pending is not None and abs(float(row["amount"]) - reset_pending) < 1e-6,
                "phase reset amount mismatch",
            )
            reset_pending = None
        if event == "PHASE_STARTED" and phase > 0:
            require(pass_pending == phase - 1 and phase == current_phase + 1 and flat, "phase sequence invalid")
            require(reset_pending is None, "phase handoff before discarded evaluation profit")
            require(abs(float(row["balance"]) - 10000) < 1e-6, "phase did not start at10K")
            current_phase = phase
            pass_pending = None
            if phase == 2:
                cycle_start = local_day
        if event == "PAYOUT_ELIGIBLE":
            require(phase == 2 and flat and payout_pending is None, "invalid payout eligibility")
            require(cycle_start is not None, "funded cycle start missing")
            elapsed_weekdays = sum(
                (cycle_start.fromordinal(k).weekday() < 5)
                for k in range(cycle_start.toordinal() + 1, local_day.toordinal() + 1)
            )
            require(
                elapsed_weekdays >= 10 and int(row["cycle_days"]) == elapsed_weekdays,
                "payout cycle lacks ten witnessed weekdays",
            )
            payout_pending = (float(row["balance"]) - 10000, float(row["cash"]), float(row["refund"]))
            require(abs(float(row["amount"]) - payout_pending[0]) < 1e-6, "payout amount is not realized surplus")
        if event == "VIRTUAL_PAYOUT":
            amount = float(row["amount"])
            cash = float(row["cash"])
            refund = float(row["refund"])
            require(
                previous_event == "PAYOUT_ELIGIBLE" and payout_pending is not None,
                "payout missing eligibility predecessor",
            )
            require(
                all(abs(a - b) < 1e-6 for a, b in zip((amount, cash, refund), payout_pending, strict=True)),
                "payout differs from eligibility",
            )
            require(phase == 2 and flat and int(row["cycle_days"]) >= 10, "payout before funded/flat/cycle")
            require(amount * 0.8 >= 50 - 1e-6 and abs(cash - amount * 0.8 * 0.985) < 1e-6, "payout economics wrong")
            require(abs(refund - (68.7 * 1.025 if payout_count == 0 else 0.0)) < 1e-6, "fee refund amount mismatch")
            require(abs(float(row["balance"]) - 10000) < 1e-6, "payout reset balance wrong")
            rewards += cash
            refund_total += refund
            payout_count += 1
            payout_pending = None
        if event == "PAYOUT_CYCLE_RESET":
            require(phase == 2 and cycle_start is not None, "cycle reset outside funded")
            cycle_start = local_day
        require(abs(float(row["rewards_total"]) - rewards) < 1e-6, "reward cumulative mismatch")
        require(abs(float(row["refund_total"]) - refund_total) < 1e-6, "refund cumulative mismatch")
        if event in ("INTERNAL_STATIC_RETIRE", "FIRM_BREACH"):
            retired = True
        previous_event = event
    with Path(entry_path).open(encoding="utf-8-sig", newline="") as f:
        entries = list(csv.DictReader(f))
    require(bool(entries), "no native admission observations; cannot certify entry integration")
    require(
        all(int(rows[-1][k]) == 0 for k in ("positions", "orders", "inflight")),
        "native lifecycle ended without flat witness",
    )
    require(payout_pending is None and reset_pending is None, "lifecycle ended with unconfirmed payout/reset")
    admission = []
    for phase in (0, 1, 2):
        selected = [r for r in entries if int(r["phase"]) == phase]
        if not selected:
            continue
        temp = Path(entry_path).with_name(f"phase{phase}-entries.csv")
        with temp.open("w", encoding="utf-8", newline="") as f:
            columns = [k for k in selected[0] if k != "phase"]
            writer = csv.DictWriter(f, fieldnames=columns)
            writer.writeheader()
            writer.writerows({k: v for k, v in r.items() if k != "phase"} for r in selected)
        result = audit_entries(temp, np.array(phases[phase], dtype=float))
        admission.append({"phase": phase, **result})
    return {
        "passed": all(r["passed"] for r in admission),
        "events": len(rows),
        "entries": len(entries),
        "phase_passes": pass_count,
        "highest_phase": current_phase,
        "virtual_payout_count": payout_count,
        "virtual_profit_cash_usd": rewards,
        "fee_refund_usd": refund_total,
        "retired": retired,
        "final_balance": float(rows[-1]["balance"]),
        "final_equity": float(rows[-1]["equity"]),
        "final_open_positions": int(rows[-1]["positions"]),
        "entry_admission": admission,
        "phase_admission_coverage": [r["phase"] for r in admission],
        "funded_phase_reached": current_phase == 2,
        "virtual_payout_witnessed": payout_count > 0,
        "full_wallet_or_broker_payout_certified": False,
        "scope": (
            "One ticket native lifecycle witnesses and entry-state formula on same feed; "
            "no independent signal regeneration"
        ),
    }


def audit_html_cash(report_path, event_path, expected_entries):
    parsed = parse_v103_mt5_html_positions(report_path)
    require(parsed.get("ok") is True, "native lifecycle HTML cannot be parsed")
    require(
        parsed["positions_count"] == expected_entries and parsed["unclosed_remaining"] == 0,
        "native HTML trade count differs from admission trace",
    )
    with Path(event_path).open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    withdrawals = sum(float(r["amount"]) for r in rows if r["event"] in ("EVAL_PROFIT_DISCARDED", "VIRTUAL_PAYOUT"))
    net = sum(r["net_pnl_usd"] for r in parsed["positions"])
    final = float(rows[-1]["balance"])
    require(abs(10000 + net - withdrawals - final) < 1e-6, "native deals/withdrawals/final balance cash mismatch")
    return {
        "passed": True,
        "positions": parsed["positions_count"],
        "net_trade_pnl_usd": net,
        "tester_gross_withdrawals_usd": withdrawals,
        "final_balance_usd": final,
        "cash_error_usd": abs(10000 + net - withdrawals - final),
        "note": "Tester withdrawals include discarded evaluation profit; these are not owner rewards",
    }


def run(register_only=False, tester_timeout_seconds=DEFAULT_TESTER_TIMEOUT_SECONDS):
    require(
        isinstance(tester_timeout_seconds, int)
        and not isinstance(tester_timeout_seconds, bool)
        and 300 <= tester_timeout_seconds <= 1200,
        "tester timeout must be 300..1200 seconds",
    )
    require(not (LIFE / "receipt.json").exists(), "completed native lifecycle exists; do not rewrite registration")
    protocol = registered(tester_timeout_seconds)
    if register_only:
        return protocol
    require(not (LIFE / "receipt.json").exists(), "completed native lifecycle exists; do not overwrite")
    portable = DEFAULT_PORTABLE_ROOT
    results = []
    for profile, policy in protocol["profiles"].items():
        folder = LIFE / profile
        folder.mkdir(exist_ok=True)
        require(not (folder / "result.json").exists(), "profile native lifecycle attempt exists")
        text, guard = source_for(policy)
        (folder / "Include").mkdir(exist_ok=True)
        mq5 = folder / "OwnerLifecycle.mq5"
        mq5.write_text(text, encoding="utf-8")
        (folder / "Include/Naqex_PropGuard.mqh").write_text(guard, encoding="utf-8")
        shutil.copy2(GUARD.with_name("Naqex_Signals_7E.mqh"), folder / "Include/Naqex_Signals_7E.mqh")
        log = folder / "compile.log"
        _process_run(
            [
                str(portable / "MetaEditor64.exe"),
                "/portable",
                f"/compile:{mq5}",
                f"/include:{portable / 'MQL5'}",
                f"/log:{log}",
            ],
            portable,
            60,
        )
        require("0 errors, 0 warnings" in log.read_text(encoding="utf-16"), "native lifecycle compilation failed")
        exp = portable / "MQL5/Experts/OwnerQualification"
        exp.mkdir(parents=True, exist_ok=True)
        shutil.copy2(mq5.with_suffix(".ex5"), exp / "OwnerLifecycle.ex5")
        setname = f"owner_lifecycle_{profile}.set"
        setfile = portable / "MQL5/Profiles/Tester" / setname
        setfile.write_bytes((OUT / f"presets/{profile}_P1_RESEARCH_ONLY.set").read_bytes())
        ini = folder / "tester.ini"
        reportstem = f"owner_{LIFE.name}_{profile}"
        ini.write_text(
            f"[Common]\nLogin={PRIMARY_DEMO_LOGIN}\nServer={EXPECTED_SERVER}\nKeepPrivate=1\nNewsEnable=0\n"
            "[Charts]\nProfileLast=OwnerQualification_NoCharts\nMaxBars=1\n[Experts]\nEnabled=0\nAllowLiveTrading=0\nAllowDllImport=0\n"
            "[Tester]\nExpert=OwnerQualification\\OwnerLifecycle.ex5\n" + f"ExpertParameters={setname}\n"
            "Symbol=USDJPY\nPeriod=M5\nModel=1\nExecutionMode=0\nOptimization=0\nFromDate=2024.01.02\nToDate=2024.12.31\n"
            "ForwardMode=0\nDeposit=10000\nCurrency=USD\nLeverage=1:100\nVisual=0\nUseLocal=1\nUseRemote=0\nUseCloud=0\nShutdownTerminal=1\n"
            f"Report={reportstem}\nReplaceReport=0\n",
            encoding="ascii",
        )
        atomic_write_json(
            folder / "run-registration.json",
            {
                "protocol_sha256": sha256_file(LIFE / "protocol.json"),
                "tester_ea_sha256": sha256_file(mq5),
                "guard_sha256": sha256_file(folder / "Include/Naqex_PropGuard.mqh"),
                "preset_sha256": sha256_file(setfile),
                "ini_sha256": sha256_file(ini),
                "signal_include_sha256": sha256_file(GUARD.with_name("Naqex_Signals_7E.mqh")),
            },
        )
        trace_names = (
            "OwnerLifecycle.csv",
            "OwnerQualificationEntries.csv",
            "OwnerAdmissionTiming.csv",
            "OwnerDealTrace.csv",
        )
        for name in trace_names:
            for old in (portable / "Tester").glob("Agent-*/MQL5/Files/" + name):
                old.unlink()
        began = time.monotonic()
        require(
            not (portable / (reportstem + ".htm")).exists(),
            "native lifecycle report already exists; stale report reuse forbidden",
        )
        wall_started = time.time()
        rc = _process_run(
            [str(portable / "terminal64.exe"), "/portable", f"/config:{ini}"],
            portable,
            tester_timeout_seconds,
        )
        report_candidates_early = [
            path for path in (portable / f"{reportstem}.htm", portable / f"{reportstem}.html") if path.is_file()
        ]
        require(
            len(report_candidates_early) == 1,
            f"native Tester exited without a report (rc={rc}); update/auth/restart is not a completed run",
        )
        for name in trace_names:
            traces = list((portable / "Tester").glob("Agent-*/MQL5/Files/" + name))
            require(len(traces) == 1, "native lifecycle trace missing/ambiguous: " + name)
            shutil.copy2(traces[0], folder / name)
        with (folder / "OwnerAdmissionTiming.csv").open(encoding="utf-8-sig", newline="") as f:
            timing_rows = list(csv.DictReader(f))
        with (folder / "OwnerDealTrace.csv").open(encoding="utf-8-sig", newline="") as f:
            deal_rows = list(csv.DictReader(f))
        require(len(timing_rows) > 0, "native admission timing trace is empty")
        require(len(deal_rows) > 0, "native deal conversion trace is empty")
        parsed = audit_lifecycle(
            folder / "OwnerLifecycle.csv", folder / "OwnerQualificationEntries.csv", policy["phases"]
        )
        require(len(timing_rows) == parsed["entries"], "native admission timing coverage drift")
        require(len(deal_rows) == parsed["entries"], "native deal conversion coverage drift")
        report = portable / (reportstem + ".htm")
        require(
            report.exists() and report.stat().st_mtime >= wall_started - 1, "native lifecycle HTML report missing/stale"
        )
        html_cash = audit_html_cash(report, folder / "OwnerLifecycle.csv", parsed["entries"])
        shutil.copy2(report, folder / report.name)
        row = {
            "profile": profile,
            "native_completed": True,
            "terminal_return_code": rc,
            "elapsed_seconds": time.monotonic() - began,
            "audit": parsed,
            "html_cash_audit": html_cash,
            "raw_trace_sha256": sha256_file(folder / "OwnerLifecycle.csv"),
            "raw_entry_sha256": sha256_file(folder / "OwnerQualificationEntries.csv"),
            "admission_timing_sha256": sha256_file(folder / "OwnerAdmissionTiming.csv"),
            "deal_trace_sha256": sha256_file(folder / "OwnerDealTrace.csv"),
            "report_sha256": sha256_file(report),
        }
        atomic_write_json(folder / "result.json", row)
        results.append(row)
        print(json.dumps(row), flush=True)
    receipt = {
        "schema": "owner-one-ticket-native-lifecycle-result-v1",
        "rows": results,
        "passed": all(r["audit"]["passed"] for r in results),
        "source_sha256": sha256_file(Path(__file__)),
        "protocol_sha256": sha256_file(LIFE / "protocol.json"),
        "broker_order_calls": 0,
        "holdout_rows_analysed": 0,
        "spend_vnd": 0,
        "same_feed_native_lifecycle_tested": True,
        "independent_whole_signal_and_wallet_parity_certified": False,
        "real_payout_or_provisioning_certified": False,
    }
    atomic_write_json(LIFE / "receipt.json", receipt)
    return receipt


def run_narrow_residuals(
    output: Path,
    *,
    profile: str = "T3_BALANCED_EV",
    from_date: str = "2024.02.20",
    to_date: str = "2024.03.01",
    tester_timeout_seconds: int = 1800,
    narrow_scope: str = "e1_e6",
) -> dict[str, Any]:
    require(profile in PROFILES, "narrow residual profile must be registered")
    require(narrow_scope in ("e1_e6", "e3"), "narrow scope must be e1_e6 or e3")
    require(from_date >= "2024.01.01" and to_date <= "2024.12.31" and from_date < to_date, "narrow window invalid")
    require(
        isinstance(tester_timeout_seconds, int)
        and not isinstance(tester_timeout_seconds, bool)
        and 300 <= tester_timeout_seconds <= 7200,
        "narrow tester timeout must be 300..7200 seconds",
    )
    output = output.resolve()
    require(not output.exists(), "narrow residual output already exists")
    output.mkdir(parents=True)
    meta, arrays = load()
    variant_index = meta["variants"].index({"profile": profile, "capital_usd": 10000})
    policy = {"phases": arrays["profiles"][variant_index].tolist()}
    portable = DEFAULT_PORTABLE_ROOT
    allowed_magics = {20261122, 20261128} if narrow_scope == "e1_e6" else {20261125}
    symbols = ["USDJPY", "EURJPY"] if narrow_scope == "e1_e6" else ["GBPUSD"]
    text, guard = source_for(
        policy,
        allowed_magics=allowed_magics,
        narrow_symbols=True if narrow_scope == "e1_e6" else "e3",
    )
    folder = output / profile
    (folder / "Include").mkdir(parents=True)
    source = folder / "OwnerLifecycleNarrow.mq5"
    source.write_text(text, encoding="utf-8")
    (folder / "Include/Naqex_PropGuard.mqh").write_text(guard, encoding="utf-8")
    shutil.copy2(GUARD.with_name("Naqex_Signals_7E.mqh"), folder / "Include/Naqex_Signals_7E.mqh")
    compile_log = folder / "compile.log"
    _process_run(
        [
            str(portable / "MetaEditor64.exe"),
            "/portable",
            f"/compile:{source}",
            f"/include:{portable / 'MQL5'}",
            f"/log:{compile_log}",
        ],
        portable,
        60,
    )
    raw_compile = compile_log.read_bytes()
    compile_text = raw_compile.decode(
        "utf-16" if raw_compile.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig",
        errors="replace",
    )
    require("0 errors, 0 warnings" in compile_text, "narrow native compilation failed")
    expert_dir = portable / "MQL5/Experts/OwnerQualification"
    expert_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source.with_suffix(".ex5"), expert_dir / "OwnerLifecycleNarrow.ex5")
    setname = f"owner_lifecycle_narrow_{profile}.set"
    setfile = portable / "MQL5/Profiles/Tester" / setname
    setfile.write_bytes((OUT / f"presets/{profile}_P1_RESEARCH_ONLY.set").read_bytes())
    reportstem = f"owner_narrow_{output.name}_{profile}"
    ini = folder / "tester.ini"
    ini.write_text(
        f"[Common]\nLogin={PRIMARY_DEMO_LOGIN}\nServer={EXPECTED_SERVER}\nKeepPrivate=1\nNewsEnable=0\n"
        "[Charts]\nProfileLast=OwnerQualification_NoCharts\nMaxBars=1\n"
        "[Experts]\nEnabled=0\nAllowLiveTrading=0\nAllowDllImport=0\n"
        "[Tester]\nExpert=OwnerQualification\\OwnerLifecycleNarrow.ex5\n"
        f"ExpertParameters={setname}\nSymbol=USDJPY\nPeriod=M5\nModel=1\nExecutionMode=0\n"
        f"Optimization=0\nFromDate={from_date}\nToDate={to_date}\nForwardMode=0\n"
        "Deposit=10000\nCurrency=USD\nLeverage=1:100\nVisual=0\nUseLocal=1\n"
        f"UseRemote=0\nUseCloud=0\nShutdownTerminal=1\nReport={reportstem}\nReplaceReport=0\n",
        encoding="ascii",
    )
    trace_names = (
        "OwnerLifecycle.csv",
        "OwnerQualificationEntries.csv",
        "OwnerAdmissionTiming.csv",
        "OwnerDealTrace.csv",
    )
    for name in trace_names:
        for old in (portable / "Tester").glob("Agent-*/MQL5/Files/" + name):
            old.unlink()
    started = time.monotonic()
    rc = _process_run(
        [str(portable / "terminal64.exe"), "/portable", f"/config:{ini}"],
        portable,
        tester_timeout_seconds,
    )
    for name in trace_names:
        traces = list((portable / "Tester").glob("Agent-*/MQL5/Files/" + name))
        require(len(traces) == 1, f"narrow trace missing or ambiguous: {name}")
        shutil.copy2(traces[0], folder / name)
    admission_rows = list(csv.DictReader((folder / "OwnerQualificationEntries.csv").open(encoding="utf-8-sig", newline="")))
    timing_rows = list(csv.DictReader((folder / "OwnerAdmissionTiming.csv").open(encoding="utf-8-sig", newline="")))
    deal_rows = list(csv.DictReader((folder / "OwnerDealTrace.csv").open(encoding="utf-8-sig", newline="")))
    expected_timing = {
        "signal_utc", "process_utc", "server_time", "tick_server_time", "tick_server_msc", "phase",
        "engine", "symbol", "bid", "ask", "usdjpy_bid", "usdjpy_ask", "usdjpy_tick_loss",
    }
    expected_deals = {
        "deal_server_time", "deal_server_msc", "phase", "position_id", "entry_deal", "deal", "magic", "symbol",
        "entry_type", "entry_price", "exit_price", "volume", "quote_pnl", "profit", "commission",
        "implied_rate", "symbol_bid", "symbol_ask", "symbol_tick_loss", "usdjpy_bid",
        "usdjpy_ask", "usdjpy_tick_loss", "server_now", "timer_utc",
    }
    require(bool(admission_rows), "narrow admission trace is empty")
    require(bool(timing_rows) and set(timing_rows[0]) == expected_timing, "narrow timing schema drift")
    require(bool(deal_rows) and set(deal_rows[0]) == expected_deals, "narrow deal schema drift")
    require(len(admission_rows) == len(timing_rows), "narrow admission/timing coverage drift")
    allowed_engines = {"E1_USDJPY_TOKYO", "E6_EURJPY_VOLCOMP"} if narrow_scope == "e1_e6" else {"E3_GBPUSD_VH"}
    require({row["engine"] for row in timing_rows} <= allowed_engines, "narrow engine filter breached")
    require(set(symbols) <= {row["symbol"] for row in deal_rows}, "narrow residual symbols not observed")
    require(all(int(row["tick_server_msc"]) >= 0 for row in timing_rows), "narrow invalid tick milliseconds")
    report_candidates = [
        path for path in (portable / f"{reportstem}.htm", portable / f"{reportstem}.html") if path.is_file()
    ]
    require(len(report_candidates) == 1, "narrow native report missing or ambiguous")
    report = report_candidates[0]
    shutil.copy2(report, folder / report.name)
    result = {
        "schema": "owner-narrow-native-observability-result-v1",
        "profile": profile,
        "window": [from_date, to_date],
        "allowed_magics": sorted(allowed_magics),
        "symbols": symbols,
        "terminal_return_code": rc,
        "elapsed_seconds": time.monotonic() - started,
        "admissions": len(admission_rows),
        "timing_rows": len(timing_rows),
        "deal_rows": len(deal_rows),
        "engines": sorted({row["engine"] for row in timing_rows}),
        "deal_symbols": sorted({row["symbol"] for row in deal_rows}),
        "source_sha256": sha256_file(Path(__file__)),
        "tester_source_sha256": sha256_file(source),
        "trace_sha256": {
            "admission": sha256_file(folder / "OwnerQualificationEntries.csv"),
            "timing": sha256_file(folder / "OwnerAdmissionTiming.csv"),
            "deals": sha256_file(folder / "OwnerDealTrace.csv"),
            "report": sha256_file(report),
        },
        "broker_order_calls": 0,
        "holdout_rows_analysed": 0,
        "spend_vnd": 0,
        "passed": True,
    }
    atomic_write_json(output / "result.json", result)
    return result


def history_sync_source() -> str:
    symbols = ",".join(f'"{symbol}"' for symbol in HISTORY_SYNC_SYMBOLS)
    return f"""
#property strict
#property tester_file "naqex_red_news_utc.csv"
bool g_sync_done=false;
string g_symbols[8]={{ {symbols} }};
int g_handles[8];
int OnInit()
{{
   if(!MQLInfoInteger(MQL_TESTER)) return INIT_FAILED;
   for(int i=0;i<ArraySize(g_symbols);i++)
   {{
      if(!SymbolSelect(g_symbols[i],true)) return INIT_FAILED;
      g_handles[i]=iATR(g_symbols[i],PERIOD_D1,14);
      if(g_handles[i]==INVALID_HANDLE) return INIT_FAILED;
   }}
   return INIT_SUCCEEDED;
}}
void OnTick(){{
   if(g_sync_done) return;
   if(TimeCurrent()<D'2024.12.30 23:50:00') return;
   const datetime from=D'2024.01.01 00:00';
   const datetime to=D'2024.12.31 23:59:59';
   int f=FileOpen("OwnerHistorySync.csv",FILE_WRITE|FILE_CSV|FILE_ANSI,',');
   if(f==INVALID_HANDLE){{TesterStop();return;}}
   FileWrite(f,"symbol","bars","first_server_time","last_server_time","from_server_time","to_server_time","holdout_rows");
   for(int i=0;i<ArraySize(g_symbols);i++)
   {{
      MqlRates rates[];
      ArraySetAsSeries(rates,false);
      int bars=CopyRates(g_symbols[i],PERIOD_M1,from,to,rates);
      if(bars<=100000){{FileClose(f);TesterStop();return;}}
      datetime first=rates[0].time,last=rates[bars-1].time;
      if(first>=D'2025.01.01 00:00' || last>=D'2025.01.01 00:00'){{FileClose(f);TesterStop();return;}}
      FileWrite(f,g_symbols[i],bars,(long)first,(long)last,(long)from,(long)to,0);
   }}
   FileClose(f);
   g_sync_done=true;
   TesterStop();
}}
void OnTimer(){{}}
void OnDeinit(const int reason){{for(int i=0;i<ArraySize(g_symbols);i++)IndicatorRelease(g_handles[i]);}}
""".strip()


def verify_history_sync_rows(rows: list[dict[str, Any]]) -> dict[str, dict[str, int]]:
    require(len(rows) == len(HISTORY_SYNC_SYMBOLS), "history sync symbol coverage incomplete")
    require({row["symbol"] for row in rows} == set(HISTORY_SYNC_SYMBOLS), "history sync symbol identity drift")
    expected_window = int(datetime.fromisoformat("2024-01-02T00:00:00+00:00").timestamp())
    expected_end = int(datetime.fromisoformat("2024-12-30T23:51:00+00:00").timestamp())
    python_expectations = {}
    for symbol in HISTORY_SYNC_SYMBOLS:
        with np.load(DEFAULT_FTMO_M1_DIR / f"{symbol}.npz", allow_pickle=False) as sealed:
            server_ts = np.asarray(sealed["ts_server_raw"], dtype=np.int64)
            selected = server_ts[(server_ts >= expected_window) & (server_ts < expected_end)]
        require(len(selected) > 0, f"sealed Python M1 expectations missing: {symbol}")
        python_expectations[symbol] = {
            "bars": int(len(selected)),
            "first_server_time": int(selected.min()),
            "last_server_time": int(selected.max()),
        }
    for row in rows:
        symbol = row["symbol"]
        first_key = "first_server_time" if "first_server_time" in row else "first_utc"
        last_key = "last_server_time" if "last_server_time" in row else "last_utc"
        actual = {
            "bars": int(row["bars"]),
            "first_server_time": int(row[first_key]),
            "last_server_time": int(row[last_key]),
        }
        require(actual == python_expectations[symbol], f"history sync differs from sealed Python M1: {symbol}")
        require(int(row[last_key]) < 1735689600 and int(row["holdout_rows"]) == 0, "history sync holdout breach")
    return python_expectations


def run_history_sync(output: Path, *, tester_timeout_seconds: int = 7200) -> dict[str, Any]:
    require(
        isinstance(tester_timeout_seconds, int)
        and not isinstance(tester_timeout_seconds, bool)
        and 1800 <= tester_timeout_seconds <= 7200,
        "history sync timeout must be 1800..7200 seconds",
    )
    output = output.resolve()
    require(not output.exists(), "history sync output already exists")
    output.mkdir(parents=True)
    portable = DEFAULT_PORTABLE_ROOT
    source = output / "OwnerHistorySync.mq5"
    source.write_text(history_sync_source(), encoding="utf-8")
    compile_log = output / "compile.log"
    _process_run(
        [
            str(portable / "MetaEditor64.exe"),
            "/portable",
            f"/compile:{source}",
            f"/include:{portable / 'MQL5'}",
            f"/log:{compile_log}",
        ],
        portable,
        60,
    )
    raw_compile = compile_log.read_bytes()
    compile_text = raw_compile.decode(
        "utf-16" if raw_compile.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig",
        errors="replace",
    )
    require("0 errors, 0 warnings" in compile_text, "history sync compilation failed")
    expert_dir = portable / "MQL5/Experts/OwnerQualification"
    expert_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source.with_suffix(".ex5"), expert_dir / source.with_suffix(".ex5").name)
    ini = output / "tester.ini"
    reportstem = f"owner_history_sync_{output.name}"
    ini.write_text(
        f"[Common]\nLogin={PRIMARY_DEMO_LOGIN}\nServer={EXPECTED_SERVER}\nKeepPrivate=1\nNewsEnable=0\n"
        "[Charts]\nProfileLast=OwnerQualification_NoCharts\nMaxBars=1\n"
        "[Experts]\nEnabled=0\nAllowLiveTrading=0\nAllowDllImport=0\n"
        "[Tester]\nExpert=OwnerQualification\\OwnerHistorySync.ex5\n"
        "Symbol=USDJPY\nPeriod=M5\nModel=1\nExecutionMode=0\nOptimization=0\n"
        "FromDate=2024.01.02\nToDate=2024.12.31\nForwardMode=0\n"
        "Deposit=10000\nCurrency=USD\nLeverage=1:100\nVisual=0\nUseLocal=1\n"
        f"UseRemote=0\nUseCloud=0\nShutdownTerminal=1\nReport={reportstem}\nReplaceReport=0\n",
        encoding="ascii",
    )
    for old in (portable / "Tester").glob("Agent-*/MQL5/Files/OwnerHistorySync.csv"):
        old.unlink()
    started = time.monotonic()
    rc = _process_run(
        [str(portable / "terminal64.exe"), "/portable", f"/config:{ini}"],
        portable,
        tester_timeout_seconds,
    )
    traces = list((portable / "Tester").glob("Agent-*/MQL5/Files/OwnerHistorySync.csv"))
    require(len(traces) == 1, "history sync manifest missing or ambiguous")
    manifest = output / "OwnerHistorySync.csv"
    shutil.copy2(traces[0], manifest)
    rows = list(csv.DictReader(manifest.open(encoding="utf-8-sig", newline="")))
    python_expectations = verify_history_sync_rows(rows)
    result = {
        "schema": "owner-native-history-sync-result-v1",
        "terminal_return_code": rc,
        "elapsed_seconds": time.monotonic() - started,
        "symbols": [row["symbol"] for row in rows],
        "bars": {row["symbol"]: int(row["bars"]) for row in rows},
        "first_server_time": {
            row["symbol"]: int(row.get("first_server_time", row.get("first_utc"))) for row in rows
        },
        "last_server_time": {
            row["symbol"]: int(row.get("last_server_time", row.get("last_utc"))) for row in rows
        },
        "manifest_sha256": sha256_file(manifest),
        "python_expectations": python_expectations,
        "source_sha256": sha256_file(source),
        "runner_sha256": sha256_file(Path(__file__)),
        "broker_order_calls": 0,
        "holdout_rows_analysed": 0,
        "spend_vnd": 0,
        "passed": True,
    }
    atomic_write_json(output / "result.json", result)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--register-only", action="store_true")
    parser.add_argument(
        "--lifecycle-dir",
        type=Path,
        help="New empty lifecycle attempt directory; default is the sealed lifecycle-03 directory",
    )
    parser.add_argument(
        "--tester-timeout-seconds",
        type=int,
        default=DEFAULT_TESTER_TIMEOUT_SECONDS,
    )
    parser.add_argument("--narrow-residuals", action="store_true")
    parser.add_argument("--history-sync", action="store_true")
    parser.add_argument("--narrow-scope", choices=("e1_e6", "e3"), default="e1_e6")
    parser.add_argument("--from-date", default="2024.02.20")
    parser.add_argument("--to-date", default="2024.03.01")
    args = parser.parse_args()
    if args.lifecycle_dir is not None:
        LIFE = args.lifecycle_dir.resolve()
    if args.narrow_residuals and args.history_sync:
        parser.error("--narrow-residuals and --history-sync are mutually exclusive")
    if args.narrow_residuals:
        if args.lifecycle_dir is None:
            parser.error("--narrow-residuals requires --lifecycle-dir")
        print(
            json.dumps(
                run_narrow_residuals(
                    LIFE,
                    tester_timeout_seconds=args.tester_timeout_seconds,
                    narrow_scope=args.narrow_scope,
                    from_date=args.from_date,
                    to_date=args.to_date,
                ),
                indent=2,
            )
        )
    elif args.history_sync:
        if args.lifecycle_dir is None:
            parser.error("--history-sync requires --lifecycle-dir")
        print(
            json.dumps(
                run_history_sync(
                    LIFE,
                    tester_timeout_seconds=args.tester_timeout_seconds,
                ),
                indent=2,
            )
        )
    else:
        run(args.register_only, args.tester_timeout_seconds)
