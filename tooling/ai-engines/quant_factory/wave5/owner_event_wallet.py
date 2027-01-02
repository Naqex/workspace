"""Owner cash lifecycle around event-level, flat-confirmed account replay.

Signal/risk state is evaluated by ``replay_event_day`` before lot rounding.
This module only buys tickets, changes account phases and allocates actual
modeled cash receipts. It never scales a precomputed daily PnL tape.
"""

from __future__ import annotations

import math

import numpy as np
from numba import njit

from quant_factory.wave5.owner_event_kernel import replay_event_day, validate_event_inputs


@njit(cache=True, nogil=True)
def _replay_event_wallet(
    indices,
    contracts,
    profiles,
    day_meta,
    trade_meta,
    marks,
    initial_variant,
    next_variant,
    bankroll,
    initial_tickets,
    initial_sale_tickets,
    exam_cap,
    timing,
    reinvest,
    recoup,
    friction,
    reuse_identical_accounts=True,
    max_loss_usd=0.0,
):
    n_paths, horizon = indices.shape
    values = np.zeros((n_paths, 18))
    monthly = np.zeros((n_paths, 36, 4))
    extra = np.zeros((n_paths, 4))
    first_contract = contracts[initial_variant]
    next_contract = contracts[next_variant]
    loss_floor = bankroll - max_loss_usd if max_loss_usd > 0.0 else 0.0
    cash_ceiling = 3.0 * max(
        first_contract[1] * (1.0 + first_contract[3]),
        next_contract[1] * (1.0 + next_contract[3]),
    )

    for b in range(n_paths):
        stage = np.zeros(12, dtype=np.int8)
        variant = np.zeros(12, dtype=np.int32)
        balance = np.zeros(12)
        capital = np.zeros(12)
        traded_days = np.zeros(12, dtype=np.int32)
        cycle_days = np.zeros(12, dtype=np.int32)
        scale_days = np.zeros(12, dtype=np.int32)
        scale_profit = np.zeros(12)
        scale_paid = np.zeros(12, dtype=np.int32)
        fee_paid = np.zeros(12)
        refunded = np.zeros(12, dtype=np.int8)
        cash, withdrawn, fees, payouts, refunds = bankroll, 0.0, 0.0, 0.0, 0.0
        profit_withdrawn = 0.0
        worst_wealth = 0.0
        first_payout, first_funded, break_even_day = -1, -1, -1
        purchases, cooldown, funded_breaches, stopped = 0, -1, 0, 0
        max_base, max_scaled, first_fees, dayzero_purchases = 0.0, 0.0, 0.0, 0
        net24, out24, pay24, fee24 = 0.0, 0.0, 0.0, 0.0
        last_day = 0

        for day in range(horizon):
            last_day = day
            if day > 0 and day % 21 == 0:
                mi = day // 21 - 1
                monthly[b, mi, 0] = cash + withdrawn - bankroll
                monthly[b, mi, 1] = profit_withdrawn
                monthly[b, mi, 2] = fees
                monthly[b, mi, 3] = withdrawn

            active, exams, base_used = 0, 0, 0.0
            p2_or_funded, freeze = False, False
            for s in range(12):
                if stage[s] > 0:
                    active += 1
                    base_used += contracts[variant[s], 0]
                    if stage[s] < 3:
                        exams += 1
                    if stage[s] >= 2:
                        p2_or_funded = True
                    if stage[s] == 3 and balance[s] < capital[s] * 0.97:
                        freeze = True

            limit = initial_tickets if day == 0 else exam_cap
            if day >= cooldown and not freeze:
                for s in range(12):
                    if stage[s] > 0 or exams >= limit:
                        continue
                    if day > 0:
                        if timing == 1 and exams > 0 and not p2_or_funded:
                            break
                        if timing == 2 and active > 0 and first_payout < 0 and purchases > 0:
                            break
                    v = initial_variant if first_payout < 0 else next_variant
                    c = contracts[v]
                    sale_ticket = day == 0 and purchases < initial_sale_tickets
                    price = c[2] if sale_ticket else c[1]
                    payment = price * (1.0 + c[3])
                    if cash + 1e-9 < payment or base_used + c[0] > 400000.0 + 1e-6:
                        break
                    # Settled cash and withdrawals count toward recovery; funded
                    # account equity cannot finance a ticket or offset this stop.
                    if cash + withdrawn - payment < loss_floor - 1e-9:
                        break
                    cash -= payment
                    fees += payment
                    worst_wealth = min(worst_wealth, cash + withdrawn - bankroll)
                    if day == 0:
                        first_fees += payment
                        dayzero_purchases += 1
                    variant[s] = v
                    stage[s], balance[s], capital[s] = 1, c[0], c[0]
                    traded_days[s], cycle_days[s] = 0, 0
                    scale_days[s], scale_profit[s], scale_paid[s] = 0, 0.0, 0
                    fee_paid[s], refunded[s] = price, 0
                    purchases += 1
                    exams += 1
                    active += 1
                    base_used += c[0]

            if active == 0:
                if day < cooldown:
                    if day + 1 == min(504, horizon):
                        net24 = cash + withdrawn - bankroll
                        out24, pay24, fee24 = withdrawn, payouts, fees
                    continue
                stopped = 1
                if day < 504:
                    net24 = cash + withdrawn - bankroll
                    out24, pay24, fee24 = withdrawn, payouts, fees
                break

            src = indices[b, day]
            seen = np.zeros(12, dtype=np.int8)
            seen_balance = np.zeros(12)
            seen_capital = np.zeros(12)
            seen_variant = np.zeros(12, dtype=np.int32)
            seen_stage = np.zeros(12, dtype=np.int8)
            seen_traded = np.zeros(12, dtype=np.int32)
            seen_outcome = np.zeros((12, 8))
            for s in range(12):
                st = stage[s]
                if st == 0:
                    continue
                v = variant[s]
                c = contracts[v]
                cap = capital[s]
                phase = profiles[v, st - 1]
                previous_balance = balance[s]
                matched = -1
                if reuse_identical_accounts:
                    for earlier in range(s):
                        if (
                            seen[earlier] == 1
                            and seen_balance[earlier] == previous_balance
                            and seen_capital[earlier] == cap
                            and seen_variant[earlier] == v
                            and seen_stage[earlier] == st
                            and seen_traded[earlier] == traded_days[s]
                        ):
                            matched = earlier
                            break
                if matched >= 0:
                    observed = seen_outcome[matched]
                else:
                    observed = replay_event_day(
                        src, previous_balance, cap, phase, friction,
                        day_meta, trade_meta, marks, traded_days[s], int(c[10]),
                    )
                seen[s] = 1
                seen_balance[s], seen_capital[s] = previous_balance, cap
                seen_variant[s], seen_stage[s], seen_traded[s] = v, st, traded_days[s]
                seen_outcome[s] = observed
                for j in range(8):
                    if not np.isfinite(observed[j]):
                        raise ValueError("Non-finite event account outcome")
                status = int(observed[2])
                if status == 4 or status < 0 or status > 4 or observed[2] != status:
                    raise ValueError("Invalid event data; wallet replay is not publishable")
                if observed[4] != 1.0:
                    raise ValueError("Account remained non-flat; no synthetic phase or payout close")
                if observed[3] < 0.0 or observed[3] != int(observed[3]):
                    raise ValueError("Invalid event trade count")
                balance[s] = observed[0]
                net = balance[s] - previous_balance
                if observed[3] > 0:
                    traded_days[s] += 1
                static_floor = cap * (1.0 - phase[9] / 100.0)
                if status == 2 or status == 3 or balance[s] <= static_floor + 1e-9:
                    stage[s] = 0
                    if st < 3:
                        cooldown = max(cooldown, day + 6)
                    else:
                        funded_breaches += 1
                    continue

                if st < 3:
                    if observed[5] == 1.0:
                        if balance[s] < cap * (1.0 + c[5 + st]) - 1e-7 or traded_days[s] < c[10]:
                            raise ValueError("Unproved phase transition")
                        stage[s] += 1
                        balance[s], traded_days[s] = cap, 0
                        if st == 2 and first_funded < 0:
                            first_funded = day + 1
                    elif observed[5] != 0.0:
                        raise ValueError("Invalid flat phase-pass witness")
                else:
                    if observed[5] != 0.0:
                        raise ValueError("Funded account cannot pass an evaluation target")
                    cycle_days[s] += 1
                    scale_days[s] += 1
                    scale_profit[s] += net
                    if cycle_days[s] >= c[13]:
                        profit = balance[s] - cap
                        split = c[12] if cap > c[0] + 1e-6 else c[11]
                        if profit > 0.0 and profit * split >= c[14] - 1e-9:
                            profit_cash = profit * split * (1.0 - c[4])
                            incoming = profit_cash
                            payouts += profit_cash
                            if refunded[s] == 0:
                                refund = fee_paid[s] * c[5]
                                incoming += refund
                                refunds += refund
                                refunded[s] = 1
                            room = max(0.0, cash_ceiling - cash)
                            recovery = max(0.0, fees - withdrawn) if recoup else 0.0
                            to_cash = min(max(0.0, incoming - recovery) * reinvest, room)
                            cash += to_cash
                            withdrawn += incoming - to_cash
                            profit_withdrawn += profit_cash * (incoming - to_cash) / incoming
                            balance[s] = cap
                            scale_paid[s] += 1
                            if first_payout < 0:
                                first_payout = day + 1
                            if break_even_day < 0 and cash + withdrawn >= bankroll - 1e-9:
                                break_even_day = day + 1
                        cycle_days[s] = 0
                    if scale_days[s] >= 84:
                        if scale_profit[s] >= cap * 0.10 - 1e-9 and scale_paid[s] >= 2 and balance[s] >= cap - 1e-9:
                            used = 0.0
                            for other in range(12):
                                if stage[other] == 3:
                                    used += capital[other]
                            grant = min(c[0] * 0.25, max(0.0, 2000000.0 - used))
                            capital[s] += grant
                            balance[s] += grant
                        scale_days[s], scale_profit[s], scale_paid[s] = 0, 0.0, 0

            base, scaled = 0.0, 0.0
            for s in range(12):
                if stage[s] == 3:
                    base += contracts[variant[s], 0]
                    scaled += capital[s]
            max_base, max_scaled = max(max_base, base), max(max_scaled, scaled)
            if day + 1 == min(504, horizon):
                net24 = cash + withdrawn - bankroll
                out24, pay24, fee24 = withdrawn, payouts, fees

        for mi in range(last_day // 21, 36):
            monthly[b, mi, 0] = cash + withdrawn - bankroll
            monthly[b, mi, 1] = profit_withdrawn
            monthly[b, mi, 2] = fees
            monthly[b, mi, 3] = withdrawn
        extra[b] = np.array((worst_wealth, break_even_day, profit_withdrawn, dayzero_purchases))
        wealth = cash + withdrawn
        error = abs(wealth - (bankroll - fees + payouts + refunds))
        values[b] = np.array((
            net24, wealth - bankroll, withdrawn, fees, payouts, refunds,
            first_payout, stopped, error, purchases, funded_breaches,
            max_base, max_scaled, first_fees, first_funded,
            out24, pay24, fee24,
        ))
    return values, monthly, extra


def validate_wallet_inputs(
    indices, contracts, profiles, day_meta, trade_meta, marks,
    initial_variant, next_variant, bankroll, initial_tickets,
    initial_sale_tickets, exam_cap, timing, reinvest, recoup, friction,
    max_loss_usd=None,
):
    """Check cash/profile controls once before the compiled account loop."""
    integer_controls = (initial_variant, next_variant, initial_tickets, initial_sale_tickets, exam_cap, timing)
    if any(type(v) is not int for v in integer_controls):
        raise ValueError("Wallet integer controls cannot be bool or non-integer")
    if initial_tickets not in (1, 2) or not 0 <= initial_sale_tickets <= initial_tickets:
        raise ValueError("Invalid initial ticket/sale count")
    if exam_cap not in (1, 2, 3, 4, 6) or exam_cap < initial_tickets or timing not in (0, 1, 2):
        raise ValueError("Invalid exam cap or timing")
    if type(recoup) is not bool:
        raise ValueError("Recovery flag must be boolean")
    for value, name in ((bankroll, "bankroll"), (reinvest, "reinvest"), (friction, "friction")):
        if (
            isinstance(value, (bool, np.bool_))
            or not isinstance(value, (int, float, np.integer, np.floating))
            or not math.isfinite(value)
        ):
            raise ValueError(f"Invalid finite {name}")
    if bankroll <= 0.0 or not 0.0 <= reinvest <= 1.0 or friction < 1.0:
        raise ValueError("Cash/reinvestment/friction outside allowed range")
    if max_loss_usd is not None:
        if (
            isinstance(max_loss_usd, (bool, np.bool_))
            or not isinstance(max_loss_usd, (int, float, np.integer, np.floating))
            or not math.isfinite(max_loss_usd)
            or not 0.0 < max_loss_usd <= bankroll
        ):
            raise ValueError("Loss limit must be finite, positive and within bankroll")
    arrays = (indices, contracts, profiles, day_meta, trade_meta, marks)
    if any(not isinstance(a, np.ndarray) for a in arrays):
        raise ValueError("Expected admitted ndarray inputs")
    if indices.ndim != 2 or indices.dtype.kind not in "iu" or indices.shape[0] < 1 or not 1 <= indices.shape[1] <= 756:
        raise ValueError("Expected nonempty integer paths with at most756days")
    if contracts.ndim != 2 or contracts.shape[1] != 15 or contracts.dtype.kind != "f":
        raise ValueError("Invalid contract layout")
    if profiles.shape != (len(contracts), 3, 16) or profiles.dtype.kind != "f":
        raise ValueError("Invalid profile layout")
    if not 0 <= initial_variant < len(contracts) or not 0 <= next_variant < len(contracts):
        raise ValueError("Unknown contract variant")
    if not np.isfinite(contracts).all() or not np.isfinite(profiles).all():
        raise ValueError("Non-finite contract/profile")
    if (
        (profiles < 0.0).any()
        or (profiles[:, :, 0] <= 0.0).any()
        or (profiles[:, :, 1] >= 1.0).any()
        or not np.isin(profiles[:, :, 10], (0.0, 1.0)).all()
        or (profiles[:, :, 8:10] <= 0.0).any()
        or (profiles[:, :, 11:] <= 0.0).any()
    ):
        raise ValueError("Invalid event risk profile")
    if np.min(indices) < 0 or np.max(indices) >= len(day_meta):
        raise ValueError("Day index outside admitted data")
    if contracts[initial_variant, 0] != 10000.0:
        raise ValueError("Expected initial10K contract")
    if not np.array_equal(profiles[initial_variant], profiles[next_variant]):
        raise ValueError("Cannot change profile when upgrading package")
    for v in (initial_variant, next_variant):
        c = contracts[v]
        if np.any(c[:3] <= 0.0) or c[2] > c[1] or np.any(c[3:6] < 0.0) or np.any(c[3:6] > 1.0):
            raise ValueError("Invalid fee contract")
        if c[8] != 0.05 or c[9] != 0.10 or not 0.0 < c[7] < c[6] < 1.0:
            raise ValueError("Unsupported firm objectives")
        if not 0.0 < c[11] <= c[12] <= 1.0 or c[14] < 0.0:
            raise ValueError("Invalid payout contract")
        if c[10] < 1.0 or c[10] != int(c[10]) or c[13] < 1.0 or c[13] != int(c[13]):
            raise ValueError("Trading/payout days must be positive integers")
        if (
            not np.isclose(profiles[v, 0, 1], c[6])
            or not np.isclose(profiles[v, 1, 1], c[7])
            or profiles[v, 2, 1] != 0.0
        ):
            raise ValueError("Phase targets differ from contract")
    c = contracts[initial_variant]
    initial_fee = (initial_sale_tickets * c[2] + (initial_tickets - initial_sale_tickets) * c[1]) * (1.0 + c[3])
    if bankroll + 1e-9 < initial_fee:
        raise ValueError("Cannot afford the complete initial ticket batch")
    if max_loss_usd is not None and initial_fee > max_loss_usd + 1e-9:
        raise ValueError("Initial ticket batch exceeds owner cash loss limit")


def replay_event_wallet(
    indices, contracts, profiles, day_meta, trade_meta, marks,
    initial_variant, next_variant, bankroll, initial_tickets,
    initial_sale_tickets, exam_cap, timing, reinvest, recoup, friction,
    max_loss_usd=None,
):
    validate_wallet_inputs(
        indices, contracts, profiles, day_meta, trade_meta, marks,
        initial_variant, next_variant, bankroll, initial_tickets,
        initial_sale_tickets, exam_cap, timing, reinvest, recoup, friction,
        max_loss_usd,
    )
    # Admit price/metadata once here, never once per account/day. Batch callers
    # may use the compiled function after this same full admission has passed.
    c = contracts[initial_variant]
    validate_event_inputs(
        int(indices[0, 0]), c[0], c[0], profiles[initial_variant, 0], friction,
        day_meta, trade_meta, marks, 0, int(c[10]),
    )
    return _replay_event_wallet(
        indices, contracts, profiles, day_meta, trade_meta, marks,
        initial_variant, next_variant, bankroll, initial_tickets,
        initial_sale_tickets, exam_cap, timing, reinvest, recoup, friction,
        max_loss_usd=0.0 if max_loss_usd is None else float(max_loss_usd),
    )
