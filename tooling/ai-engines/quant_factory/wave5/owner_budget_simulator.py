"""Shared-market wallet replay with package and risk policy bound to each account.

This is an offline decision model on consumed Development tapes, not broker execution.
The original Wave 5 kernel and published results are deliberately left intact.
"""

from __future__ import annotations

import numpy as np
from numba import njit

from quant_factory.wave5.spectrum_mc_kernel import _select_dp_tier_idx

RESULT_FIELDS = (
    "net24",
    "net36",
    "withdrawn",
    "fees",
    "payouts",
    "refunds",
    "pay1_day",
    "stopped",
    "cash_error",
    "tickets",
    "funded_breaches",
    "max_base",
    "max_scaled",
    "first_day_fees",
    "funded_day",
    "withdrawn24",
    "payout24",
    "fees24",
)


@njit(cache=False, nogil=True)
def replay_wallet(
    indices,
    nets,
    dds,
    flags,
    contracts,
    policies,
    dp,
    plan,
    bankroll,
    sale,
    opening,
    reinvest,
    reserve_retry,
    scaling=True,
):
    """Replay a fixed repeating package/risk plan with at most two simultaneous exams.

    Sale applies only to tickets actually purchased on day zero. All subsequent
    purchases and retry reserves use regular fees. All accounts share indices[b,d].
    opening: 0=one exam, 1=second after P2/funded, 2=parallel exams.
    """
    n_paths, horizon = indices.shape
    result = np.zeros((n_paths, 18))
    max_slots = 12
    for b in range(n_paths):
        stage = np.zeros(max_slots, dtype=np.int8)
        variant = np.zeros(max_slots, dtype=np.int32)
        balance = np.zeros(max_slots)
        current_cap = np.zeros(max_slots)
        traded = np.zeros(max_slots, dtype=np.int32)
        cycle = np.zeros(max_slots, dtype=np.int32)
        scale_days = np.zeros(max_slots, dtype=np.int32)
        scale_profit = np.zeros(max_slots)
        scale_paid = np.zeros(max_slots, dtype=np.int32)
        fee_paid = np.zeros(max_slots)
        refunded = np.zeros(max_slots, dtype=np.int8)
        cash, withdrawn, fees, payouts, refunds = bankroll, 0.0, 0.0, 0.0, 0.0
        purchases, cooldown = 0, -1
        pay1, first_funded = -1, -1
        max_base, max_scaled, fn_breaches = 0.0, 0.0, 0
        first_fees = 0.0
        stopped = 0
        net24, out24, pay24, fee24 = 0.0, 0.0, 0.0, 0.0
        for day in range(horizon):
            active = 0
            exams = 0
            base_used = 0.0
            gated = False
            freeze = False
            for s in range(max_slots):
                if stage[s] > 0:
                    active += 1
                    base_used += contracts[variant[s], 0]
                    if stage[s] < 3:
                        exams += 1
                    if stage[s] >= 2:
                        gated = True
                    if stage[s] == 3 and balance[s] < current_cap[s] * 0.97:
                        freeze = True
            limit = 1 if opening == 0 else 2
            if day >= cooldown and not freeze:
                for s in range(max_slots):
                    if stage[s] > 0 or exams >= limit:
                        continue
                    if opening == 1 and exams > 0 and not gated:
                        break
                    v = plan[purchases % len(plan)]
                    c = contracts[v]
                    price = c[2] if sale and day == 0 else c[1]
                    payment = price * (1 + c[3])
                    next_v = plan[(purchases + 1) % len(plan)]
                    keep_reserve = reserve_retry and (active > 0 or purchases == 0)
                    reserve = contracts[next_v, 1] * (1 + contracts[next_v, 3]) if keep_reserve else 0.0
                    if cash + 1e-9 < payment + reserve or base_used + c[0] > 400000 + 1e-6:
                        break
                    cash -= payment
                    fees += payment
                    if day == 0:
                        first_fees += payment
                    variant[s] = v
                    stage[s], balance[s], current_cap[s] = 1, c[0], c[0]
                    traded[s], cycle[s], scale_days[s], scale_paid[s] = 0, 0, 0, 0
                    fee_paid[s], refunded[s], scale_profit[s] = price, 0, 0.0
                    purchases += 1
                    exams += 1
                    active += 1
                    base_used += c[0]
            if active == 0:
                if day < cooldown:
                    if day + 1 == min(504, horizon):
                        net24, out24, pay24, fee24 = cash + withdrawn - bankroll, withdrawn, payouts, fees
                    continue
                stopped = 1
                if day < 504:
                    net24, out24, pay24, fee24 = cash + withdrawn - bankroll, withdrawn, payouts, fees
                break
            src = indices[b, day]
            for s in range(max_slots):
                st = stage[s]
                if st == 0:
                    continue
                v = variant[s]
                c, p = contracts[v], policies[v]
                cap = current_cap[s]
                equity_frac = (balance[s] - cap) / cap
                drawdown = max(0.0, -equity_frac)
                reg_frac = 1.0
                phase = st - 1
                if st < 3:
                    if p[0] == 1:
                        tiers = dp[v, phase]
                        ti = _select_dp_tier_idx(equity_frac * 100, tiers[:, 0], tiers[:, 1], tiers[:, 2], 6)
                    elif drawdown >= p[7] - 1e-12:
                        ti, reg_frac = 3, p[8]
                    elif drawdown >= p[5] - 1e-12:
                        ti, reg_frac = 2, p[6]
                    elif p[st] > 0 and equity_frac >= c[5 + st] * p[st] - 1e-12:
                        ti, reg_frac = 1, p[2 + st]
                    else:
                        ti = 0
                    daily_cut, static_cut = p[8 + st], p[10 + st]
                else:
                    ti = 2 if drawdown >= p[15] - 1e-12 else (1 if drawdown >= p[14] - 1e-12 else 0)
                    daily_cut, static_cut = p[16], p[17]
                scale = cap / c[0]
                if st < 3 and p[0] == 0 and p[13] == 1:
                    headroom = max(0.0, static_cut - drawdown)
                    taper = 1.0
                    if headroom < 0.035:
                        taper = min(taper, max(0.25, headroom / 0.035))
                    if equity_frac > 0:
                        remain = max(0.0, c[5 + st] - equity_frac) / c[5 + st]
                        if remain < 0.35:
                            taper = min(taper, max(0.35, remain / 0.35))
                    if taper < reg_frac:
                        scale *= taper / reg_frac
                net = nets[phase, v, ti, src] * scale
                dd = dds[phase, v, ti, src] * scale
                daily_floor = balance[s] - cap * c[8]
                firm_floor = cap * (1 - c[9])
                day_min = balance[s] - dd
                breach = day_min < daily_floor - 1e-9 or day_min < firm_floor - 1e-9
                ea_floor = cap * (1 - static_cut)
                if not breach:
                    kill_daily = dd > cap * daily_cut
                    kill_static = balance[s] > ea_floor + 1e-9 and day_min <= ea_floor + 1e-9
                    if kill_daily or kill_static:
                        effective_dd = dd
                        if kill_daily:
                            effective_dd = min(effective_dd, cap * (daily_cut + 0.002))
                        if kill_static:
                            effective_dd = min(effective_dd, max(0.0, balance[s] - ea_floor + cap * 0.002))
                        net = min(net, -effective_dd)
                        day_min = balance[s] - effective_dd
                        breach = day_min < daily_floor - 1e-9 or day_min < firm_floor - 1e-9
                if breach:
                    stage[s] = 0
                    if st < 3:
                        cooldown = max(cooldown, day + 6)
                    else:
                        fn_breaches += 1
                    continue
                balance[s] += net
                # An internal static stop retires this ticket; it cannot trade on
                # below its own floor just because the firm floor is still lower.
                if balance[s] <= ea_floor + 1e-9:
                    stage[s] = 0
                    if st < 3:
                        cooldown = max(cooldown, day + 6)
                    else:
                        fn_breaches += 1
                    continue
                if flags[phase, v, ti, src] != 0:
                    traded[s] += 1
                if st < 3:
                    if balance[s] >= cap * (1 + c[5 + st]) - 1e-9 and traded[s] >= c[10]:
                        stage[s] += 1
                        balance[s], traded[s] = cap, 0
                        if st == 2 and first_funded < 0:
                            first_funded = day + 1
                else:
                    cycle[s] += 1
                    scale_days[s] += 1
                    scale_profit[s] += net
                    if cycle[s] >= c[13]:
                        profit = balance[s] - cap
                        split = c[12] if cap > c[0] + 1e-6 else c[11]
                        if profit > 0 and profit * split >= c[14] - 1e-9:
                            incoming = profit * split * (1 - c[4])
                            payouts += incoming
                            if refunded[s] == 0:
                                refund = fee_paid[s] * c[5]
                                incoming += refund
                                refunds += refund
                                refunded[s] = 1
                            room = 3 * np.max(contracts[plan, 1] * (1 + contracts[plan, 3])) - cash
                            to_cash = min(incoming * reinvest, max(0.0, room))
                            cash += to_cash
                            withdrawn += incoming - to_cash
                            balance[s] = cap
                            scale_paid[s] += 1
                            if pay1 < 0:
                                pay1 = day + 1
                        cycle[s] = 0
                    if scaling and scale_days[s] >= 84:
                        if scale_profit[s] >= cap * 0.10 - 1e-9 and scale_paid[s] >= 2 and balance[s] >= cap - 1e-9:
                            used = np.sum(current_cap * (stage == 3))
                            grant = min(c[0] * 0.25, max(0.0, 2000000 - used))
                            current_cap[s] += grant
                            balance[s] += grant
                        scale_days[s], scale_profit[s], scale_paid[s] = 0, 0.0, 0
            base = 0.0
            scaled = 0.0
            for s in range(max_slots):
                if stage[s] == 3:
                    base += contracts[variant[s], 0]
                    scaled += current_cap[s]
            max_base, max_scaled = max(max_base, base), max(max_scaled, scaled)
            if day + 1 == min(504, horizon):
                net24, out24, pay24, fee24 = cash + withdrawn - bankroll, withdrawn, payouts, fees
        wealth = cash + withdrawn
        error = abs(wealth - (bankroll - fees + payouts + refunds))
        result[b] = np.array(
            (
                net24,
                wealth - bankroll,
                withdrawn,
                fees,
                payouts,
                refunds,
                pay1,
                stopped,
                error,
                purchases,
                fn_breaches,
                max_base,
                max_scaled,
                first_fees,
                first_funded,
                out24,
                pay24,
                fee24,
            )
        )
    return result


