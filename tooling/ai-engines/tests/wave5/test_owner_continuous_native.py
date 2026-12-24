"""Lifecycle witnesses, not live execution or a substitute for native runs."""

import csv
import sys
import time
from pathlib import Path

import pytest
from quant_factory.wave5.owner_continuous_native import (
    audit_html_cash,
    audit_lifecycle,
    history_sync_source,
    source_for,
)
from quant_factory.wave5.owner_execution_qualification import EA, _process_run, extract_function

PHASES = [
    [4.5, 0.1, 0, 4.5, 4.5, 0.6, 7, 0.3, 4.25, 9.5, 1, 2.25, 2.75, 2.5, 2.25, 3],
    [3.5, 0.05, 0, 3.5, 4.5, 0.6, 7, 0.3, 4, 9.5, 1, 2.25, 2.75, 2.5, 2.25, 3],
    [1, 0, 0, 1, 3.5, 0.65, 6, 0.4, 2.5, 8, 0, 1, 1.5, 1.25, 1, 2],
]


def event(kind, phase=0, utc=1704196800, balance=10000, **changes):
    row = dict(
        utc=utc,
        event=kind,
        phase=phase,
        balance=balance,
        equity=balance,
        anchor=10000,
        positions=0,
        orders=0,
        inflight=0,
        traded_days=4,
        cycle_days=0,
        amount=0,
        cash=0,
        refund=0,
        rewards_total=0,
        refund_total=0,
        minimum_equity=10000,
        max_daily_loss_pct=0,
    )
    row.update(changes)
    return row


def write(path, rows, columns=None):
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=columns or list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    return path


def empty_entries(tmp_path):
    p = tmp_path / "entries.csv"
    row = dict(
        phase=0,
        utc=1704196800,
        engine="E1_USDJPY_TOKYO",
        balance=10000,
        equity=10000,
        anchor=10000,
        capital=10000,
        base_pct=0.16,
        mult=4.5,
        raw_loss=100,
        sym_headroom=3,
        factor_headroom=3,
        free_margin=10000,
        margin_perlot=1000,
        minimum=0.01,
        step=0.01,
        maximum=100,
        lots=0.68,
    )
    write(p, [row])
    return p


def simple_path():
    base = 1704196800
    rows = [event("PHASE_STARTED", traded_days=0)]
    for n, day in enumerate((0, 1, 2, 3), 1):
        rows.append(event("ENTRY_DEAL", utc=base + day * 86400, traded_days=n))
    rows += [
        event("PHASE_PASS", utc=base + 3 * 86400, balance=11000, amount=1000),
        event("EVAL_PROFIT_DISCARDED", utc=base + 3 * 86400, amount=1000),
        event("PHASE_STARTED", phase=1, utc=base + 6 * 86400, traded_days=0),
    ]
    for n, day in enumerate((6, 7, 8, 9), 1):
        rows.append(event("ENTRY_DEAL", phase=1, utc=base + day * 86400, traded_days=n))
    rows += [
        event("PHASE_PASS", phase=1, utc=base + 9 * 86400, balance=10500, amount=500),
        event("EVAL_PROFIT_DISCARDED", phase=1, utc=base + 9 * 86400, amount=500),
        event("PHASE_STARTED", phase=2, utc=base + 10 * 86400, traded_days=0),
        event("END", phase=2, utc=base + 10 * 86400, traded_days=0),
    ]
    return rows


def test_two_phase_witness_chain_needs_realized_targets_and_resets(tmp_path):
    result = audit_lifecycle(write(tmp_path / "trace.csv", simple_path()), empty_entries(tmp_path), PHASES)
    assert result["phase_passes"] == 2 and result["highest_phase"] == 2
    assert not result["full_wallet_or_broker_payout_certified"]


@pytest.mark.parametrize(
    "mutation", ["positions", "orders", "inflight", "target", "traded_days", "nan", "future", "duplicate"]
)
def test_phase_poison_cannot_become_pass(tmp_path, mutation):
    rows = simple_path()
    pos = next(i for i, r in enumerate(rows) if r["event"] == "PHASE_PASS")
    if mutation in ("positions", "orders", "inflight"):
        rows[pos][mutation] = 1
    if mutation == "target":
        rows[pos]["balance"] = 10999
    if mutation == "traded_days":
        rows[pos]["traded_days"] = 3
    if mutation == "nan":
        rows[pos]["equity"] = float("nan")
    if mutation == "future":
        rows[pos]["utc"] = 1735689600
    if mutation == "duplicate":
        rows.insert(pos + 1, dict(rows[pos]))
    with pytest.raises(ValueError):
        audit_lifecycle(write(tmp_path / "bad.csv", rows), empty_entries(tmp_path), PHASES)


