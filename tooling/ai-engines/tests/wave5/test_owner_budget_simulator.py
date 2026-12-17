import numpy as np
import pytest
from quant_factory.wave5.owner_budget_simulator import replay_wallet, validate_replay_inputs


def fixture_arrays():
    contracts = np.array([[1000, 10, 5, 0.1, 0.1, 1, 0.1, 0.05, 0.05, 0.1, 1, 0.8, 0.9, 1, 0]] * 2, dtype=float)
    policies = np.zeros((2, 18))
    policies[:, 3:5] = 1
    policies[:, 5:9] = [0.03, 0.6, 0.06, 0.3]
    policies[:, 9:13] = [1, 1, 0.09, 0.09]
    policies[:, 14:] = [0.03, 0.06, 1, 0.09]
    dp = np.zeros((2, 2, 6, 3))
    nets = np.zeros((3, 2, 6, 4))
    nets[0] = 100
    nets[1] = 50
    nets[2, 0] = 10
    nets[2, 1] = 20
    dd = np.zeros_like(nets)
    flags = np.ones(nets.shape, dtype=np.int8)
    return contracts, policies, dp, nets, dd, flags


def run(arrays=None, indices=None, plan=None, bankroll=22.0, sale=False, opening=2, reinvest=0.0, reserve=False):
    c, p, dp, net, dd, flag = fixture_arrays() if arrays is None else arrays
    indices = np.zeros((1, 4), dtype=np.int32) if indices is None else indices
    plan = np.array([0, 1], dtype=np.int32) if plan is None else plan
    validate_replay_inputs(indices, (c, p, dp, net, dd, flag), plan, bankroll, sale, opening, reinvest, reserve)
    return replay_wallet(indices, net, dd, flag, c, p, dp, plan, bankroll, sale, opening, reinvest, reserve, False)


def test_cash_refund_card_markup_and_nominal_exclusion():
    ordinary = run()[0]
    sale = run(bankroll=11.0, sale=True)[0]
    assert ordinary[3] == pytest.approx(22)
    assert sale[3] == pytest.approx(11)
    assert ordinary[5] == 20 and sale[5] == 10
    assert ordinary[4] == pytest.approx(43.2)
    assert ordinary[1] == pytest.approx(41.2)
    assert sale[1] == pytest.approx(42.2)
    assert ordinary[8] < 1e-9 and sale[8] < 1e-9
    assert ordinary[11] == 2000  # Simulated capital is tracked, never counted as owner wealth.


def test_staged_second_purchase_uses_regular_fee_and_shared_market():
    staged = run(bankroll=16.5, sale=True, opening=1)[0]
    assert staged[13] == pytest.approx(5.5)
    assert staged[3] == pytest.approx(16.5)
    arrays = fixture_arrays()
    arrays[4][0, :, :, 0] = 60
    indices = np.array([[0, 1], [1, 1]], dtype=np.int32)
    result = run(arrays, indices)
    assert result[0, 1] == pytest.approx(-22)
    assert result[1, 14] == 2


def test_per_account_lock_metadata_cannot_be_borrowed():
    arrays = fixture_arrays()
    arrays[1][:, 1] = [0.5, 0.9]
    arrays[3][0] = 60
    arrays[3][0, :, 1] = 0
    result = run(arrays=arrays, indices=np.zeros((1, 3), dtype=np.int32))[0]
    assert result[14] == 3  # Only the second account reaches funded; first remains locked.
    assert result[11] == 1000
    mutated = fixture_arrays()
    mutated[1][:, 1] = 0.5
    mutated[3][0] = 60
    mutated[3][0, :, 1] = 0
    assert run(mutated, np.zeros((1, 3), dtype=np.int32))[0, 14] == -1


def test_cooldown_does_not_destroy_a_funded_retry_reserve():
    arrays = fixture_arrays()
    arrays[4][0, :, :, 0] = 60
    result = run(
        arrays,
        np.array([[0, 1, 1, 1, 1, 1, 1, 1]], dtype=np.int32),
        np.array([0], dtype=np.int32),
        bankroll=22.0,
        opening=0,
        reserve=True,
    )[0]
    assert result[9] == 2  # Retry spends reserve after five waiting days.
    assert result[8] < 1e-9


def test_static_internal_stop_prevents_trading_below_its_floor():
    arrays = fixture_arrays()
    arrays[1][:, 11] = 0.01
    arrays[3][0] = -20
    arrays[4][0] = 20
    result = run(arrays, np.zeros((1, 12), dtype=np.int32), np.array([0], dtype=np.int32), bankroll=11.0, opening=0)[0]
    assert result[7] == 1
    assert result[9] == 1
    assert result[1] == pytest.approx(-11)


def test_touching_static_floor_retires_ticket_even_if_end_of_day_recovers():
    arrays = fixture_arrays()
    arrays[1][:, 11] = 0.01
    arrays[3][0] = 20
    arrays[4][0] = 10
    result = run(arrays, np.zeros((1, 12), dtype=np.int32), np.array([0], dtype=np.int32), bankroll=11.0, opening=0)[0]
    assert result[7] == 1
    assert result[9] == 1


@pytest.mark.parametrize(("column", "value"), [(3, -0.1), (4, -0.1), (5, 1.1), (6, 0), (8, -0.05), (10, 1.5)])
def test_poisoned_contract_semantics_rejected(column, value):
    arrays = fixture_arrays()
    arrays[0][:, column] = value
    with pytest.raises(ValueError):
        run(arrays)


@pytest.mark.parametrize("value", [float("nan"), float("inf"), -float("inf"), 0, -1, True])
def test_poisoned_wallet_rejected(value):
    with pytest.raises(ValueError):
        run(bankroll=value)


def test_future_or_out_of_range_index_and_poisoned_tape_rejected():
    with pytest.raises(ValueError):
        run(indices=np.array([[4]], dtype=np.int32))
    arrays = fixture_arrays()
    arrays[3][0, 0, 0, 0] = np.nan
    with pytest.raises(ValueError):
        run(arrays)


def test_scaling_grant_is_not_owner_cash_and_pipeline_reserves_nominal_capacity():
    c, p, dp, net, dd, flag = fixture_arrays()
    indices = np.zeros((1, 90), dtype=np.int32)
    result = replay_wallet(
        indices, net, dd, flag, c, p, dp, np.array([0], dtype=np.int32), 11.0, False, 0, 0.0, False, True
    )[0]
    assert result[12] == 1250
    assert result[11] == 1000
    assert result[8] < 1e-9
    assert result[1] == pytest.approx(-result[3] + result[4] + result[5])
    c[:, 0] = 200000
    net[0] = 20000
    net[1] = 10000
    net[2] = 20000
    result = replay_wallet(
        indices, net, dd, flag, c, p, dp, np.array([0, 1], dtype=np.int32), 1000.0, False, 2, 0.8, False, True
    )[0]
    assert result[9] == 2
    assert result[11] == 400000
    assert result[8] < 1e-6


def test_preview_is_exact_day_zero_cash_and_cash_control_is_zero_profit():
    from quant_factory.wave5.run_owner_budget import cash_control, preview

    arrays = fixture_arrays()
    bought, fees, cash = preview([0, 1], arrays[0], 30.0, True, 2, True)
    result = run(arrays, bankroll=30.0, sale=True, reserve=True)[0]
    assert bought == [0, 1]
    assert fees == result[13]
    assert fees + cash == 30.0
    row, values = cash_control(10, 30.0)
    assert row["median36"] == 0
    assert row["initial_fees"] == 0 and row["initial_cash"] == 30.0
    assert values[:, 1].sum() == 0