def validate_replay_inputs(indices, arrays, plan, bankroll, sale, opening, reinvest, reserve_retry) -> None:
    """Validate before the JIT boundary; assertions must not be the input guard."""
    if isinstance(bankroll, bool) or not np.isfinite(bankroll) or bankroll <= 0:
        raise ValueError("Bankroll must be a finite positive amount")
    if (
        type(sale) is not bool
        or type(reserve_retry) is not bool
        or type(opening) is not int
        or opening not in (0, 1, 2)
    ):
        raise ValueError("Invalid wallet controls")
    if isinstance(reinvest, bool) or not np.isfinite(reinvest) or not 0 <= reinvest <= 1:
        raise ValueError("Invalid reinvestment fraction")
    if indices.ndim != 2 or indices.dtype.kind not in "iu" or not indices.size or np.min(indices) < 0:
        raise ValueError("Invalid market path indices")
    if plan.ndim != 1 or not 1 <= len(plan) <= 2 or plan.dtype.kind not in "iu":
        raise ValueError("Invalid purchase plan")
    c, p, dp, nets, dds, flags = arrays
    if c.shape[1:] != (15,) or p.shape != (len(c), 18) or dp.shape != (len(c), 2, 6, 3):
        raise ValueError("Invalid contract/policy shapes")
    if nets.ndim != 4 or nets.shape[:3] != (3, len(c), 6) or dds.shape != nets.shape or flags.shape != nets.shape:
        raise ValueError("Invalid account tape shapes")
    if np.max(indices) >= nets.shape[-1] or np.min(plan) < 0 or np.max(plan) >= len(c):
        raise ValueError("Array index outside approved tapes")
    if not all(np.isfinite(a).all() for a in arrays) or np.min(dds) < 0 or np.any(c[:, :3] <= 0):
        raise ValueError("Poisoned account tapes")
    if (
        np.any(c[:, 3:6] < 0)
        or np.any(c[:, 3:6] > 1)
        or np.any(c[:, 6:10] <= 0)
        or np.any(c[:, 6:10] >= 1)
        or np.any(c[:, 8] >= c[:, 9])
        or np.any(c[:, 10] < 1)
        or np.any(c[:, 10] != np.floor(c[:, 10]))
        or np.any(c[:, 11:13] <= 0)
        or np.any(c[:, 11:13] > 1)
        or np.any(c[:, 12] < c[:, 11])
        or np.any(c[:, 13] < 1)
        or np.any(c[:, 14] < 0)
    ):
        raise ValueError("Invalid fee, target, loss or payout contract")
    if (
        np.any((p[:, 0] != 0) & (p[:, 0] != 1))
        or np.any((p[:, 13] != 0) & (p[:, 13] != 1))
        or np.any(p[:, 1:9] < 0)
        or np.any(p[:, 1:9] > 1)
        or np.any(p[:, 9:13] <= 0)
        or np.any(p[:, 9:13] > 1)
        or np.any(p[:, 14:] <= 0)
        or np.any(p[:, 14:] > 1)
        or np.any((flags != 0) & (flags != 1))
    ):
        raise ValueError("Invalid per-account risk policy or activity flag")
