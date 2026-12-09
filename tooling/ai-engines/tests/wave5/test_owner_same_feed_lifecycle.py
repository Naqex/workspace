"""Synthetic behavioral checks for opt-in independent lifecycle replay."""

from dataclasses import replace
from datetime import UTC, datetime

import numpy as np
import pytest
from quant_factory.wave4 import same_feed_mt5_parity as sfp
from quant_factory.wave5.owner_same_feed_lifecycle import (
    OneTicketLifecycle,
    phase_config,
    read_native_admissions,
    reconcile,
    reconcile_admissions,
)


def check(condition, message):
    if not condition:
        raise AssertionError(message)


@pytest.fixture
def configs(tmp_path):
    preset = tmp_path / "test.set"
    preset.write_text("InpGuardEnableRedNews=false\nInpHardTotalOpenCeilingPct=3\n")
    base = sfp.load_v103_preset(preset)
    rows = [
        [4.5, 0.1, 0, 4.5, 4.5, 0.6, 7, 0.3, 4.25, 9.5, 1, 2.25, 2.75, 2.5, 2.25, 3],
        [3.5, 0.05, 0, 3.5, 4.5, 0.6, 7, 0.3, 4, 9.5, 1, 2.25, 2.75, 2.5, 2.25, 3],
        [1, 0, 0, 1, 3.5, 0.65, 6, 0.4, 2.5, 8, 0, 1, 1.5, 1.25, 1, 2],
    ]
    return [phase_config(base, row) for row in rows]


def state(day=2024002, balance=10000.0, positions=0, equity=None):
    return dict(
        utc=1704166120,
        server_ts=1704173320,
        reset_day=day,
        balance=balance,
        equity=balance if equity is None else equity,
        anchor=10000.0,
        anchor_equity=10000.0,
        positions=positions,
        entry={"engine_id": "E1"},
    )


def test_phase_flat_four_distinct_days_then_next_reset_handoff(configs):
    ctl = OneTicketLifecycle(configs)
    for d in range(2, 6):
        ctl("before", state(2024000 + d))
        ctl("entry", state(2024000 + d, positions=1))
        ctl("entry", state(2024000 + d, positions=2))
    check(ctl.traded_days == 4, "Multiple entries same day count once")
    check("balance" not in ctl("after", state(2024005, 11050, 1)), "Open positions block phase pass")
    action = ctl("after", state(2024005, 11050))
    check(action["balance"] == 10000 and ctl.pending == 1, "Discard all evaluation excess")
    check(ctl("before", state(2024005, 10000))["block"], "No entries on pass day")
    action = ctl("before", state(2024006, 10000))
    check(ctl.phase == 1 and action["config"] == configs[1] and ctl.traded_days == 0, "Handoff resets phase accounting")
    check(action["anchor"] == 10000 and not action["auto_kill_active"], "Fresh anchor and kill state")


def test_weekdays_zero_signal_days_payout_gross_anchor_and_refund_once(configs):
    ctl = OneTicketLifecycle(configs)
    ctl.phase = 2
    ctl("before", state(2024005))  # Friday Jan5
    ctl("after", state(2024008, 10100, 1))  # Monday, one business day
    check(ctl.funded_days == 1, "Weekend excluded, zero-entry weekdays counted")
    ctl("after", state(2024019, 10100, 1))
    check(ctl.funded_days == 10 and ctl.rewards == 0, "Open position defers payout")
    action = ctl("after", state(2024019, 10100))
    check(action["balance"] == 10000 and action["anchor"] == 9900, "Gross withdrawal and same-day anchor shift")
    check(abs(ctl.rewards - 78.8) < 1e-9 and abs(ctl.refund - 70.4175) < 1e-9, "80% less 1.5%, one fee refund")
    ctl("after", state(2024033, 10100))
    check(abs(ctl.rewards - 157.6) < 1e-9 and abs(ctl.refund - 70.4175) < 1e-9, "Refund never repeats")


def test_negative_cycle_no_withdrawal_and_static_retirement(configs):
    ctl = OneTicketLifecycle(configs)
    ctl.phase = 2
    ctl("before", state(2024005))
    action = ctl("after", state(2024019, 9900))
    check("balance" not in action and ctl.funded_days == 0 and ctl.rewards == 0, "Negative cycle remains in balance")
    action = ctl("before", state(2024020, 9200, 1, equity=9200))
    check(action["stop"] and action["close_reason"] == "OWNER_LIFECYCLE_RETIRE", "Static threshold retires ticket")
    check(ctl.retired, "No retry or top-up")


