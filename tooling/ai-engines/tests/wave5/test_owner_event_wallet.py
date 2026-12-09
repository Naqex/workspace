"""Cash and phase oracles independent of event-price numerical profitability."""

import numpy as np
import pytest
from quant_factory.wave5 import owner_event_wallet as wallet


def inputs(days=3, bankroll=600.0):
    contracts = np.array([[10000, 100, 70, .025, .01, 1, .1, .05, .05, .1, 1, .8, .9, 1, 0]], float)
    profiles = np.array([[
        [1, .1, 0, 1, 4.5, .6, 7, .3, 4.25, 9.5, 0, 3, 3, 3, 3, 3],
        [1, .05, 0, 1, 4.5, .6, 7, .3, 4, 9.5, 0, 3, 3, 3, 3, 3],
        [1, 0, 0, 1, 3.5, .65, 6, .4, 2.5, 8, 0, 1, 1.5, 1.25, 1, 2],
    ]], float)
    return [np.arange(days, dtype=np.int32)[None, :], contracts, profiles,
            np.zeros((days, 4), np.int64), np.zeros((0, 20)), np.zeros(0),
            0, 0, bankroll, 1, 1, 1, 0, .4, False, 1.0]


def run_python(monkeypatch, args, net=None, status=None, flat=None, passed=None, accepted=None, reuse=True, max_loss=None):
    days = args[0].shape[1]
    net = np.zeros((days, 3)) if net is None else net
    status = np.zeros((days, 3)) if status is None else status
    flat = np.ones((days, 3)) if flat is None else flat
    passed = np.zeros((days, 3)) if passed is None else passed
    accepted = np.ones((days, 3)) if accepted is None else accepted
    phases = []

    def oracle(src, balance, capital, spec, friction, day_meta, trade_meta, marks, previous_days, minimum):
        phase = 0 if spec[1] == .1 else (1 if spec[1] == .05 else 2)
        phases.append(phase)
        ending = balance + net[src, phase]
        return np.array([ending, max(0., -net[src, phase]), status[src, phase], accepted[src, phase],
                         flat[src, phase], passed[src, phase], min(balance, ending), 0.])

    monkeypatch.setattr(wallet, "replay_event_day", oracle)
    wallet.validate_wallet_inputs(*args, max_loss_usd=max_loss)
    return wallet._replay_event_wallet.py_func(*args, reuse, 0.0 if max_loss is None else max_loss), phases


@pytest.mark.parametrize(("initial", "sale", "expected_fee"), [(1, 1, 71.75), (2, 2, 143.5)])
def test_loss_cap_stops_retry_while_unspent_bankroll_remains(monkeypatch, initial, sale, expected_fee):
    args = inputs(days=14, bankroll=600.)
    args[9:12] = initial, sale, 2
    net = np.tile([-1000., 0., 0.], (14, 1))
    status = np.tile([2., 0., 0.], (14, 1))
    (v, _, e), _ = run_python(monkeypatch, args, net=net, status=status, max_loss=150.)
    assert v[0, 9] == initial and v[0, 7] == 1
    assert v[0, 3] == pytest.approx(expected_fee)
    assert e[0, 0] == pytest.approx(-expected_fee)
    assert 600. - v[0, 3] > 102.5  # Cash affordability alone must not reopen risk.


def test_unpaid_funded_profit_cannot_offset_owner_loss_cap(monkeypatch):
    args = inputs(days=5)
    args[11] = 2
    args[1][0, 13] = 1000.
    net = np.tile([1000., 500., 1000.], (5, 1))
    passed = np.tile([1., 1., 0.], (5, 1))
    (v, _, _), _ = run_python(monkeypatch, args, net=net, passed=passed, max_loss=90.)
    assert v[0, 9] == 1 and v[0, 4] == 0 and v[0, 5] == 0


