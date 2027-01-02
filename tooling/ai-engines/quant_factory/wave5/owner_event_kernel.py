"""Offline event-level sizing from the v1.03 EA's arithmetic contract.

Quotes are supplied, already admitted historical M1 mark paths. This module has
no data loader, broker calls or execution authority. OHLC extremes are evaluated
adverse-first; simultaneous extrema and synchronous close acknowledgements are
declared conservative model assumptions, not observed tick fills.
"""

from __future__ import annotations

import math
from numbers import Real

import numpy as np
from numba import njit


@njit(cache=True)
def phase_risk_multiplier(daily_dd_pct, static_dd_pct, profit_pct, phase_spec):
    """Numeric subset of ComputePhaseRiskMultiplierV103, equity-lock basis0."""
    base = phase_spec[0]
    mult = base
    if static_dd_pct >= phase_spec[6]:
        mult = min(mult, base * phase_spec[7])
    elif static_dd_pct >= phase_spec[4]:
        mult = min(mult, base * phase_spec[5])
    elif phase_spec[2] > 0.0 and profit_pct >= phase_spec[2]:
        mult = min(mult, phase_spec[3])
    daily_headroom = max(0.0, phase_spec[8] - daily_dd_pct)
    if daily_headroom < 2.0:
        mult = min(mult, base * max(0.25, daily_headroom / 2.0))
    if phase_spec[10] == 1.0:
        static_headroom = max(0.0, phase_spec[9] - static_dd_pct)
        taper = 1.0
        if static_headroom < 3.5:
            taper = min(taper, max(0.25, static_headroom / 3.5))
        target_pct = phase_spec[1] * 100.0
        if target_pct > 0.0 and profit_pct > 0.0:
            remaining_fraction = max(0.0, target_pct - profit_pct) / target_pct
            if remaining_fraction < 0.35:
                taper = min(taper, max(0.35, remaining_fraction / 0.35))
        mult = min(mult, base * taper)
    return max(0.0, mult)


@njit(cache=True)
def round_volume_down(raw_lots, step, minimum, maximum):
    """v1.03 order: floor to step, reject below min, clamp max."""
    if raw_lots <= 0.0 or step <= 0.0:
        return 0.0
    digits = 0
    for candidate in range(9):
        if abs(round(step, candidate) - step) < 1e-9:
            digits = candidate
            break
    lots = round(math.floor((raw_lots + 1e-9) / step) * step, digits)
    if lots < minimum:
        return 0.0
    return round(min(lots, maximum), digits)


@njit(cache=True)
def _invalid_day(balance):
    return np.array((balance, np.nan, 4.0, 0.0, 0.0, 0.0, np.nan, 0.0))


@njit(cache=True)
def _equity_mark(balance, lots, trade_start, count, minute, component, marks_start, trade_meta, marks, friction):
    equity = balance
    for j in range(count):
        if lots[j] <= 0.0:
            continue
        pos = marks_start + (minute * count + j) * 4
        if component == 1:
            mark = min(marks[pos + 1], marks[pos + 2])
        elif component == 2:
            mark = max(marks[pos + 1], marks[pos + 2])
        else:
            mark = marks[pos + component]
        equity += lots[j] * (mark - (friction - 1.0) * trade_meta[trade_start + j, 7])
    return equity


@njit(cache=True)
def _adverse_and_close(balance, lots, trade_start, count, minute, marks_start, trade_meta, marks, friction):
    adverse, close = balance, balance
    for j in range(count):
        if lots[j] <= 0.0:
            continue
        pos = marks_start + (minute * count + j) * 4
        extra_cost = (friction - 1.0) * trade_meta[trade_start + j, 7]
        adverse += lots[j] * (min(marks[pos + 1], marks[pos + 2]) - extra_cost)
        close += lots[j] * (marks[pos + 3] - extra_cost)
    return adverse, close


@njit(cache=True)
def _stop_status(equity, day_anchor, capital, phase_spec):
    daily_pct = max(0.0, (day_anchor - equity) / capital * 100.0)
    static_pct = max(0.0, (capital - equity) / capital * 100.0)
    # The quote can gap beyond both internal and firm barriers. Do not cap it
    # back to a favourable internal threshold after observing the actual loss.
    if daily_pct >= 5.0 or static_pct >= 10.0:
        return 3
    if static_pct >= phase_spec[9]:
        return 2
    if daily_pct >= phase_spec[8]:
        return 1
    return 0


@njit(cache=True)
def _flat(lots):
    for value in lots:
        if value > 0.0:
            return False
    return True