def test_virtual_cash_and_fee_refund_cannot_be_counted_twice(tmp_path):
    rows = simple_path()[:-1]
    payout = event("VIRTUAL_PAYOUT", phase=2, utc=1704196800 + 24 * 86400)
    payout.update(cycle_days=10, amount=100, cash=78.8, refund=70.4175, rewards_total=78.8, refund_total=70.4175)
    eligible = dict(payout, event="PAYOUT_ELIGIBLE", balance=10100, equity=10100, rewards_total=0, refund_total=0)
    rows += [eligible, payout, dict(payout, event="END")]
    good = audit_lifecycle(write(tmp_path / "good.csv", rows), empty_entries(tmp_path), PHASES)
    assert good["virtual_profit_cash_usd"] == pytest.approx(78.8)
    assert good["fee_refund_usd"] == pytest.approx(70.4175)
    rows.insert(-1, dict(payout, utc=1704196800 + 25 * 86400, rewards_total=157.6, refund_total=140.835))
    rows[-1]["utc"] = 1704196800 + 25 * 86400
    with pytest.raises(ValueError, match="refund|eligibility"):
        audit_lifecycle(write(tmp_path / "double.csv", rows), empty_entries(tmp_path), PHASES)


def test_native_derivative_keeps_risk_function_and_refuses_non_tester():
    text, guard = source_for(dict(phases=PHASES))
    assert "if(!MQLInfoInteger(MQL_TESTER)) return INIT_FAILED;" in text
    assert extract_function(text, "double ComputePhaseRiskMultiplierV103(") == extract_function(
        EA.read_text(encoding="utf-8"), "double ComputePhaseRiskMultiplierV103("
    )
    assert "TesterWithdrawal(excess)" in text
    assert "TesterWithdrawal(profit)" in text
    assert "TesterDeposit(" not in text
    assert "g_ownerPhaseTraded>=4 && OwnerFlat()" in text
    assert "(InpGuardDryRunLogOnly && !MQLInfoInteger(MQL_TESTER))" in guard
    assert 'FileOpen("OwnerAdmissionTiming.csv"' in text
    assert 'FileOpen("OwnerDealTrace.csv"' in text
    assert "SYMBOL_TRADE_TICK_VALUE_LOSS" in text
    assert "OwnerOnEntryDeal(trans); OwnerDealTrace(trans);" in text
    trace = extract_function(text, "void OwnerDealTrace(")
    assert "HistorySelect(" not in trace
    assert "OWNER_DEAL_TRACE_MISSING_ENTRY" in trace


def test_reset_calendar_uses_ea_ordinal_key_instead_of_yyyymmdd():
    text, _ = source_for(dict(phases=PHASES))
    assert "g_ownerLastCycleDay/1000" in text
    assert "(g_ownerLastCycleDay%1000)*86400" in text


def test_narrow_residual_source_limits_engines_and_feeds():
    text, _ = source_for(
        dict(phases=PHASES),
        allowed_magics={20261122, 20261128},
        narrow_symbols=True,
    )
    assert "if(it.magic!=20261122 && it.magic!=20261128) return;" in text
    assert "g_signals.Init(InpSymUSDJPY, InpSymEURJPY, InpSymEURJPY" in text
    assert "g_signals.Init(InpSymUSDJPY, InpSymGBPUSD" not in text
    assert extract_function(text, "double ComputePhaseRiskMultiplierV103(") == extract_function(
        EA.read_text(encoding="utf-8"), "double ComputePhaseRiskMultiplierV103("
    )
    e3_text, _ = source_for(
        dict(phases=PHASES),
        allowed_magics={20261125},
        narrow_symbols="e3",
    )
    assert "if(it.magic!=20261125) return;" in e3_text
    assert "g_signals.Init(InpSymGBPUSD, InpSymGBPUSD, InpSymGBPUSD" in e3_text


def test_history_sync_source_is_read_only_and_holdout_sealed():
    source = history_sync_source()
    for symbol in ("USDJPY", "GBPUSD", "EURJPY", "US100.cash", "US500.cash", "EURUSD", "AUDUSD", "USDCAD"):
        assert f'"{symbol}"' in source
    assert "MQLInfoInteger(MQL_TESTER)" in source
    assert "D'2024.12.31 23:59:59'" in source
    assert "D'2025.01.01 00:00'" in source
    assert "OrderSend" not in source
    assert "CopyRates(g_symbols[i],PERIOD_M1" in source
    assert source.index("void OnTick()") < source.index("CopyRates(g_symbols[i],PERIOD_M1")
    assert "D'2024.12.30 23:50:00'" in source
    assert "bars<=100000" in source


def test_offline_tester_ini_uses_primary_demo_cached_account(monkeypatch, tmp_path):
    from quant_factory.wave5 import owner_continuous_native as module

    source = Path(module.__file__).read_text(encoding="utf-8")
    assert source.count("f\"[Common]\\nLogin={PRIMARY_DEMO_LOGIN}\\nServer={EXPECTED_SERVER}") == 3
    assert "Password=" not in source


