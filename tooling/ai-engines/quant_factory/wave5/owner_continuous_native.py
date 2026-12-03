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

from quant_factory.wave4.same_feed_mt5_parity import DEFAULT_PORTABLE_ROOT, parse_v103_mt5_html_positions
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


def registered():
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
    }
    LIFE.mkdir(exist_ok=True)
    path = LIFE / "protocol.json"
    if path.exists():
        require(json.loads(path.read_bytes()) == protocol, "lifecycle protocol changed; use a new registered attempt")
    else:
        atomic_write_json(path, protocol)
    return protocol


def source_for(policy):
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
double g_ownerRewards=0.,g_ownerRefund=0.;
bool g_ownerRetired=false;
double g_ownerMinEq=10000.,g_ownerMaxDailyLoss=0.;
int g_ownerLastMarkMinute=-1;
int g_ownerEventFile=INVALID_HANDLE;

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
    text = text.replace(body, body[:-1] + "\n   OwnerOnEntryDeal(trans);\n}", 1)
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


def run(register_only=False):
    require(not (LIFE / "receipt.json").exists(), "completed native lifecycle exists; do not rewrite registration")
    protocol = registered()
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
        for name in ("OwnerLifecycle.csv", "OwnerQualificationEntries.csv"):
            for old in (portable / "Tester").glob("Agent-*/MQL5/Files/" + name):
                old.unlink()
        began = time.monotonic()
        require(
            not (portable / (reportstem + ".htm")).exists(),
            "native lifecycle report already exists; stale report reuse forbidden",
        )
        wall_started = time.time()
        rc = _process_run([str(portable / "terminal64.exe"), "/portable", f"/config:{ini}"], portable, 300)
        for name in ("OwnerLifecycle.csv", "OwnerQualificationEntries.csv"):
            traces = list((portable / "Tester").glob("Agent-*/MQL5/Files/" + name))
            require(len(traces) == 1, "native lifecycle trace missing/ambiguous: " + name)
            shutil.copy2(traces[0], folder / name)
        parsed = audit_lifecycle(
            folder / "OwnerLifecycle.csv", folder / "OwnerQualificationEntries.csv", policy["phases"]
        )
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


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--register-only", action="store_true")
    run(parser.parse_args().register_only)