@njit(cache=True)
def _passed(balance, capital, phase_spec, flat, prior_traded_days, accepted, minimum_days):
    return (
        phase_spec[1] > 0.0
        and flat
        and balance >= capital * (1.0 + phase_spec[1]) - 1e-9
        and prior_traded_days + (1 if accepted > 0 else 0) >= minimum_days
    )


@njit(cache=True)
def _replay_unchanged_interval(first, end, balance, day_anchor, capital, minimum_equity, lots, trade_start,
                               count, offset, phase_spec, trade_meta, marks, friction):
    # Between scheduled entry/exit events, volume/cash/caps cannot change.
    # Pack active indices once rather than visiting already closed intents at
    # every minute. Arithmetic order remains the original ascending intent order.
    active = np.empty(count, dtype=np.int64)
    nactive = 0
    for j in range(count):
        if lots[j] > 0.0:
            active[nactive] = j
            nactive += 1
    for minute in range(first, end):
        opened, adverse, close = balance, balance, balance
        for index in range(nactive):
            j = active[index]
            pos = offset + (minute * count + j) * 4
            extra = (friction - 1.0) * trade_meta[trade_start + j, 7]
            volume = lots[j]
            opened += volume * (marks[pos] - extra)
            adverse += volume * (min(marks[pos + 1], marks[pos + 2]) - extra)
            close += volume * (marks[pos + 3] - extra)
        for equity in (opened, adverse, close):
            if not math.isfinite(equity):
                return balance, minimum_equity, 4
            minimum_equity = min(minimum_equity, equity)
            stop = _stop_status(equity, day_anchor, capital, phase_spec)
            if stop:
                return equity, minimum_equity, stop
    return balance, minimum_equity, 0


