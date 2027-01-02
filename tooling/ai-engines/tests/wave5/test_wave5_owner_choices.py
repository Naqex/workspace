import json
from decimal import Decimal
from pathlib import Path

import pytest
from quant_factory.wave5 import build_wave5_owner_choices as choices


@pytest.mark.local_cache
def test_original_outcomes_prices_and_basket_scope() -> None:
    result = choices.build_analysis()
    assert len(result["singles"]) == 48
    assert len(result["fleets"]) == len({row["id"] for row in result["fleets"]}) == 972
    assert result["scope"]["sale_fleet"] == result["scope"]["mixed_speed_fleet"] == "not measured"
    packages = {row["capital_usd"]: row["prices"] for row in result["packages"]}
    assert packages[100000]["regular"]["total_usd"] == 613.31
    assert packages[100000]["sale"]["total_usd"] == 490.65
    assert packages[10000]["sale"]["total_vnd"] == 1814373
    assert packages[200000]["regular"]["cost_per_100k_usd"] == packages[100000]["regular"]["cost_per_100k_usd"]
    basket = next(row for row in result["baskets"] if row["budget_m_vnd"] == 10 and row["price"] == "sale")
    assert basket["top"][0]["label"] == "1 × 10K + 1 × 50K"
    assert basket["top"][0]["capital_usd"] == 60000
    assert basket["top"][0]["fee_usd"] == 383.89
    for group in result["baskets"]:
        for row in group["top"]:
            assert row["tickets"] <= 12
            assert row["capital_usd"] <= 400000
            assert Decimal(row["exact_fee_usd"]) * Decimal(str(result["fx"])) <= group["budget_m_vnd"] * 1000000


@pytest.mark.local_cache
def test_sale_interval_accounts_for_reduced_refunds() -> None:
    result = choices.build_analysis()
    balanced = next(
        row
        for row in result["singles"]
        if row["capital_usd"] == 100000 and row["cost_mult"] == 1 and row["schedule"] == "T3_BALANCED_EV"
    )
    # Paying less saves money initially, but refunding the reduced fee offsets part of that saving.
    delta = Decimal("598.35") - Decimal("478.68")
    baseline = Decimal("7316.54")
    expected_low = baseline - Decimal("0.005") + delta * (Decimal("1.025") - Decimal("0.73845"))
    expected_high = baseline + Decimal("0.005") + delta * Decimal("1.025")
    assert Decimal(str(balanced["sale_ev_usd_low"])) <= expected_low
    assert Decimal(str(balanced["sale_ev_usd_high"])) >= expected_high
    assert balanced["sale_ev_usd_high"] - balanced["ev_usd"] > 120
    assert balanced["sale_ev_usd_low"] - balanced["ev_usd"] < 35


@pytest.mark.local_cache
def test_modified_fee_catalog_is_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    real_catalog = choices.AI_ENGINES / "configs/ssot/firms_catalog.json"
    catalog = json.loads(real_catalog.read_bytes())
    catalog["contracts"]["ftmo_standard_100k"]["fee_promo_usd"] = 1.0
    target = tmp_path / "configs/ssot/firms_catalog.json"
    target.parent.mkdir(parents=True)
    target.write_text(json.dumps(catalog), encoding="utf-8")
    monkeypatch.setattr(choices, "AI_ENGINES", tmp_path)
    with pytest.raises(ValueError, match="Frozen firms catalog digest mismatch"):
        choices.build_analysis()