@pytest.mark.parametrize("mutation", ["unwitnessed_days", "jump_phase", "reset_amount", "activity_after_retire"])
def test_lifecycle_independent_witness_mutations(tmp_path, mutation):
    rows = simple_path()
    if mutation == "unwitnessed_days":
        rows = [r for r in rows if not (r["event"] == "ENTRY_DEAL" and r["phase"] == 0)]
    if mutation == "jump_phase":
        rows.insert(1, event("MARK", phase=2))
    if mutation == "reset_amount":
        next(r for r in rows if r["event"] == "EVAL_PROFIT_DISCARDED")["amount"] = 999
    if mutation == "activity_after_retire":
        rows.insert(1, event("INTERNAL_STATIC_RETIRE"))
    with pytest.raises(ValueError):
        audit_lifecycle(write(tmp_path / "mutated.csv", rows), empty_entries(tmp_path), PHASES)


@pytest.mark.parametrize(
    "mutation", ["no_admission", "unknown_event", "negative_position", "nonflat_end", "payout_pending"]
)
def test_missing_native_witness_never_becomes_complete(tmp_path, mutation):
    rows = simple_path()
    entries = empty_entries(tmp_path)
    if mutation == "no_admission":
        write(entries, [], ["phase", "utc", "engine"])
    if mutation == "unknown_event":
        rows[1]["event"] = "HIDDEN_FIRM_BREACH"
    if mutation == "negative_position":
        rows[-1]["positions"] = -1
    if mutation == "nonflat_end":
        rows[-1]["positions"] = 1
    if mutation == "payout_pending":
        row = event(
            "PAYOUT_ELIGIBLE",
            phase=2,
            utc=1704196800 + 24 * 86400,
            balance=10100,
            cycle_days=10,
            amount=100,
            cash=78.8,
            refund=70.4175,
        )
        rows[-1] = row
        rows.append(dict(row, event="END"))
    with pytest.raises(ValueError):
        audit_lifecycle(write(tmp_path / "incomplete.csv", rows), entries, PHASES)


def test_native_report_trade_count_and_cash_reconcile_with_withdrawals(tmp_path, monkeypatch):
    from quant_factory.wave5 import owner_continuous_native as module

    report = dict(ok=True, positions_count=1, unclosed_remaining=0, positions=[dict(net_pnl_usd=110)])
    monkeypatch.setattr(module, "parse_v103_mt5_html_positions", lambda _: report)
    rows = [event("EVAL_PROFIT_DISCARDED", amount=100), event("END", balance=10010)]
    trace = write(tmp_path / "events.csv", rows)
    assert audit_html_cash(tmp_path / "report.htm", trace, 1)["passed"]
    with pytest.raises(ValueError, match="count"):
        audit_html_cash(tmp_path / "report.htm", trace, 2)
    report["positions"][0]["net_pnl_usd"] = 109
    with pytest.raises(ValueError, match="cash mismatch"):
        audit_html_cash(tmp_path / "report.htm", trace, 1)


def test_completed_lifecycle_rejects_before_registration_or_native_mutation(tmp_path, monkeypatch):
    from quant_factory.wave5 import owner_continuous_native as module

    (tmp_path / "receipt.json").write_text("{}")
    monkeypatch.setattr(module, "LIFE", tmp_path)
    monkeypatch.setattr(module, "registered", lambda: pytest.fail("must not touch completed registration"))
    with pytest.raises(ValueError, match="completed native lifecycle"):
        module.run()


@pytest.mark.parametrize("timeout", [True, 299, 1201, 900.5])
def test_tester_timeout_rejects_unregistered_extremes(tmp_path, monkeypatch, timeout):
    from quant_factory.wave5 import owner_continuous_native as module

    monkeypatch.setattr(module, "LIFE", tmp_path)
    with pytest.raises(ValueError, match="tester timeout"):
        module.run(tester_timeout_seconds=timeout)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Job Object is the native process boundary")
def test_process_run_timeout_kills_child_tree(tmp_path):
    import ctypes
    from ctypes import wintypes

    pid_path = tmp_path / "grandchild.pid"
    child = "import time; time.sleep(60)"
    parent = (
        "import subprocess,sys,time,pathlib;"
        "p=subprocess.Popen([sys.executable,'-c',%r]);"
        "pathlib.Path(%r).write_text(str(p.pid));time.sleep(60)"
    ) % (child, str(pid_path))
    with pytest.raises(ValueError, match="timed out"):
        _process_run([sys.executable, "-c", parent], tmp_path, 1.0)
    pid = int(pid_path.read_text())
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]

    def alive():
        handle = kernel.OpenProcess(0x1000, False, pid)
        if not handle:
            return False
        code = wintypes.DWORD()
        try:
            return bool(kernel.GetExitCodeProcess(handle, ctypes.byref(code))) and code.value == 259
        finally:
            kernel.CloseHandle(handle)

    for _ in range(50):
        if not alive():
            break
        time.sleep(0.1)
    else:
        pytest.fail("grandchild process survived owned job closure")
