import numpy as np
import pytest
from quant_factory.wave5.owner_wallet_review_report import pocket_income, validate_cash_ledger


def test_reward_only_does_not_hide_repurchase_fees():
    monthly = np.zeros((1, 24, 4))
    monthly[:, 17:, 1] = 600.0
    monthly[0, 17, 0] = 100.0
    monthly[0, 23, 0] = -500.0
    assert pocket_income(monthly)[0] == pytest.approx(-100.0)
    assert (monthly[0, 23, 1] - 0.0) / 6.0 == 100.0  # Reward headline would imply positive income.


@pytest.mark.parametrize("bad", [np.zeros((1, 23, 4)), np.full((1, 24, 4), np.nan)])
def test_missing_or_nonfinite_pocket_ledger_is_not_income(bad):
    with pytest.raises(ValueError):
        pocket_income(bad)


@pytest.mark.parametrize("mutation", ["fee", "monthly_fee", "monthly_withdrawal"])
def test_stale_zero_cash_residual_cannot_hide_rebound_ledger(mutation):
    v = np.zeros((1, 18))
    m = np.zeros((1, 24, 4))
    e = np.zeros((1, 4))
    validate_cash_ledger(v, m, e, 1, 1e7, 25765.94)
    if mutation == "fee":
        v[0, 3] += 1.0
    elif mutation == "monthly_fee":
        m[0, -1, 2] += 1.0
    else:
        m[0, -1, 3] += 1.0
    assert v[0, 8] == 0  # A forged producer residual is never sufficient proof.
    with pytest.raises(ValueError):
        validate_cash_ledger(v, m, e, 1, 1e7, 25765.94)
