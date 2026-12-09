import csv
from datetime import UTC

import pytest
from quant_factory.wave5 import owner_native_delay as delay
from quant_factory.wave5.owner_fill_evidence import validate_rows


def fill(leg="ENTRY"):
    return dict(
        account_login="123",
        server="FTMO-Demo",
        trade_seq="1",
        position_id="101",
        order_id="102" if leg == "ENTRY" else "104",
        deal_id="103" if leg == "ENTRY" else "105",
        utc_ts="1795608000",
        utc_iso="2026-11-25T12:00:00+00:00",
        retcode="10009",
        dry_run="false",
        symbol="USDJPY",
        leg=leg,
        side="BUY" if leg == "ENTRY" else "SELL",
        position_side="BUY",
        exit_reason="MANUAL",
        session="LONDON",
        latency_ms="500",
        pre_bid="150",
        pre_ask="150.01",
        fill_price="150.01",
        expected_price="150.01",
        volume=".01",
        commission_usd="-.03",
        swap_usd="0",
        pnl_usd="0",
        adverse_slip_pts="0",
        adverse_slip_bps="0",
    )


def test_fill_pairs_require_explicit_identity_and_two_real_legs():
    assert len(validate_rows([fill(), fill("EXIT")], 123, "FTMO-Demo")) == 1


def test_fill_audit_totals_include_every_symbol(tmp_path, monkeypatch):
    from quant_factory.wave5 import owner_fill_evidence as evidence

    rows = [fill(), fill("EXIT")]
    rows += [dict(fill(leg), symbol="GBPUSD", pnl_usd="2") for leg in ("ENTRY", "EXIT")]
    source = tmp_path / "source.csv"
    source.write_text("fixture")
    monkeypatch.setattr(evidence, "OUT", tmp_path)
    monkeypatch.setattr(evidence, "sources", lambda: (source, rows, {1: {}, 2: {}}, {}))
    receipt = evidence.audit()
    assert receipt["gross_after_spread_deal_profit_usd"] == 4
    assert receipt["net_after_commission_and_swap_usd"] == pytest.approx(3.88)


@pytest.mark.parametrize(
    "key,value",
    [
        ("dry_run", ""),
        ("dry_run", "true"),
        ("dry_run", "False-ish"),
        ("account_login", "456"),
        ("server", "Other"),
        ("latency_ms", "nan"),
        ("latency_ms", "-1"),
        ("volume", "0"),
        ("pre_bid", "151"),
        ("retcode", "10012"),
        ("utc_ts", "4070908800"),
    ],
)
def test_fill_poison_rejected(key, value):
    rows = [dict(fill(), **{key: value}), fill("EXIT")]
    with pytest.raises(ValueError):
        validate_rows(rows, 123, "FTMO-Demo")


def test_duplicate_and_unpaired_fill_rows_rejected():
    for rows in ([fill()], [fill(), fill()], [fill(), dict(fill("EXIT"), deal_id="103")]):
        with pytest.raises(ValueError):
            validate_rows(rows, 123, "FTMO-Demo")


def trace():
    return dict(
        decision_utc="1728295200",
        symbol="USDJPY",
        engine="E1_USDJPY_TOKYO",
        side="BUY",
        risk_compute_us="10",
        native_send_us="500",
        retcode="10009",
        lots=".01",
        signal_price="150",
        fill_price="150.01",
        decision_tick_msc="1728295200000",
        last_tick_msc="1728295200500",
        pre_send_tick_msc="1728295200000",
    )


def write(path, row):
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(row))
        writer.writeheader()
        writer.writerow(row)
    return path


def test_delay_trace_keeps_units_separate(tmp_path):
    data = delay.summarize_trace(write(tmp_path / "trace.csv", trace()))
    assert set(data["executed_price_adverse_delta_by_symbol"]) == {"USDJPY"}


@pytest.mark.parametrize(
    "key,value",
    [
        ("engine", "UNKNOWN"),
        ("decision_utc", "1735689600"),
        ("last_tick_msc", "1735689600000"),
        ("pre_send_tick_msc", "1728295200600"),
        ("retcode", "10009.0"),
        ("risk_compute_us", "nan"),
        ("lots", "0"),
    ],
)
def test_delay_poison_trace_rejected(tmp_path, key, value):
    with pytest.raises(ValueError):
        delay.summarize_trace(write(tmp_path / "trace.csv", dict(trace(), **{key: value})))


def test_delay_attempt_refuses_rewrite_before_generating_probe(tmp_path, monkeypatch):
    (tmp_path / "protocol.json").write_text("{}")
    source = tmp_path / "OwnerDelayTesterOnly.mq5"
    source.write_text("frozen-source")
    monkeypatch.setattr(delay, "OUT", tmp_path)
    with pytest.raises(ValueError, match="already exists"):
        delay.build()
    assert source.read_text() == "frozen-source"


def test_calibration_slippage_and_position_side_mutations_rejected():
    for key, value in [("adverse_slip_bps", "1"), ("adverse_slip_pts", "5"), ("position_side", "SELL")]:
        with pytest.raises(ValueError):
            validate_rows([dict(fill(), **{key: value}), fill("EXIT")], 123, "FTMO-Demo")


@pytest.mark.parametrize(
    "key,value",
    [
        ("signal_price", "0"),
        ("fill_price", "0"),
        ("retcode", "-1"),
        ("decision_utc", "1727776800.5"),
        ("last_tick_msc", "1727776800500.5"),
    ],
)
def test_delay_success_poison_rejected(tmp_path, key, value):
    with pytest.raises(ValueError):
        delay.summarize_trace(write(tmp_path / "success-poison.csv", dict(trace(), **{key: value})))


def test_native_deals_without_namedtuple_replace_preserve_clock_and_cash():
    from datetime import datetime
    from unittest.mock import Mock

    import ftmo_connection

    class NativeDeal:
        time = 1794916800 + 7200

        def _asdict(self):
            return dict(time=self.time, ticket=123, profit=5.0, commission=-0.03, swap=0.0, fee=0.0)

    sdk = Mock()
    sdk.history_deals_get.return_value = [NativeDeal()]
    clock = ftmo_connection.ClockSDK(sdk, "FTMO-Demo")
    first = datetime.fromtimestamp(1794916800, UTC)
    last = datetime.fromtimestamp(1794916801, UTC)
    rows = clock.history_deals_get(first, last)
    assert len(rows) == 1 and rows[0].time == 1794916800
    assert rows[0].profit == 5 and rows[0].commission == -0.03 and rows[0].ticket == 123
    sdk.history_deals_get.return_value = None
    assert clock.history_deals_get(first, last) is None