def test_settled_withdrawal_can_offset_net_pocket_loss_without_double_count(monkeypatch):
    args = inputs(days=4, bankroll=200.)
    args[11] = 2
    args[13] = 0.
    net = np.tile([1000., 500., 100.], (4, 1))
    passed = np.tile([1., 1., 0.], (4, 1))
    (v, _, e), _ = run_python(monkeypatch, args, net=net, passed=passed, max_loss=90.)
    assert v[0, 9] == 2
    assert v[0, 3] == pytest.approx(174.25)
    assert e[0, 0] >= -90. and v[0, 8] < 1e-9


@pytest.mark.parametrize("limit", [True, False, 0., -1., np.nan, np.inf, -np.inf, 601.])
def test_poisoned_loss_limits_rejected(limit):
    with pytest.raises(ValueError, match="Loss limit"):
        wallet.validate_wallet_inputs(*inputs(), max_loss_usd=limit)


def test_initial_batch_must_fit_loss_cap_even_when_cash_is_sufficient():
    args = inputs()
    args[9:12] = 2, 2, 2
    with pytest.raises(ValueError, match="Initial ticket batch"):
        wallet.validate_wallet_inputs(*args, max_loss_usd=100.)


@pytest.mark.parametrize(("initial", "sale", "first_fee", "total_fee"), [
    (1, 1, 71.75, 379.25),
    (2, 2, 143.5, 348.5),
    (2, 1, 174.25, 379.25),
])
def test_initial_batch_sale_only_later_tickets_regular(monkeypatch, initial, sale, first_fee, total_fee):
    args = inputs(days=2)
    args[9:12] = initial, sale, 4
    (v, m, e), _ = run_python(monkeypatch, args)
    assert v[0, 9] == 4 and e[0, 3] == initial
    assert v[0, 13] == pytest.approx(first_fee)
    assert v[0, 3] == pytest.approx(total_fee)
    assert e[0, 0] == pytest.approx(-total_fee)
    assert v[0, 8] < 1e-9
    assert m.shape == (1, 36, 4)


@pytest.mark.parametrize("recoup", [False, True])
def test_cash_profit_and_refund_are_separate_hand_computed(monkeypatch, recoup):
    args = inputs(bankroll=110.)
    args[14] = recoup
    net = np.tile([1000., 500., 100.], (3, 1))
    passed = np.tile([1., 1., 0.], (3, 1))
    (v, m, e), _ = run_python(monkeypatch, args, net=net, passed=passed)
    profit, refund, fee = 79.2, 70., 71.75
    incoming = profit + refund
    recovery = fee if recoup else 0.
    to_cash = (incoming - recovery) * .4
    withdrawn = incoming - to_cash
    assert v[0, 3] == pytest.approx(fee)
    assert v[0, 4] == pytest.approx(profit)
    assert v[0, 5] == pytest.approx(refund)
    assert v[0, 2] == pytest.approx(withdrawn)
    assert v[0, 1] == pytest.approx(incoming - fee)
    assert m[0, -1, 1] == pytest.approx(profit * withdrawn / incoming)
    assert m[0, -1, 1] < m[0, -1, 3]
    assert e[0, 1] == 3 and v[0, 6] == 3


def test_first_payout_gate_waits_for_cash_not_nominal_funded(monkeypatch):
    net = np.tile([1000., 500., 0.], (3, 1))
    passed = np.tile([1., 1., 0.], (3, 1))
    args = inputs()
    args[11], args[12] = 2, 2
    (v, _, _), _ = run_python(monkeypatch, args, net=net, passed=passed)
    assert v[0, 9] == 1 and v[0, 6] == -1 and v[0, 14] == 2
    args[12] = 1
    (staged, _, _), _ = run_python(monkeypatch, args, net=net, passed=passed)
    assert staged[0, 9] == 3