def tiny_bundle():
    times = np.array([int(datetime(2024, 1, 2, h, tzinfo=UTC).timestamp()) for h in (2, 5, 18)], dtype=np.int64)
    bundle = {}
    for sym in sfp.PORT_7E_SYMBOLS:
        v = 145.0 if "JPY" in sym else 17000.0 if ".cash" in sym else 1.25
        opens = np.array([v, v + 0.02, v + 0.04]) if sym == "USDJPY" else np.full(3, v)
        bundle[sym] = dict(
            symbol=sym,
            ts_server_raw=times,
            ts_utc=times - 7200,
            open=opens,
            high=opens + 0.01,
            low=opens - 0.01,
            close=opens,
            spread_pts=np.full(3, 4),
            holdout_rows_analysed=0,
        )
    return bundle


def test_simulator_default_unchanged_by_noop_and_hook_sees_independent_entry(configs):
    bundle = tiny_bundle()
    cfg = replace(configs[0], enable_red_news=False)
    baseline = sfp.simulate_v103_same_feed_m1(bundle, cfg, [], to_date="2024.01.03")
    entries = []

    def hook(event, s):
        if event == "entry":
            entries.append(s["entry"])
        return None

    opt = sfp.simulate_v103_same_feed_m1(bundle, cfg, [], to_date="2024.01.03", lifecycle_hook=hook)
    for p in opt["positions"]:
        p.pop("lifecycle_phase")
    check(baseline == opt and len(entries) > 0, "Opt-in noop preserves all prior output and independent entries")


def test_reconciliation_retains_count_price_lot_and_event_mismatches():
    p = dict(
        position_id="1",
        engine_id="E1",
        symbol="USDJPY",
        side="BUY",
        entry_server_time="2024.01.02 05:00:00",
        exit_server_time="2024.01.02 16:00:00",
        entry_price=145.0,
        exit_price=146.0,
        sl_price=144.0,
        lots=0.1,
        net_pnl_usd=68.0,
        commission_usd=-0.5,
        swap_usd=0.0,
    )
    native = dict(positions=[{**p, "lots": 0.11}], unclosed_remaining=0)
    rec = reconcile([p], native, [], [])
    check(rec["verdict"] == "MISMATCH" and rec["mismatched_trade_count"] == 1, "Lot mismatch must never pass")
    rec = reconcile([p], dict(positions=[], unclosed_remaining=0), [], [])
    check(rec["unmatched_python"] == [p] and rec["verdict"] == "MISMATCH", "Missing native entry retained")


def test_admission_trace_reconciles_identity_and_exact_sizing_inputs(tmp_path):
    values = {
        "utc": 1704178800,
        "phase": 0,
        "engine_id": "E1_USDJPY_TOKYO",
        "balance": 10000.0,
        "equity": 10000.0,
        "anchor": 10000.0,
        "capital": 10000.0,
        "base_pct": 0.16,
        "mult": 4.5,
        "raw_loss": 200.0,
        "sym_headroom": 1.75,
        "factor_headroom": 2.0,
        "free_margin": 10000.0,
        "margin_perlot": 1000.0,
        "minimum": 0.01,
        "step": 0.01,
        "maximum": 50.0,
        "lots": 0.34,
    }
    exact = reconcile_admissions([values], [{**values}])
    check(exact["verdict"] == "PASS" and exact["exact_count"] == 1, "Exact decision trace must pass")

    changed = reconcile_admissions([values], [{**values, "base_pct": 0.1606}])
    check(changed["verdict"] == "MISMATCH", "Base-risk drift must fail admission parity")
    check(changed["field_mismatches"] == {"base_pct": 1}, "Drift must identify the owning input")

    shifted = reconcile_admissions([values], [{**values, "utc": values["utc"] + 20}])
    check(
        shifted["verdict"] == "MISMATCH"
        and len(shifted["unmatched_python"]) == 1
        and len(shifted["unmatched_native"]) == 1,
        "Tick identity drift must not be hidden as a fill difference",
    )

    trace = tmp_path / "OwnerQualificationEntries.csv"
    header = ["utc", "phase", "engine", *(k for k in values if k not in ("utc", "phase", "engine_id"))]
    trace.write_text(
        ",".join(header)
        + "\n"
        + ",".join(
            str("E1_USDJPY_TOKYO" if key == "engine" else values[key])
            for key in ("utc", "phase", "engine", *(header[3:]))
        )
        + "\n",
        encoding="utf-8",
    )
    loaded = read_native_admissions(trace)
    check(loaded == [values], "Native admission CSV must preserve the exact decision identity")

    for field, poison in (("utc", 1735689600), ("base_pct", "nan"), ("lots", 0), ("step", 0)):
        poisoned_values = {**values, field: poison}
        trace.write_text(
            ",".join(header)
            + "\n"
            + ",".join(
                str(
                    "E1_USDJPY_TOKYO"
                    if key == "engine"
                    else poisoned_values[key]
                )
                for key in ("utc", "phase", "engine", *(header[3:]))
            )
            + "\n",
            encoding="utf-8",
        )
        with pytest.raises(ValueError):
            read_native_admissions(trace)