@njit(cache=True, nogil=True)
def replay_event_day(
    day_idx,
    balance,
    capital,
    phase_spec,
    friction,
    day_meta,
    trade_meta,
    marks,
    prior_traded_days=0,
    min_trading_days=4,
):
    """Return balance,DD,status,accepted,flat,target,min-equity,rejected.

    Invalid local state has status4 and unknown DD/min-equity (NaN), never a
    synthetic safe/flat result. Batch callers must run validate_event_inputs
    once and reject status4 rather than treating it as an ordinary lost ticket.
    """
    if (
        day_idx < 0
        or day_idx >= len(day_meta)
        or not math.isfinite(balance)
        or not math.isfinite(capital)
        or balance <= 0.0
        or capital <= 0.0
        or not math.isfinite(friction)
        or friction < 1.0
        or prior_traded_days < 0
        or min_trading_days < 0
    ):
        return _invalid_day(balance)
    start, count, offset, minutes = day_meta[day_idx]
    if start < 0 or count < 0 or offset < 0 or minutes < 0 or start + count > len(trade_meta):
        return _invalid_day(balance)
    if offset + count * minutes * 4 > len(marks):
        return _invalid_day(balance)
    if count > 0 and minutes == 0:
        return _invalid_day(balance)
    for j in range(count):
        row = trade_meta[start + j]
        if (
            row[13] != 1.0
            or row[3] < 0
            or row[3] != int(row[3])
            or row[4] < row[3]
            or row[4] != int(row[4])
            or row[4] >= minutes
        ):
            return _invalid_day(balance)

    day_anchor = balance
    minimum_equity = balance
    accepted = 0
    rejected = 0
    lots = np.zeros(count)
    minute = 0
    while minute < minutes:
        # Closed trades become cash before another intent at the same open.
        for j in range(count):
            row = trade_meta[start + j]
            if lots[j] > 0.0 and minute >= int(row[4]):
                balance += lots[j] * (row[12] - (friction - 1.0) * row[7])
                lots[j] = 0.0

        equity = _equity_mark(balance, lots, start, count, minute, 0, offset, trade_meta, marks, friction)
        if not math.isfinite(equity):
            return _invalid_day(balance)
        minimum_equity = min(minimum_equity, equity)
        stop = _stop_status(equity, day_anchor, capital, phase_spec)
        if stop:
            # Acknowledgement is synchronous only in this historical fixture.
            return np.array((equity, max(0.0, day_anchor - minimum_equity), float(stop), float(accepted), 1.0,
                             0.0, minimum_equity, float(rejected)))
        if _passed(balance, capital, phase_spec, _flat(lots), prior_traded_days, accepted, min_trading_days):
            return np.array((balance, max(0.0, day_anchor - minimum_equity), 0.0, float(accepted), 1.0,
                             1.0, minimum_equity, float(rejected)))

        for j in range(count):
            row = trade_meta[start + j]
            if int(row[3]) != minute:
                continue
            # Recompute after every accepted entry: costs affect equity while
            # raw protective-SL exposure uses the EA's current balance basis.
            equity = _equity_mark(balance, lots, start, count, minute, 0, offset, trade_meta, marks, friction)
            daily_pct = max(0.0, (day_anchor - equity) / capital * 100.0)
            static_pct = max(0.0, (capital - equity) / capital * 100.0)
            profit_pct = max(0.0, (equity - capital) / capital * 100.0)
            mult = phase_risk_multiplier(daily_pct, static_pct, profit_pct, phase_spec)
            used_symbol = 0.0
            used_total = 0.0
            used_factors = np.zeros(6)
            used_margin = 0.0
            for i in range(count):
                if lots[i] <= 0.0:
                    continue
                previous = trade_meta[start + i]
                risk_pct = lots[i] * previous[6] / balance * 100.0
                used_total += risk_pct
                if previous[0] == row[0]:
                    used_symbol += risk_pct
                for factor in range(6):
                    used_factors[factor] += previous[14 + factor] * risk_pct
                used_margin += lots[i] * previous[8]
            remaining = min(max(0.0, phase_spec[11] - used_symbol), max(0.0, phase_spec[15] - used_total))
            for factor in range(6):
                if row[14 + factor] > 0.0:
                    factor_cap = phase_spec[12 + factor // 2]
                    remaining = min(remaining, max(0.0, factor_cap - used_factors[factor]))
            allowed_pct = min(row[2] * 100.0 * mult, remaining)
            if allowed_pct <= 0.01:
                rejected += 1
                continue
            risk_money = balance * allowed_pct / 100.0 * 0.95
            volume = round_volume_down(risk_money / row[6], row[10], row[9], row[11])
            free_margin = equity - used_margin
            if volume < row[9] or free_margin <= 0.0:
                rejected += 1
                continue
            required_margin = volume * row[8]
            max_margin = free_margin * 0.85
            if required_margin > max_margin:
                volume = round_volume_down(volume * max_margin / required_margin, row[10], row[9], row[11])
            if volume < row[9]:
                rejected += 1
                continue
            lots[j] = volume
            accepted += 1
            # Zero-duration/at-open exits are settled immediately, so another
            # intent at this same timestamp sees the confirmed updated balance.
            if int(row[4]) == minute:
                balance += volume * (row[12] - (friction - 1.0) * row[7])
                lots[j] = 0.0
            equity = _equity_mark(balance, lots, start, count, minute, 0, offset, trade_meta, marks, friction)
            if not math.isfinite(equity):
                return _invalid_day(balance)
            minimum_equity = min(minimum_equity, equity)
            stop = _stop_status(equity, day_anchor, capital, phase_spec)
            if stop:
                return np.array((equity, max(0.0, day_anchor - minimum_equity), float(stop), float(accepted), 1.0,
                                 0.0, minimum_equity, float(rejected)))
            if _passed(balance, capital, phase_spec, _flat(lots), prior_traded_days, accepted, min_trading_days):
                return np.array((balance, max(0.0, day_anchor - minimum_equity), 0.0, float(accepted), 1.0,
                                 1.0, minimum_equity, float(rejected)))

        # No entry/exit is modeled between components. Favourable=max(H,L)
        # cannot lower equity below adverse=min(H,L), and phase targets require
        # flatness. C must still be checked: FX-converted USD mark values can
        # place C slightly outside H/L even when the source price OHLC is valid.
        equity, close_equity = _adverse_and_close(
            balance, lots, start, count, minute, offset, trade_meta, marks, friction
        )
        if not math.isfinite(equity):
            return _invalid_day(balance)
        minimum_equity = min(minimum_equity, equity)
        stop = _stop_status(equity, day_anchor, capital, phase_spec)
        if stop:
            return np.array((equity, max(0.0, day_anchor - minimum_equity), float(stop), float(accepted), 1.0,
                             0.0, minimum_equity, float(rejected)))
        if not math.isfinite(close_equity):
            return _invalid_day(balance)
        minimum_equity = min(minimum_equity, close_equity)
        stop = _stop_status(close_equity, day_anchor, capital, phase_spec)
        if stop:
            return np.array((close_equity, max(0.0, day_anchor - minimum_equity), float(stop), float(accepted), 1.0,
                             0.0, minimum_equity, float(rejected)))
        if _flat(lots):
            next_entry = minutes
            for j in range(count):
                entry = int(trade_meta[start + j, 3])
                if entry > minute:
                    next_entry = min(next_entry, entry)
            minute = next_entry
        else:
            next_event = minutes
            for j in range(count):
                entry = int(trade_meta[start + j, 3])
                release = int(trade_meta[start + j, 4])
                if entry > minute:
                    next_event = min(next_event, entry)
                if lots[j] > 0.0 and release > minute:
                    next_event = min(next_event, release)
            balance, minimum_equity, stop = _replay_unchanged_interval(
                minute + 1, next_event, balance, day_anchor, capital, minimum_equity, lots, start, count,
                offset, phase_spec, trade_meta, marks, friction
            )
            if stop == 4:
                return _invalid_day(balance)
            if stop:
                return np.array((balance, max(0.0, day_anchor - minimum_equity), float(stop), float(accepted), 1.0,
                                 0.0, minimum_equity, float(rejected)))
            minute = next_event
    if not _flat(lots):
        return _invalid_day(balance)
    passed = _passed(balance, capital, phase_spec, True, prior_traded_days, accepted, min_trading_days)
    return np.array((balance, max(0.0, day_anchor - minimum_equity), 0.0, float(accepted), 1.0,
                     1.0 if passed else 0.0, minimum_equity, float(rejected)))


def _real(value, label, *, positive=False):
    if isinstance(value, (bool, np.bool_)) or not isinstance(value, Real) or not math.isfinite(float(value)):
        raise ValueError(f"Invalid {label}")
    if positive and value <= 0:
        raise ValueError(f"Nonpositive {label}")


def validate_event_inputs(day_idx, balance, capital, phase_spec, friction, day_meta, trade_meta, marks,
                          prior_traded_days=0, min_trading_days=4):
    """One-time strict admission before compiled replay; never repairs inputs."""
    for name, value in (("balance", balance), ("capital", capital), ("friction", friction)):
        _real(value, name, positive=True)
    for name, value in (("day_idx", day_idx), ("prior_traded_days", prior_traded_days),
                        ("min_trading_days", min_trading_days)):
        if isinstance(value, (bool, np.bool_)) or not isinstance(value, (int, np.integer)) or value < 0:
            raise ValueError(f"Invalid {name}")
    for name, arr in (("phase_spec", phase_spec), ("day_meta", day_meta), ("trade_meta", trade_meta), ("marks", marks)):
        if not isinstance(arr, np.ndarray) or arr.dtype.kind not in "fiu" or not np.isfinite(arr).all():
            raise ValueError(f"Non-finite or nonnumeric {name}")
    if friction < 1 or phase_spec.shape != (16,) or day_meta.ndim != 2 or day_meta.shape[1] != 4:
        raise ValueError("Invalid phase/day shape or stress factor")
    if day_meta.dtype.kind not in "iu" or trade_meta.ndim != 2 or trade_meta.shape[1] != 20 or marks.ndim != 1:
        raise ValueError("Invalid metadata shape/type")
    if day_idx >= len(day_meta):
        raise ValueError("Day outside admitted arrays")
    if (phase_spec < 0).any() or phase_spec[0] <= 0 or phase_spec[1] >= 1 or phase_spec[10] not in (0, 1):
        raise ValueError("Invalid phase parameters")
    if phase_spec[8] <= 0 or phase_spec[9] <= 0 or (phase_spec[11:] <= 0).any():
        raise ValueError("Missing risk barriers")
    for start, count, offset, minutes in day_meta:
        if min(start, count, offset, minutes) < 0 or start + count > len(trade_meta):
            raise ValueError("Metadata span outside trades")
        if offset + count * minutes * 4 > len(marks) or (count and not minutes):
            raise ValueError("Metadata span outside marks")
        rows = trade_meta[start:start + count]
        if not count:
            continue
        if (rows[:, 0] != np.floor(rows[:, 0])).any() or ((rows[:, 0] < 0) | (rows[:, 0] > 3)).any():
            raise ValueError("Invalid asset id")
        if not np.isin(rows[:, 1], (-1, 1)).all() or (rows[:, 2] <= 0).any() or (rows[:, 2] > 1).any():
            raise ValueError("Invalid direction/base risk")
        if (rows[:, 3:5] != np.floor(rows[:, 3:5])).any() or (rows[:, 3] < 0).any():
            raise ValueError("Invalid event index")
        if (rows[:, 4] < rows[:, 3]).any() or (rows[:, 4] >= minutes).any():
            raise ValueError("Unobserved release outside day")
        if (rows[:, 5:7] <= 0).any() or (rows[:, 7] < 0).any() or (rows[:, 8:12] <= 0).any():
            raise ValueError("Invalid price/SL/fee/margin/lot")
        if (rows[:, 9] > rows[:, 11]).any() or not np.isin(rows[:, 13], (0, 1)).all():
            raise ValueError("Invalid lot bounds or data state")
        if ((rows[:, 14:] < 0) | (rows[:, 14:] > 1)).any():
            raise ValueError("Invalid factor exposure")
    if trade_meta.shape[0] and (trade_meta[:, 13] != 1).any():
        raise ValueError("Unknown quote coverage must not become a safe replay")