def test_daily_halt_resumes_but_static_stop_retires_with_cooldown(monkeypatch):
    args = inputs(days=2, bankroll=72.)
    net = np.array([[-50., 0, 0], [1050., 0, 0]])
    status = np.array([[1., 0, 0], [0., 0, 0]])
    passed = np.array([[0., 0, 0], [1., 0, 0]])
    (v, _, _), phases = run_python(monkeypatch, args, net=net, status=status, passed=passed)
    assert phases == [0, 0] and v[0, 9] == 1
    args = inputs(days=42, bankroll=72.)
    net = np.tile([-1000., 0, 0], (42, 1))
    status = np.tile([2., 0, 0], (42, 1))
    (v, m, e), phases = run_python(monkeypatch, args, net=net, status=status)
    assert phases == [0] and v[0, 7] == 1 and v[0, 9] == 1
    np.testing.assert_allclose(m[0, :, 0], -71.75)
    np.testing.assert_allclose(m[0, :, 2], 71.75)
    assert e[0, 0] == pytest.approx(-71.75)


def test_shared_market_two_accounts_can_fail_together_no_cash_topup(monkeypatch):
    args = inputs(days=42)
    args[9:12] = 2, 2, 2
    net = np.tile([-1000., 0, 0], (42, 1))
    status = np.tile([2., 0, 0], (42, 1))
    (v, m, e), _ = run_python(monkeypatch, args, net=net, status=status)
    assert v[0, 9] == 6
    assert v[0, 3] == pytest.approx(143.5 + 4 * 102.5)
    assert e[0, 0] == pytest.approx(-553.5)
    assert np.min(m[0, :, 0]) >= -args[8]


def test_month_boundary_checkpoint_precedes_later_cooldown_retry(monkeypatch):
    args = inputs(days=42, bankroll=300.)
    net = np.zeros((42, 3))
    net[18, 0] = -1000
    status = np.zeros((42, 3))
    status[18, 0] = 2
    (v, m, _), _ = run_python(monkeypatch, args, net=net, status=status)
    assert v[0, 9] == 2
    assert m[0, 0, 2] == pytest.approx(71.75)
    assert m[0, 1, 2] == pytest.approx(174.25)


def test_retirement_after24months_does_not_overwrite_earlier_cash_checkpoint(monkeypatch):
    args = inputs(days=530, bankroll=300.)
    net = np.zeros((530, 3))
    net[510, 0] = -1000
    status = np.zeros((530, 3))
    status[510, 0] = 2
    (v, m, _), _ = run_python(monkeypatch, args, net=net, status=status)
    assert v[0, 0] == pytest.approx(-71.75)
    assert v[0, 1] == pytest.approx(-174.25)
    assert m[0, 23, 0] == pytest.approx(-71.75)


@pytest.mark.parametrize("kind", ["invalid_data", "nonflat", "unproved_target", "nan"])
def test_unknown_or_unproved_state_cannot_publish(monkeypatch, kind):
    args = inputs(days=1)
    net = np.zeros((1, 3))
    status = np.zeros((1, 3))
    flat = np.ones((1, 3))
    passed = np.zeros((1, 3))
    if kind == "invalid_data":
        status[0, 0] = 4
    elif kind == "nonflat":
        flat[0, 0] = 0
    elif kind == "unproved_target":
        passed[0, 0] = 1
    else:
        net[0, 0] = np.nan
    with pytest.raises(ValueError):
        run_python(monkeypatch, args, net=net, status=status, flat=flat, passed=passed)


def test_upgrade_uses_registered_package_or_waits_without_fallback(monkeypatch):
    args = inputs(days=5)
    args[1] = np.repeat(args[1], 2, axis=0)
    args[1][1, :3] = [25000., 10000., 7000.]
    args[2] = np.repeat(args[2], 2, axis=0)
    args[7] = 1
    net = np.tile([1000., 500., 100.], (5, 1))
    passed = np.tile([1., 1., 0.], (5, 1))
    (v, _, _), _ = run_python(monkeypatch, args, net=net, passed=passed)
    assert v[0, 9] == 2  # Second10K enters before first actual cash receipt;25K then remains unaffordable.
    assert v[0, 3] == pytest.approx(71.75 + 102.5)