def test_reconciliation_admission_gate_cannot_be_bypassed():
    p = dict(
        position_id="1",
        engine_id="E1_USDJPY_TOKYO",
        symbol="USDJPY",
        side="BUY",
        entry_server_time="2024.01.02 05:00:00",
        exit_server_time="2024.01.02 16:00:00",
        entry_price=145.0,
        exit_price=146.0,
        sl_price=144.0,
        lots=0.1,
        net_pnl_usd=68.0,
        commission_usd=-0.5,
        swap_usd=0.0,
    )
    admission = {
        "utc": 1704178800,
        "phase": 0,
        "engine_id": "E1_USDJPY_TOKYO",
        "balance": 10000.0,
        "equity": 10000.0,
        "anchor": 10000.0,
        "capital": 10000.0,
        "base_pct": 0.16,
        "mult": 4.5,
        "raw_loss": 200.0,
        "sym_headroom": 1.75,
        "factor_headroom": 2.0,
        "free_margin": 10000.0,
        "margin_perlot": 1000.0,
        "minimum": 0.01,
        "step": 0.01,
        "maximum": 50.0,
        "lots": 0.1,
    }
    rec = reconcile(
        [p],
        dict(positions=[dict(p)], unclosed_remaining=0),
        [],
        [],
        python_admissions=[admission],
        native_admissions=[],
    )
    check(rec["admission_gate_enabled"] and rec["verdict"] == "MISMATCH", "Missing native decision must fail")


@pytest.mark.parametrize(
    "action",
    [
        True,
        [],
        {"balance": True},
        {"balance": float("nan")},
        {"anchor": float("inf")},
        {"anchor_equity": "10000"},
        {"phase": 1.5},
        {"phase": True},
        {"phase": -1},
        {"stop": 1},
        {"block": "false"},
        {"config": {}},
        {"close_reason": ""},
        {"unknown": 1},
    ],
)
def test_invalid_hook_actions_fail_before_account_update(configs, action):
    with pytest.raises((ValueError, TypeError)):
        sfp.simulate_v103_same_feed_m1(
            tiny_bundle(), configs[0], [], to_date="2024.01.03", lifecycle_hook=lambda event, state: action
        )


@pytest.mark.parametrize(
    "field,value",
    [
        ("base_phase_mult", float("nan")),
        ("initial_balance_usd", 0),
        ("leverage", False),
        ("sizing_mode", 1.5),
        ("enable_red_news", 1),
    ],
)
def test_invalid_hook_config_fail_closed(configs, field, value):
    with pytest.raises((ValueError, TypeError)):
        sfp._validate_lifecycle_action({"config": replace(configs[0], **{field: value})})


@pytest.mark.parametrize(
    "parameters",
    [
        {"fee": float("nan")},
        {"fee": float("inf")},
        {"fee": True},
        {"fee": 0},
        {"minimum_days": 0},
        {"minimum_days": True},
        {"cycle_days": 1.5},
        {"cycle_days": -1},
    ],
)
def test_invalid_lifecycle_constructor_rejected(configs, parameters):
    with pytest.raises((ValueError, TypeError)):
        OneTicketLifecycle(configs, **parameters)


def test_callback_cannot_mutate_live_account_state(configs):
    def mutate(event, state):
        state["balance"] = 1e9

    with pytest.raises(TypeError):
        sfp.simulate_v103_same_feed_m1(tiny_bundle(), configs[0], [], to_date="2024.01.03", lifecycle_hook=mutate)
    cfg = replace(configs[0], enable_red_news=False)
    baseline = sfp.simulate_v103_same_feed_m1(tiny_bundle(), cfg, [], to_date="2024.01.03")

    def mutate_entry(event, state):
        if event == "entry":
            state["entry"]["entry_price"] = 1e9
        return None

    result = sfp.simulate_v103_same_feed_m1(tiny_bundle(), cfg, [], to_date="2024.01.03", lifecycle_hook=mutate_entry)
    for position in result["positions"]:
        position.pop("lifecycle_phase")
    check(result == baseline, "Copied entry payload cannot change simulator positions")
