import inspect

import numpy as np
import pytest
from quant_factory.wave5.owner_budget_simulator import replay_wallet
from quant_factory.wave5.owner_ticket_history import (
    history_replay,
    instrument_source,
    summarize_history,
    verify_history,
)


def arrays():
    c = np.array([[1000, 10, 5, 0.1, 0.1, 1, 0.1, 0.05, 0.05, 0.1, 1, 0.8, 0.9, 1, 0]] * 2, dtype=float)
    p = np.zeros((2, 18))
    p[:, 3:5] = 1
    p[:, 5:9] = [0.03, 0.6, 0.06, 0.3]
    p[:, 9:13] = [1, 1, 0.09, 0.09]
    p[:, 14:] = [0.03, 0.06, 1, 0.09]
    net = np.zeros((3, 2, 6, 20))
    net[0], net[1], net[2] = 100, 50, 10
    return c, p, np.zeros((2, 2, 6, 3)), net, np.zeros_like(net), np.ones(net.shape, dtype=np.int8)


def run(data=None, days=4, opening=0, bankroll=22.0, cap=12, plan=(0,)):
    c, p, dp, net, dd, flag = arrays() if data is None else data
    idx = np.arange(days, dtype=np.int32)[None, :]
    args = idx, net, dd, flag, c, p, dp, np.array(plan, dtype=np.int32), bankroll, False, opening, 0.0, False, False
    expected = replay_wallet(*args)
    value, history = history_replay()(*args, cap)
    np.testing.assert_array_equal(value, expected)
    verify_history(history, value, days)
    return value, history


def test_pending_p2_is_not_failure_and_cannot_be_mutated_to_one():
    value, history = run(days=1)
    assert history[0, 0, 0] == 2
    assert summarize_history(history, value, 1)["ticket_means"]["failed"] == 0
    poisoned = history.copy()
    poisoned[0, 0, 0] = 5
    with pytest.raises(ValueError, match="Retirement"):
        verify_history(poisoned, value, 1)


def test_pass_then_loss_keeps_pass_and_retirement_date():
    data = arrays()
    data[4][2, :, :, 2] = 60
    value, history = run(data, days=3, bankroll=11)
    np.testing.assert_array_equal(history[0, 0], [6, 1, 2, 3, 1])
    summary = summarize_history(history, value, 3)
    assert summary["ticket_means"]["passed"] == summary["ticket_means"]["funded_lost"] == 1
    assert summary["ticket_means"]["failed"] == 0


def test_repeated_failures_reuse_slots_but_preserve_purchase_ids():
    data = arrays()
    data[4][0, :, :, :7] = 60
    value, history = run(data, days=15, bankroll=33)
    np.testing.assert_array_equal(history[0, :3, 0], [4, 4, 3])
    np.testing.assert_array_equal(history[0, :3, 1], [1, 7, 13])
    summary = summarize_history(history, value, 15)
    assert summary["patterns"][0]["code"] == "FFP"
    assert summary["owner_pct"]["two_consecutive_failures"] == 100


def test_parallel_completion_order_is_not_purchase_order():
    data = arrays()
    data[3][0, 0] = 0
    data[4][0, 0, :, 3] = 60
    value, history = run(data, days=4, opening=2, bankroll=22, plan=(0, 1))
    np.testing.assert_array_equal(history[0, :2, 0], [4, 3])
    np.testing.assert_array_equal(history[0, :2, 1], [1, 1])
    assert summarize_history(history, value, 4)["patterns"][0]["code"] == "FP"


def test_pass_fail_pass_keeps_first_funded_account_running():
    data = arrays()
    data[4][0, :, :, 2] = 60
    value, history = run(data, days=12, bankroll=33)
    np.testing.assert_array_equal(history[0, :3, 0], [3, 4, 3])
    np.testing.assert_array_equal(history[0, :3, 1], [1, 3, 9])
    summary = summarize_history(history, value, 12)
    assert summary["patterns"][0]["code"] == "PFP"
    assert summary["ticket_means"]["funded_active"] == 2
    assert summary["owner_pct"]["failed_after_pass"] == summary["owner_pct"]["passed_after_fail"] == 100


def test_lost_funded_then_new_pass_does_not_overwrite_first_pass():
    data = arrays()
    data[4][2, :, :, 2] = 60
    value, history = run(data, days=6, bankroll=22)
    np.testing.assert_array_equal(history[0, :2, 0], [6, 3])
    np.testing.assert_array_equal(history[0, :2, 2], [2, 4])
    summary = summarize_history(history, value, 6)
    assert summary["patterns"][0]["code"] == "PP"
    assert summary["ticket_means"]["passed"] == 2
    assert summary["ticket_means"]["funded_active"] == 1


def test_p2_failure_and_internal_retirement_are_distinguished():
    data = arrays()
    data[4][1, :, :, 1] = 60
    values, history = run(data, days=2, bankroll=11)
    np.testing.assert_array_equal(history[0, 0], [5, 1, 0, 2, 1])
    poisoned = history.copy()
    poisoned[0, 0, 3] = 1
    with pytest.raises(ValueError, match="P2 retirement"):
        verify_history(poisoned, values, 2)
    data = arrays()
    data[1][:, 11] = 0.01
    data[3][0] = -20
    data[4][0] = 20
    _, history = run(data, days=1, bankroll=11)
    np.testing.assert_array_equal(history[0, 0], [4, 1, 0, 1, 2])


def test_pending_gap_breaks_consecutive_failure_streak():
    history = np.array([[[4, 1, 0, 1, 1], [1, 2, 0, 0, 0], [4, 3, 0, 3, 1]]], dtype=np.int16)
    values = np.zeros((1, 18))
    values[:, 9], values[:, 14], values[:, 6] = 3, -1, -1
    summary = summarize_history(history, values, 4)
    assert summary["patterns"][0]["code"] == "FWF"
    assert summary["owner_pct"]["two_consecutive_failures"] == 0


def test_cash_control_has_no_ticket_and_capacity_overflow_fails_closed():
    values = np.zeros((2, 18))
    values[:, 6] = values[:, 14] = -1
    summary = summarize_history(np.zeros((2, 0, 5), dtype=np.int16), values, 756)
    assert summary["patterns"][0]["code"] == ""
    with pytest.raises(ValueError, match="capacity"):
        run(days=4, opening=2, cap=1, plan=(0, 1))


def test_canonical_hook_drift_cannot_silently_drop_pass_events():
    source = inspect.getsource(replay_wallet.py_func).replace("stage[s] += 1", "stage[s] = stage[s] + 1")
    with pytest.raises(ValueError, match="hooks changed"):
        instrument_source(source)
