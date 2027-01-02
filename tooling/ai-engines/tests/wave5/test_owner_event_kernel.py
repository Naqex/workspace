import numpy as np
import pytest
from quant_factory.offensive3.m1_v103_sprint_optimizer import compute_v103_phase_risk_multiplier
from quant_factory.wave5.owner_event_kernel import (
    phase_risk_multiplier,
    replay_event_day,
    round_volume_down,
    validate_event_inputs,
)


def spec(**changes):
    values = np.array([4.5, .1, 0, 4.5, 4.5, .6, 7, .3, 4.25, 9.5, 1, 2.25, 2.75, 2.5, 2.25, 3.])
    for index, value in changes.items():
        values[int(index)] = value
    return values


def fixture(n=1, minutes=2):
    dm = np.array([[0, n, 0, minutes]], dtype=np.int64)
    tm = np.zeros((n, 20))
    for j in range(n):
        tm[j] = [0, 1, .01, 0, minutes - 1, 100, 100, 0, 1000, .01, .01, 100, 0, 1, 0, 1, 1, 0, 0, 0]
    marks = np.zeros((minutes, n, 4))
    return dm, tm, marks


def run(dm, tm, marks, policy=None, balance=10000., capital=10000., friction=1., days=0, minimum=4):
    phase = spec() if policy is None else policy
    validate_event_inputs(0, balance, capital, phase, friction, dm, tm, marks.ravel(), days, minimum)
    return replay_event_day(0, balance, capital, phase, friction, dm, tm, marks.ravel(), days, minimum)


def mirror(policy, daily, static, profit):
    return compute_v103_phase_risk_multiplier(
        base_phase_mult=policy[0], daily_dd_pct=daily, static_dd_pct=static, eq_profit_pct=profit,
        realized_profit_pct=profit, profit_lock_pct=policy[2], profit_lock_mult=policy[3],
        amber_dd_pct=policy[4], amber_mult=policy[5], red_dd_pct=policy[6], red_mult=policy[7],
        kill_daily_dd_pct=policy[8], kill_static_dd_pct=policy[9], target_profit_pct=policy[1]*100,
        sizing_mode=int(policy[10]), profit_lock_basis_mode=0,
    )[0]


def test_multiplier_matches_existing_ea_mirror_at_boundaries_and_combined_tapers():
    count = 0
    for policy in (spec(), spec(**{'0': 3.5, '1': .05, '8': 4.0}),
                   spec(**{'0': 1., '1': 0, '4': 3.5, '5': .65, '6': 6., '7': .4, '8': 2.5, '9': 8., '10': 0})):
        for daily in (0., 1., 2.4, 3., 3.5, 4.2):
            for static in (0., 4.5, 7., 9.):
                for profit in (0., 3., 8., 9.):
                    actual = phase_risk_multiplier(daily, static, profit, policy)
                    assert actual == pytest.approx(mirror(policy, daily, static, profit), abs=1e-12)
                    count += 1
    assert count == 288
    assert phase_risk_multiplier(3.5, 0., 9., spec()) == pytest.approx(1.575)
    assert phase_risk_multiplier(3.5, 0., 9., spec()) != pytest.approx(.590625)


def test_current_balance_and_five_percent_cushion_determine_lots_before_costed_pnl():
    dm, tm, marks = fixture()
    policy = spec(**{'0': 1., '4': 9.1, '6': 9.2, '10': 0})
    tm[0, 12] = 100
    # 9500×1%×.95 /100 = .9025 => .90lots, not1.00 on initialcapital.
    result = run(dm, tm, marks, policy, balance=9500.)
    assert result[0] == pytest.approx(9590.)
    assert result[3] == 1 and result[4] == 1


def test_stress_cost_is_paid_once_at_exit_not_each_ohlc_sample():
    dm, tm, marks = fixture(minutes=4)
    policy = spec(**{'0': 1., '10': 0})
    tm[0, 7] = 10
    tm[0, 12] = 100
    base = run(dm, tm, marks, policy)
    stress = run(dm, tm, marks, policy, friction=1.5)
    # .95lots at both costs; incremental .5×10USD/lot paid once.
    assert base[0] == pytest.approx(10095.)
    assert stress[0] == pytest.approx(10090.25)
    assert stress[1] == pytest.approx(4.75)


def test_taper_before_rounding_rejects_subminimum_lot():
    dm, tm, marks = fixture()
    # Equity already+8%, P1target10% => multiplier4.5×(.2/.35).
    # An allowedrisk that would create0.019full-lots must be tapered then floor,
    # never modeled as a fractional exposure after a0.01-lot acceptance.
    tm[0, 2] = (.019 * 1000) / (10900 * .95 * 4.5)
    tm[0, 6] = 1000
    tm[0, 12] = 100
    result = run(dm, tm, marks, balance=10900.)
    assert result[3] == 0 and result[7] == 1
    assert result[0] == pytest.approx(10900.)
    assert round_volume_down(.019*.5, .01, .01, 100.) == 0.


