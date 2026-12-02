import csv
import sys
import time
from types import SimpleNamespace

import numpy as np
import pytest
from quant_factory.wave5.owner_execution_qualification import compare_native, compare_recovery, extract_function
from quant_factory.wave5.owner_native_recovery import validate_sessions
from quant_factory.wave5.owner_readonly_observation import QuoteOnlySDK, same_owned_process, validate_terminal
from quant_factory.wave5.owner_tester_integration import audit_entries
from quant_factory.wave5.owner_tester_integration import tester_only_source as build_tester_source
from quant_factory.wave5.run_owner_cost_sensitivity import fixed_control


def write_rows(path, rows):
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    return path


def test_native_comparator_accepts_exact_and_rejects_missing_rows(tmp_path):
    row = dict(id=0, multiplier=1.5, allowed_pct=0.75, lots=0.71)
    path = write_rows(tmp_path / "native.csv", [row])
    assert compare_native(path, [row])["passed"]
    with pytest.raises(ValueError, match="coverage"):
        compare_native(path, [row, row])


@pytest.mark.parametrize("key,value", [("multiplier", "nan"), ("allowed_pct", "inf"), ("lots", -0.01), ("id", 1)])
def test_negative_native_mutations_fail(tmp_path, key, value):
    wanted = dict(id=0, multiplier=1.5, allowed_pct=0.75, lots=0.71)
    path = write_rows(tmp_path / "bad.csv", [dict(wanted, **{key: value})])
    with pytest.raises(ValueError):
        compare_native(path, [wanted])


def test_recovery_comparator_rejects_disconnect_released_as_safe(tmp_path):
    rows = [dict(id=i, resolution=0) for i in range(640)]
    rows[0]["resolution"] = 2
    with pytest.raises(ValueError, match="recovery mismatch"):
        compare_recovery(write_rows(tmp_path / "recovery.csv", rows))


@pytest.mark.parametrize(
    "name",
    ["order_send", "order_check", "copy_rates_range", "copy_ticks_range", "history_deals_get", "initialize", "login"],
)
def test_quote_sdk_blocks_execution_history_and_identity_mutation(name):
    with pytest.raises(ValueError, match="allowlist"):
        getattr(QuoteOnlySDK(SimpleNamespace()), name)


def test_quote_sdk_permits_current_quote_read():
    assert QuoteOnlySDK(SimpleNamespace(symbol_info_tick=lambda x: x)).symbol_info_tick("USDJPY") == "USDJPY"


def account():
    return SimpleNamespace(login=123, server="FTMO-Demo", trade_mode=0, currency="USD")


def values():
    return {"FTMO_MT5_LOGIN": "123", "FTMO_MT5_SERVER": "FTMO-Demo"}


@pytest.mark.parametrize("mutation", ["wrong_login", "wrong_server", "real", "trading_enabled", "disconnected", "none"])
def test_readonly_account_and_terminal_guards(mutation):
    a, info = account(), SimpleNamespace(connected=True, trade_allowed=False)
    if mutation == "wrong_login":
        a.login = 456
    if mutation == "wrong_server":
        a.server = "other"
    if mutation == "real":
        a.trade_mode = 2
    if mutation == "trading_enabled":
        info.trade_allowed = True
    if mutation == "disconnected":
        info.connected = False
    if mutation == "none":
        a = None
    with pytest.raises(ValueError):
        validate_terminal(a, info, values())


def test_readonly_guard_accepts_exact_disabled_demo():
    validate_terminal(account(), SimpleNamespace(connected=True, trade_allowed=False), values())


def test_native_derivative_is_tester_only_and_dryrun_inputs_remain_true():
    text, guard = build_tester_source()
    assert "if(!MQLInfoInteger(MQL_TESTER)) return INIT_FAILED;" in text
    assert "bool IsDryRunFailClosed(){ return !MQLInfoInteger(MQL_TESTER); }" in text
    assert "InpDryRunLogOnly               = true;" in text
    assert "(InpGuardDryRunLogOnly && !MQLInfoInteger(MQL_TESTER))" in guard
    assert "ownerMarginPerLot = reqMargin / lots;" in text


def test_source_extraction_rejects_unterminated_function():
    with pytest.raises(ValueError, match="unbalanced"):
        extract_function("double Test(){ if(true){ return 1; }", "double Test(")


def entry(mult):
    return dict(
        utc=1704196800,
        engine="E1_USDJPY_TOKYO",
        balance=10900,
        equity=10900,
        anchor=10900,
        capital=10000,
        base_pct=0.5,
        mult=mult,
        raw_loss=100,
        sym_headroom=3,
        factor_headroom=3,
        free_margin=10000,
        margin_perlot=1000,
        minimum=0.01,
        step=0.01,
        maximum=100,
        lots=0.81,
    )


def test_native_entry_audit_detects_stale_batch_multiplier(tmp_path):
    s = np.array([4.5, 0.1, 0, 4.5, 4.5, 0.6, 7, 0.3, 4.25, 9.5, 1, 2.25, 2.75, 2.5, 2.25, 3.0])
    path = write_rows(tmp_path / "entries.csv", [entry(4.5)])
    bad = audit_entries(path, s)
    assert not bad["passed"] and len(bad["stale_risk_multipliers"]) == 1
    assert audit_entries(write_rows(path, [entry(1.575)]), s)["passed"]


def test_fixed_controls_do_not_accidentally_include_different_wallets():
    row = dict(
        budget_m_vnd=10,
        exam_cap=2,
        initial_tickets=2,
        initial_sale_tickets=2,
        reinvest=0.4,
        recoup=False,
        timing=0,
        next_package=10000,
        profile="T3_BALANCED_EV",
    )
    assert fixed_control(row)
    assert not fixed_control(dict(row, next_package=100000))
    assert not fixed_control(dict(row, initial_sale_tickets=1))


