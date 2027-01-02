"""Synthetic behavioral checks for opt-in independent lifecycle replay."""

import json
from dataclasses import replace
from datetime import UTC, datetime

import numpy as np
import pytest
from quant_factory.wave4 import same_feed_mt5_parity as sfp
from quant_factory.wave5.owner_same_feed_lifecycle import (
    PHASE_INPUT_FIELDS,
    OneTicketLifecycle,
    _verify_native_binding,
    _verify_raw_preset_binding,
    phase_config,
    read_native_admissions,
    read_native_observability,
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
    report_resolution = reconcile_admissions(
        [values],
        [
            {
                **values,
                "balance": values["balance"] + 0.01,
                "equity": values["equity"] + 0.01,
                "anchor": values["anchor"] + 0.01,
                "margin_perlot": values["margin_perlot"] + 0.2,
                "free_margin": values["free_margin"] + 200.0,
                "mult": values["mult"] + 0.00001,
            }
        ],
    )
    check(
        report_resolution["verdict"] == "PASS"
        and report_resolution["decision_equivalent_count"] == 1,
        "Report-resolution and nonbinding margin drift must remain decision-equivalent",
    )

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

    duplicated = tmp_path / "OwnerQualificationEntriesDuplicate.csv"
    duplicate_header = [*header, "lots"]
    duplicate_values = [
        str("E1_USDJPY_TOKYO" if key == "engine" else values[key])
        for key in ("utc", "phase", "engine", *(header[3:]))
    ]
    duplicated.write_text(
        ",".join(duplicate_header) + "\n" + ",".join([*duplicate_values, "999"]) + "\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="columns drifted"):
        read_native_admissions(duplicated)

    for field, poison in (
        ("base_pct", float("nan")),
        ("phase", False),
        ("utc", values["utc"] + 0.9),
    ):
        with pytest.raises(ValueError):
            reconcile_admissions([{**values, field: poison}], [{**values}])

    empty = reconcile_admissions([], [])
    check(empty["verdict"] == "MISMATCH", "Empty admission evidence must not pass parity")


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
    rec = reconcile([p], dict(positions=[dict(p)], unclosed_remaining=0), [], [])
    check(
        not rec["admission_gate_enabled"] and rec["admission_reconciliation"]["verdict"] == "MISSING",
        "Omitted admission evidence must be explicit",
    )
    check(rec["verdict"] == "MISMATCH", "Omitted admission evidence must fail parity")


def test_reconciliation_accepts_native_cent_and_initial_bar_resolution():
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
    native = dict(positions=[{**p, "net_pnl_usd": 67.99}], unclosed_remaining=0)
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
    py_event = {"utc": 1704146700, "event": "PHASE_STARTED", "phase": 0, "amount": 0, "cash": 0, "refund": 0}
    native_event = {"utc": "1704146400", "event": "PHASE_STARTED", "phase": "0", "amount": "0", "cash": "0", "refund": "0"}
    rec = reconcile(
        [p],
        native,
        [py_event],
        [native_event],
        python_admissions=[admission],
        native_admissions=[admission],
    )
    check(
        rec["verdict"] == "PASS"
        and rec["mismatched_trade_count"] == 0
        and not rec["lifecycle_event_differences"],
        "One-cent native report resolution and first-bar start must pass",
    )
    unclosed = reconcile(
        [p],
        dict(positions=[dict(p, net_pnl_usd=67.99)], unclosed_remaining=1),
        [py_event],
        [native_event],
        python_admissions=[admission],
        native_admissions=[admission],
    )
    check(unclosed["verdict"] == "MISMATCH", "A residual native open position must block parity")
    shifted = reconcile(
        [p],
        native,
        [py_event],
        [{**native_event, "utc": "1704146399"}],
        python_admissions=[admission],
        native_admissions=[admission],
    )
    check(shifted["verdict"] == "MISMATCH", "A non-equivalent initial timestamp must fail")
    beyond_cent = reconcile(
        [p],
        dict(positions=[{**p, "net_pnl_usd": 67.98}], unclosed_remaining=0),
        [py_event],
        [native_event],
        python_admissions=[admission],
        native_admissions=[admission],
    )
    check(beyond_cent["verdict"] == "MISMATCH", "A trade beyond native cent resolution must fail")


def test_native_observability_rejects_schema_and_coverage_drift(tmp_path):
    timing = tmp_path / "timing.csv"
    deals = tmp_path / "deals.csv"
    timing_columns = [
        "signal_utc","process_utc","server_utc","tick_time","tick_msc","phase",
        "engine","symbol","bid","ask","usdjpy_bid","usdjpy_ask","usdjpy_tick_loss",
    ]
    deal_columns = [
        "utc","deal_msc","phase","position_id","entry_deal","deal","magic","symbol",
        "entry_type","entry_price","exit_price","volume","quote_pnl","profit","commission",
        "implied_rate","symbol_bid","symbol_ask","symbol_tick_loss","usdjpy_bid",
        "usdjpy_ask","usdjpy_tick_loss","server_now","timer_utc",
    ]
    timing_row = [
        "1704166120","1704166120","1704173320","1704173320","1704173320000","0",
        "E1_USDJPY_TOKYO","USDJPY","145","145.002","145","145.002","0.68965517",
    ]
    deal_row = [
        "1704218400","1704218400000","0","1","1","2","20261122","USDJPY","0",
        "145","145.1","0.1","1","1","-0.5","145","145","145.002","1","145","145.002","0.68965517",
        "1704218400","1704211200",
    ]
    timing.write_text(",".join(timing_columns) + "\n" + ",".join(timing_row) + "\n", encoding="utf-8")
    deals.write_text(",".join(deal_columns) + "\n" + ",".join(deal_row) + "\n", encoding="utf-8")
    admission = {
        "utc": 1704166120,
        "phase": 0,
        "engine_id": "E1_USDJPY_TOKYO",
    }
    position = {
        "position_id": "1",
        "symbol": "USDJPY",
        "magic": 20261122,
        "side": "BUY",
        "entry_price": 145.0,
        "exit_price": 145.1,
        "lots": 0.1,
        "gross_pnl_usd": 1.0,
        "commission_usd": -1.0,
        "exit_utc_ts": 1704211200,
    }
    check(
        len(read_native_observability(timing, deals, 1, [admission], [position])["deals"]) == 1,
        "Valid trace must load",
    )
    with pytest.raises(ValueError, match="admission identity"):
        read_native_observability(
            timing,
            deals,
            1,
            [{**admission, "engine_id": "E2_USDJPY_EXP80"}],
            [position],
        )
    with pytest.raises(ValueError, match="position identity"):
        read_native_observability(
            timing,
            deals,
            1,
            [admission],
            [{**position, "position_id": "2"}],
        )
    with pytest.raises(ValueError, match="coverage"):
        read_native_observability(timing, deals, 2, [admission], [position])
    timing.write_text(",".join(timing_columns[:-1]) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="columns"):
        read_native_observability(timing, deals, 1, [admission], [position])


def test_native_binding_rejects_effective_preset_mutation(tmp_path):
    profile = "T3_BALANCED_EV"
    folder = tmp_path / "native" / profile
    includes = folder / "Include"
    presets = tmp_path / "presets"
    includes.mkdir(parents=True)
    presets.mkdir()
    paths = {
        "protocol_sha256": folder.parent / "protocol.json",
        "tester_ea_sha256": folder / "OwnerLifecycle.mq5",
        "guard_sha256": includes / "Naqex_PropGuard.mqh",
        "preset_sha256": presets / f"{profile}_P1_RESEARCH_ONLY.set",
        "ini_sha256": folder / "tester.ini",
        "signal_include_sha256": includes / "Naqex_Signals_7E.mqh",
    }
    for path in paths.values():
        path.write_text("InpGuardEnableRedNews=false\nInpHardTotalOpenCeilingPct=3\n", encoding="utf-8")
    registration = {key: sfp.sha256_file(path) for key, path in paths.items()}
    (folder / "run-registration.json").write_text(json.dumps(registration), encoding="utf-8")
    lifecycle = folder / "OwnerLifecycle.csv"
    admissions = folder / "OwnerQualificationEntries.csv"
    report = folder / "native_completed_actual.htm"
    lifecycle.write_text("lifecycle", encoding="utf-8")
    admissions.write_text("admissions", encoding="utf-8")
    report.write_text("report", encoding="utf-8")
    timing = folder / "OwnerAdmissionTiming.csv"
    deals = folder / "OwnerDealTrace.csv"
    timing.write_text("timing", encoding="utf-8")
    deals.write_text("deals", encoding="utf-8")
    result = {
        "profile": profile,
        "native_completed": True,
        "audit": {"passed": True},
        "raw_trace_sha256": sfp.sha256_file(lifecycle),
        "raw_entry_sha256": sfp.sha256_file(admissions),
        "admission_timing_sha256": sfp.sha256_file(timing),
        "deal_trace_sha256": sfp.sha256_file(deals),
    }
    (folder / "result.json").write_text(json.dumps(result), encoding="utf-8")
    delivery = {
        "passed": True,
        "native_not_replayed": True,
        "rows": [
            {
                "profile": profile,
                "correct_report": f"{profile}/native_completed_actual.htm",
                "correct_report_sha256": sfp.sha256_file(report),
            }
        ],
    }
    (folder.parent / "delivery-audit.json").write_text(json.dumps(delivery), encoding="utf-8")

    preset, _, loaded, outputs = _verify_native_binding(folder, presets, profile)
    check(
        preset == paths["preset_sha256"]
        and loaded == registration
        and outputs["result"] == result
        and outputs["delivery_row"] == delivery["rows"][0],
        "Exact native binding must load",
    )

    report.write_text("replaced-report", encoding="utf-8")
    with pytest.raises(ValueError, match="corrected report binding"):
        _verify_native_binding(folder, presets, profile)
    report.write_text("report", encoding="utf-8")

    missing_trace_receipt = dict(result)
    missing_trace_receipt.pop("admission_timing_sha256")
    (folder / "result.json").write_text(json.dumps(missing_trace_receipt), encoding="utf-8")
    with pytest.raises(ValueError, match="admission_timing_sha256"):
        _verify_native_binding(folder, presets, profile)
    (folder / "result.json").write_text(json.dumps(result), encoding="utf-8")

    preset.write_text(preset.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="preset_sha256"):
        _verify_native_binding(folder, presets, profile)


def test_raw_preset_binding_rejects_unmodeled_input_mutation(tmp_path, configs):
    expected = configs[0]
    values = {
        input_name: str(getattr(expected, field))
        for field, input_name in PHASE_INPUT_FIELDS.items()
    }
    values.update(
        {
            "InpGuardMaxDailyLossPct": str(expected.kill_daily_dd_pct),
            "InpGuardMaxSymbolRiskPct": str(expected.max_symbol_risk_pct),
            "InpContractSku": "source-metadata",
            "InpMaxSlippagePointsFx": "20",
        }
    )
    declared = tmp_path / "declared.set"
    effective = tmp_path / "effective.set"
    declared.write_text("\n".join(f"{key}={value}" for key, value in values.items()), encoding="utf-8")
    effective.write_text(declared.read_text(encoding="utf-8"), encoding="utf-8")
    _verify_raw_preset_binding(declared, effective, expected)

    effective.write_text(
        effective.read_text(encoding="utf-8").replace(
            "InpMaxSlippagePointsFx=20",
            "InpMaxSlippagePointsFx=21",
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="InpMaxSlippagePointsFx"):
        _verify_raw_preset_binding(declared, effective, expected)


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
