import numpy as np
import pytest
from quant_factory.wave5.owner_budget_simulator import replay_wallet
from quant_factory.wave5.owner_personal_policy import personal_replay, summarize, validate_controls


def fixture():
    c = np.array([[10000, 100, 70, 0.025, 0.01, 1, 0.1, 0.05, 0.05, 0.1, 1, 0.8, 0.9, 1, 0]] * 2)
    p = np.zeros((2, 18))
    p[:, 3:5] = 1
    p[:, 5:9] = [0.03, 0.6, 0.06, 0.3]
    p[:, 9:13] = [1, 1, 0.09, 0.09]
    p[:, 14:] = [0.03, 0.06, 1, 0.09]
    net = np.zeros((3, 2, 6, 4))
    net[0] = 1000
    net[1] = 500
    net[2] = 100
    return c, p, np.zeros((2, 2, 6, 3)), net, np.zeros_like(net), np.ones(net.shape, dtype=np.int8)


def run(data=None, days=42, cap=2, timing=0, recoup=False, share=0.4, single=True, opening=2, wallet=600):
    c, p, dp, net, dd, flag = fixture() if data is None else data
    idx = np.zeros((1, days), dtype=np.int32)
    args = (idx, net, dd, flag, c, p, dp, np.array([0], dtype=np.int32), wallet, True, opening, share, False, False)
    v, m, e = personal_replay()(*args, cap, timing, recoup, single)
    return v, m, e, args


def test_disabled_extension_reproduces_all_canonical18_outputs():
    for mode in (0, 1, 2):
        v, m, e, args = run(single=False, opening=mode)
        np.testing.assert_array_equal(v, replay_wallet(*args))
        np.testing.assert_allclose(m[:, -1, 0], v[:, 1], rtol=0, atol=1e-9)


def test_exactly_one_sale_ticket_dayzero_then_regular_fees_and_above_two_exams():
    data = fixture()
    data[3][0] = 0
    v, m, e, _ = run(data, cap=4, days=2)
    assert e[0, 3] == 1 and v[0, 9] == 4
    assert v[0, 13] == pytest.approx(70 * 1.025)
    assert v[0, 3] == pytest.approx((70 + 300) * 1.025)


def test_wait_for_first_payout_is_stricter_than_p2_and_no_funded_double_count():
    staged = run(days=3, timing=1)[0]
    waited = run(days=3, timing=2)[0]
    assert staged[0, 9] == 3 and waited[0, 9] == 1
    assert waited[0, 6] == 3
    assert run(days=4, timing=2)[0][0, 9] == 3


def test_recoup_policy_moves_cash_to_withdrawn_without_creating_profit():
    base = run(days=3, cap=1, share=0.8, wallet=110)
    recoup = run(days=3, cap=1, share=0.8, recoup=True, wallet=110)
    assert recoup[0][0, 2] > base[0][0, 2]
    assert recoup[0][0, 1] == pytest.approx(base[0][0, 1])
    assert recoup[1][0, -1, 1] < recoup[0][0, 2]  # Owner withdrawals include refunded fee; profit-only excludes it.


def test_monthly_terminal_carry_forward_after_repeated_failure():
    data = fixture()
    data[4][0] = 600
    v, m, e, _ = run(data, days=756, wallet=72, cap=1)
    assert v[0, 9] == 1 and v[0, 7] == 1
    np.testing.assert_allclose(m[0, :, 0], -70 * 1.025)
    assert np.all(m[0, :, 1] == 0)
    result = summarize(v, m, e, 25765.94)
    assert (
        result["12"]["median_trailing6_monthly_usd"] == 0 and result["36"]["zero_profit_withdrawal_months_mean"] == 36
    )


def test_upgrade_variant_waits_for_actual_payout_and_cash():
    data = fixture()
    data[0][1, 0] = 25000
    data[0][1, 1:3] = [10000, 7000]
    c, p, dp, net, dd, flag = data
    idx = np.zeros((1, 42), dtype=np.int32)
    v, m, e = personal_replay()(
        idx,
        net,
        dd,
        flag,
        c,
        p,
        dp,
        np.array([0, 1], dtype=np.int32),
        600.0,
        True,
        0,
        0.4,
        False,
        False,
        2,
        1,
        False,
        True,
    )
    assert v[0, 3] == pytest.approx((70 + 200) * 1.025)  # Three10K admitted beforefirstpayout; unaffordable25K waits.
    assert v[0, 9] == 3


@pytest.mark.parametrize(("cap", "timing", "recoup"), [(True, 0, False), (7, 0, False), (2, 3, False), (2, 0, 1)])
def test_poisoned_controls_rejected(cap, timing, recoup):
    data = fixture()
    with pytest.raises(ValueError):
        validate_controls(
            np.zeros((1, 21), dtype=np.int32), data, np.array([0], dtype=np.int32), 600.0, 0.4, cap, timing, recoup
        )


def test_refund_leak_into_profit_metric_rejected():
    v, m, e, _ = run(days=756)
    m[:, :, 1] = m[:, :, 3] + 100
    with pytest.raises(ValueError, match="Withdrawal"):
        summarize(v, m, e, 25765.94)


def test_income_is_six_month_profit_cash_not_lifetime_mean():
    v = np.zeros((1, 18))
    v[:, 6] = -1
    m = np.zeros((1, 36, 4))
    m[:, :, 1] = np.arange(1, 37) * 60.0
    m[:, :, 3] = m[:, :, 1] + 70
    e = np.array([[0, -1, 2160, 1]], dtype=float)
    result = summarize(v, m, e, 50000.0)
    assert result["12"]["median_trailing6_monthly_usd"] == 60
    assert result["12"]["monthly_ge3m_pct"] == 100
    assert result["12"]["monthly_ge5m_pct"] == 0
