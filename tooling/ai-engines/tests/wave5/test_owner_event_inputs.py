import pytest
from quant_factory.wave5.owner_event_inputs import raw_loss_and_friction, weekday_calendar


def test_jpy_stop_conversion_cannot_turn_positive_friction_negative():
    raw, cost = raw_loss_and_friction(
        {"initial_risk_usd": 1200.0, "stop_risk_with_cost_usd": 1190.0, "friction_R": 0.02}
    )
    assert raw == 1200.0 and cost == 24.0


def test_cross_currency_loss_uses_producer_quote_conversion():
    raw, cost = raw_loss_and_friction(
        {
            "asset": "EURJPY",
            "entry_price": 150.0,
            "sl_price": 151.0,
            "entry_conv_rate": 0.009,
            "stop_risk_with_cost_usd": 914.0,
        }
    )
    assert raw == pytest.approx(900.0) and cost == pytest.approx(14.0)


def test_unknown_stop_is_not_replaced_with_arbitrary_cost_fraction():
    with pytest.raises(ValueError, match="unavailable"):
        raw_loss_and_friction({"asset": "USDJPY", "stop_risk_with_cost_usd": 100})


@pytest.mark.parametrize("raw", [float("nan"), float("inf"), 0.0, -1.0])
def test_bad_source_loss_rejected(raw):
    with pytest.raises(ValueError):
        raw_loss_and_friction({"initial_risk_usd": raw, "friction_R": 0.02})


def test_calendar_does_not_erase_no_signal_weekdays_or_open_holdout():
    days = weekday_calendar()
    assert len(days) == 1827 and days[0] == "2018-01-01" and days[-1] == "2024-12-31"
    assert "2024-12-25" in days and not any(x >= "2025-01-01" for x in days)