@pytest.mark.parametrize(
    "key,value",
    [
        ("utc", 4070908800),
        ("utc", 1735689600),
        ("raw_loss", -100),
        ("raw_loss", 0),
        ("step", 0),
        ("minimum", -1),
        ("balance", 0),
        ("capital", 0),
        ("margin_perlot", 0),
        ("lots", 0),
        ("lots", -0.1),
        ("lots", 0.815),
        ("engine", "OTHER"),
        ("equity", float("nan")),
    ],
)
def test_native_trace_poison_is_rejected(tmp_path, key, value):
    s = np.array([4.5, 0.1, 0, 4.5, 4.5, 0.6, 7, 0.3, 4.25, 9.5, 1, 2.25, 2.75, 2.5, 2.25, 3.0])
    with pytest.raises(ValueError):
        audit_entries(write_rows(tmp_path / "poison.csv", [dict(entry(1.575), **{key: value})]), s)


def test_cleanup_never_matches_reused_pid_or_different_executable():
    saved = dict(ProcessId=123, ExecutablePath="D:/owned/terminal64.exe", CreationDate="first")
    assert same_owned_process(saved, dict(saved))
    assert not same_owned_process(saved, dict(saved, CreationDate="reused"))
    assert not same_owned_process(saved, dict(saved, ExecutablePath="D:/other/terminal64.exe"))
    assert not same_owned_process(saved, dict(saved, ProcessId=456))


def test_cached_cleanup_reconciles_sdk_relaunch_even_when_initialize_fails(tmp_path, monkeypatch):
    import ftmo_trial_runner
    from quant_factory.wave5 import owner_readonly_observation as observer

    monkeypatch.setattr(observer, "ROOT", tmp_path)
    monkeypatch.setattr(observer, "QUAL", tmp_path)
    monkeypatch.setattr(observer, "DEFAULT_PORTABLE_ROOT", tmp_path / ".runtime/owned-native-terminal")
    for name in ("STARTF_USESHOWWINDOW", "CREATE_NO_WINDOW", "BELOW_NORMAL_PRIORITY_CLASS"):
        monkeypatch.setattr(observer.subprocess, name, getattr(observer.subprocess, name, 0), raising=False)
    monkeypatch.setattr(observer.subprocess, "STARTUPINFO", lambda: SimpleNamespace(dwFlags=0), raising=False)
    monkeypatch.setattr(ftmo_trial_runner, "terminal_inventory", lambda: [])
    monkeypatch.setitem(sys.modules, "MetaTrader5", SimpleNamespace(initialize=lambda *a, **k: False))
    current = dict(
        ProcessId=456,
        ExecutablePath=str(tmp_path / ".runtime/owned-native-terminal/terminal64.exe"),
        CreationDate="new-instance",
        CreatedUtcMs=int(time.time() * 1000),
    )
    alive = [True]
    monkeypatch.setattr(observer, "terminal_identities", lambda: [current] if alive[0] else [])
    monkeypatch.setattr(observer.subprocess, "Popen", lambda *a, **k: SimpleNamespace(poll=lambda: 0))
    calls = []

    def stop(argv, **kwargs):
        calls.append(argv)
        alive[0] = False

    monkeypatch.setattr(observer.subprocess, "run", stop)
    with pytest.raises(ValueError, match="IPC attach failed"):
        with observer.cached_session():
            pytest.fail("failed SDK initialization must never yield a session")
    assert calls == [["taskkill", "/PID", "456", "/T", "/F"]]


def sessions():
    periods = [dict(weekday=d, from_server_seconds=3600, to_server_seconds=86400) for d in range(1, 6)]
    return dict(
        symbols={
            s: dict(
                margin_buy_ok=True,
                margin_sell_ok=True,
                margin_buy_1lot_usd=1000.0,
                margin_sell_1lot_usd=1000.0,
                sessions_quote=periods,
                sessions_trade=periods,
            )
            for s in ("USDJPY", "GBPUSD", "EURJPY", "US100.cash")
        }
    )


@pytest.mark.parametrize("mutation", ["missing_symbol", "margin_failed", "zero_margin", "nan_margin", "no_sessions"])
def test_native_sessions_and_margin_reject_incomplete_evidence(mutation):
    value = sessions()
    row = value["symbols"]["USDJPY"]
    if mutation == "missing_symbol":
        del value["symbols"]["EURJPY"]
    if mutation == "margin_failed":
        row["margin_buy_ok"] = False
    if mutation == "zero_margin":
        row["margin_sell_1lot_usd"] = 0
    if mutation == "nan_margin":
        row["margin_sell_1lot_usd"] = float("nan")
    if mutation == "no_sessions":
        row["sessions_trade"] = []
    with pytest.raises(ValueError):
        validate_sessions(value)


def test_native_sessions_do_not_certify_historical_holidays():
    assert validate_sessions(sessions()) == dict(
        weekly_sessions_and_current_margin_observed=True, historical_holidays_certified=False
    )


def test_completed_restart_attempt_rejects_before_any_probe_rewrite(tmp_path, monkeypatch):
    from quant_factory.wave5 import owner_native_recovery as probe

    folder = tmp_path / "native-restart-05"
    folder.mkdir()
    (folder / "receipt.json").write_text('{}')
    monkeypatch.setattr(probe, "QUAL", tmp_path)
    monkeypatch.setattr(probe, "build", lambda: pytest.fail('completed attempt must not be rewritten'))
    with pytest.raises(ValueError, match='already complete'):
        probe.run()