def test_scaling_retains_cash_conservation_and_refund_once(monkeypatch):
    args = inputs(days=86, bankroll=72.)
    args[13] = 0.
    net = np.tile([1000., 500., 200.], (86, 1))
    passed = np.tile([1., 1., 0.], (86, 1))
    (v, m, _), _ = run_python(monkeypatch, args, net=net, passed=passed)
    assert v[0, 9] == 1 and v[0, 5] == pytest.approx(70.)
    assert v[0, 4] == pytest.approx(84 * 200 * .8 * .99)
    assert v[0, 12] == 12500 and v[0, 11] == 10000
    assert v[0, 8] < 1e-7
    assert m[0, -1, 1] == pytest.approx(v[0, 4])


@pytest.mark.parametrize(("index", "value"), [(6, True), (8, np.nan), (9, 3), (10, 2),
                                                    (11, 0), (12, True), (13, np.inf), (14, 1), (15, .5)])
def test_poisoned_cash_controls_rejected(index, value):
    args = inputs()
    args[index] = value
    with pytest.raises(ValueError):
        wallet.validate_wallet_inputs(*args)


def test_actual_compiled_event_day_and_cash_lifecycle():
    args = inputs(days=3, bankroll=72.)
    args[0][:] = 0
    args[3] = np.array([[0, 1, 0, 2]], np.int64)
    args[4] = np.array([[0, 1, .01, 0, 1, 100., 100., 0., 100., .01, .01, 100., 2000., 1., 1., 0., 0., 1., 0., 0.]])
    args[5] = np.array([0., 2000., 0., 2000., 2000., 2000., 2000., 2000.])
    args[13] = 0.
    v, m, e = wallet.replay_event_wallet(*args)
    assert v[0, 9] == 1 and v[0, 14] == 2 and v[0, 6] == 3
    assert v[0, 4] == pytest.approx(1900 * .8 * .99)
    assert v[0, 5] == pytest.approx(70.) and e[0, 3] == 1
    assert v[0, 1] == pytest.approx(1900 * .8 * .99 + 70 - 71.75)
    assert v[0, 8] < 1e-7
    assert m[0, -1, 1] == pytest.approx(v[0, 4])


def test_exact_account_reuse_preserves_all_cash_outputs_and_reduces_calls(monkeypatch):
    args = inputs(days=4)
    args[9:12] = 2, 2, 2
    net = np.tile([1000., 500., 100.], (4, 1))
    passed = np.tile([1., 1., 0.], (4, 1))
    cached, calls_cached = run_python(monkeypatch, args, net=net, passed=passed)
    uncached, calls_uncached = run_python(monkeypatch, args, net=net, passed=passed, reuse=False)
    for actual, expected in zip(cached, uncached, strict=True):
        np.testing.assert_array_equal(actual, expected)
    assert len(calls_cached) < len(calls_uncached)


@pytest.mark.parametrize("kind", ["nonarray", "negative_profile", "unknown_quotes", "nan_marks"])
def test_public_boundary_admits_full_event_inputs_once(kind):
    args = inputs(days=1)
    if kind == "nonarray":
        args[5] = None
    elif kind == "negative_profile":
        args[2][0, 0, 0] = -1
    else:
        args[3] = np.array([[0, 1, 0, 1]], np.int64)
        args[4] = np.array([[0, 1, .01, 0, 0, 100., 100., 0., 100., .01, .01, 100., 0., 1., 1., 0., 0., 1., 0., 0.]])
        args[5] = np.zeros(4)
        if kind == "unknown_quotes":
            args[4][0, 13] = 0
        else:
            args[5][0] = np.nan
    with pytest.raises(ValueError):
        wallet.replay_event_wallet(*args)