def test_open_adverse_high_low_before_favourable_prevents_hindsight_escape():
    dm, tm, marks = fixture()
    policy = spec(**{'0': 1., '10': 0})
    tm[0, 12] = 100
    marks[0, 0] = [0, 300, -600, 100]
    result = run(dm, tm, marks, policy)
    assert result[2] == 3
    assert result[0] == pytest.approx(9430.)
    assert result[1] == pytest.approx(570.)
    assert result[4] == 1 and result[5] == 0


def test_observed_gap_loss_is_not_clipped_back_to_internal_stop():
    dm, tm, marks = fixture()
    policy = spec(**{'0': 1., '10': 0})
    marks[0, 0] = [0, -900, -1200, -1000]
    result = run(dm, tm, marks, policy)
    assert result[2] == 3
    assert result[0] == pytest.approx(8860.)
    assert result[1] == pytest.approx(1140.)


def test_fx_converted_close_below_high_low_is_still_checked():
    dm, tm, marks = fixture(minutes=4)
    policy = spec(**{'0': 1., '10': 0})
    # No entry/exit atminute1, so this uses the optimizedunchangedinterval.
    marks[1, 0] = [0, -100, -200, -600]
    result = run(dm, tm, marks, policy)
    assert result[2] == 3 and result[0] == pytest.approx(9430.)


def test_exits_before_same_timestamp_entries_use_updated_balance():
    dm, tm, marks = fixture(n=2, minutes=3)
    policy = spec(**{'0': 1., '10': 0})
    tm[0, 4], tm[0, 12] = 1, 100
    tm[1, 3], tm[1, 4], tm[1, 12] = 1, 2, 100
    result = run(dm, tm, marks, policy)
    # First .95lot realizes95; next balance10095 sizes.95lot again afterfloor.
    assert result[0] == pytest.approx(10190.)
    assert result[3] == 2 and result[4] == 1


def test_daily_halt_and_static_retirement_have_distinct_status():
    dm, tm, marks = fixture()
    policy = spec(**{'0': 1., '10': 0})
    marks[0, 0] = [0, 0, -450, -450]
    daily = run(dm, tm, marks, policy)
    assert daily[2] == 1 and daily[0] == pytest.approx(9572.5)
    # Startingalready8%down, small additionalloss reaches9.5%staticbefore5%daily.
    tm[0, 2] = .04
    marks[0, 0] = [0, 0, -1200, -1200]
    static = run(dm, tm, marks, policy, balance=9200.)
    assert static[2] in (2, 3)


def test_target_needs_flat_and_minimum_trading_days():
    dm, tm, marks = fixture()
    policy = spec(**{'0': 1., '10': 0})
    tm[0, 12] = 2000
    marks[0, 0] = [0, 2000, 0, 2000]
    enough = run(dm, tm, marks, policy, days=3)
    too_few = run(dm, tm, marks, policy, days=2)
    assert enough[5] == 1 and enough[4] == 1
    assert too_few[5] == 0
    # Strong floatingprofit alone does not pass when realizedexit is belowtarget.
    tm[0, 12] = 100
    floating_only = run(dm, tm, marks, policy, days=3)
    assert floating_only[5] == 0


def test_zero_duration_close_is_flat_and_can_complete_phase():
    dm, tm, marks = fixture(minutes=1)
    policy = spec(**{'0': 1., '10': 0})
    tm[0, 12] = 2000
    result = run(dm, tm, marks, policy, days=3)
    assert result[0] == pytest.approx(11900.) and result[5] == 1


@pytest.mark.parametrize('poison', [True, None, float('nan'), float('inf'), '10000'])
def test_bad_scalar_is_rejected_before_jit(poison):
    dm, tm, marks = fixture()
    with pytest.raises(ValueError):
        validate_event_inputs(0, poison, 10000., spec(), 1., dm, tm, marks.ravel())


def test_unknown_or_missing_quote_path_cannot_be_reported_flat_and_safe():
    dm, tm, marks = fixture()
    tm[0, 13] = 0
    with pytest.raises(ValueError, match='Unknown quote'):
        validate_event_inputs(0, 10000., 10000., spec(), 1., dm, tm, marks.ravel())
    result = replay_event_day(0, 10000., 10000., spec(), 1., dm, tm, marks.ravel())
    assert result[2] == 4 and result[4] == 0 and np.isnan(result[1])
    tm[0, 13] = 1
    marks[0, 0, 0] = np.nan
    with pytest.raises(ValueError, match='Non-finite'):
        validate_event_inputs(0, 10000., 10000., spec(), 1., dm, tm, marks.ravel())
