"""Bounded personal cashflow policies derived from the pinned wallet replay.

Only ticket admission and external cash allocation change; signals, phase sizing,
price tapes, risk stops, and account lifecycle remain the canonical implementation.
"""

from __future__ import annotations

import ast
import inspect
from functools import lru_cache

import numpy as np
from numba import njit

from quant_factory.wave5.owner_budget_simulator import replay_wallet, validate_replay_inputs

MONTHLY_FIELDS = ("net_owner_wealth", "cumulative_profit_withdrawn", "cumulative_fees", "cumulative_withdrawn")
EXTRA_FIELDS = ("worst_net_owner_wealth", "cash_break_even_day", "profit_withdrawn", "dayzero_purchases")


def personal_source() -> str:
    tree = ast.parse(inspect.getsource(replay_wallet.py_func))
    fn = tree.body[0]
    fn.name = "replay_personal_policy"
    fn.decorator_list = []
    for name, default in (("exam_cap", 1), ("timing", 0), ("recoup", False), ("single_sale", True)):
        fn.args.args.append(ast.arg(arg=name))
        fn.args.defaults.append(ast.Constant(value=default))
    hooks = dict.fromkeys(
        (
            "result",
            "start",
            "day",
            "limit",
            "gate",
            "variant",
            "next",
            "sale",
            "fee",
            "allocation",
            "withdraw",
            "end",
            "return",
        ),
        0,
    )

    def code(s):
        return ast.parse(s).body

    class Policy(ast.NodeTransformer):
        def visit_Assign(self, node):
            self.generic_visit(node)
            target = ast.unparse(node.targets[0])
            if target == "result":
                hooks["result"] += 1
                return [
                    node,
                    *code("monthly = np.zeros((n_paths, (horizon + 20) // 21, 4))\nextra = np.zeros((n_paths, 4))"),
                ]
            if target == "stopped" and ast.unparse(node.value) == "0":
                hooks["start"] += 1
                return [
                    node,
                    *code("profit_withdrawn = 0.0\nworst_wealth = 0.0\nbreak_even_day = -1\ndayzero_purchases = 0"),
                ]
            if target == "limit":
                hooks["limit"] += 1
                node.value = ast.parse(
                    "(1 if day == 0 else exam_cap) if single_sale else (1 if opening == 0 else 2)", mode="eval"
                ).body
            if target == "v" and ast.unparse(node.value) == "plan[purchases % len(plan)]":
                hooks["variant"] += 1
                node.value = ast.parse(
                    "(plan[0] if pay1 < 0 else plan[len(plan)-1]) if single_sale else plan[purchases % len(plan)]",
                    mode="eval",
                ).body
            if target == "next_v":
                hooks["next"] += 1
                node.value = ast.parse(
                    "(plan[0] if pay1 < 0 else plan[len(plan)-1]) if single_sale else plan[(purchases+1)%len(plan)]",
                    mode="eval",
                ).body
            if target == "price":
                hooks["sale"] += 1
                node.value = ast.parse(
                    "c[2] if sale and day == 0 and (not single_sale or purchases == 0) else c[1]", mode="eval"
                ).body
            if target == "to_cash":
                hooks["allocation"] += 1
                return [
                    *code("recovery = max(0.0, fees - withdrawn) if recoup else 0.0"),
                    *code("to_cash = min(max(0.0,incoming-recovery)*reinvest,max(0.0,room))"),
                ]
            if target == "wealth":
                hooks["end"] += 1
                return [
                    *code(
                        "for mi in range(day // 21, monthly.shape[1]):\n"
                        "    monthly[b, mi, 0] = cash + withdrawn - bankroll\n"
                        "    monthly[b, mi, 1] = profit_withdrawn\n"
                        "    monthly[b, mi, 2] = fees\n"
                        "    monthly[b, mi, 3] = withdrawn\n"
                        "extra[b, 0] = worst_wealth\nextra[b, 1] = break_even_day\n"
                        "extra[b, 2] = profit_withdrawn\nextra[b, 3] = dayzero_purchases"
                    ),
                    node,
                ]
            return node

        def visit_For(self, node):
            self.generic_visit(node)
            if ast.unparse(node.target) == "day":
                hooks["day"] += 1
                node.body[:0] = code(
                    "if day > 0 and day % 21 == 0:\n"
                    "    mi = day // 21 - 1\n"
                    "    monthly[b, mi, 0] = cash + withdrawn - bankroll\n"
                    "    monthly[b, mi, 1] = profit_withdrawn\n"
                    "    monthly[b, mi, 2] = fees\n"
                    "    monthly[b, mi, 3] = withdrawn"
                )
            return node

        def visit_If(self, node):
            self.generic_visit(node)
            if ast.unparse(node.test) == "opening == 1 and exams > 0 and (not gated)":
                hooks["gate"] += 1
                node.test = ast.parse(
                    "((timing == 1 and exams > 0 and not gated) or "
                    "(timing == 2 and active > 0 and pay1 < 0 and purchases > 0)) "
                    "if single_sale else (opening == 1 and exams > 0 and not gated)",
                    mode="eval",
                ).body
            return node

        def visit_AugAssign(self, node):
            self.generic_visit(node)
            target = ast.unparse(node.target)
            if target == "fees":
                hooks["fee"] += 1
                return [
                    node,
                    *code(
                        "worst_wealth = min(worst_wealth,cash+withdrawn-bankroll)\n"
                        "if day == 0:\n    dayzero_purchases += 1"
                    ),
                ]
            if target == "withdrawn":
                hooks["withdraw"] += 1
                return [
                    node,
                    *code(
                        "profit_only = profit * split * (1-c[4])\n"
                        "profit_withdrawn += profit_only * (incoming-to_cash) / incoming\n"
                        "if break_even_day < 0 and cash+withdrawn >= bankroll-1e-9:\n    break_even_day = day+1"
                    ),
                ]
            return node

        def visit_Return(self, node):
            if ast.unparse(node.value) != "result":
                raise ValueError("Unexpected canonical return")
            hooks["return"] += 1
            node.value = ast.Tuple(
                elts=[ast.Name(id=n, ctx=ast.Load()) for n in ("result", "monthly", "extra")], ctx=ast.Load()
            )
            return node

    tree = Policy().visit(tree)
    if any(v != 1 for v in hooks.values()):
        raise ValueError(f"Personal policy hook drift: {hooks}")
    return ast.unparse(ast.fix_missing_locations(tree)) + "\n"


@lru_cache(maxsize=1)
def personal_replay():
    namespace = dict(replay_wallet.py_func.__globals__)
    exec(compile(personal_source(), "<owner-personal-policy>", "exec"), namespace)
    return njit(cache=False, nogil=True)(namespace["replay_personal_policy"])


def validate_controls(indices, arrays, plan, bankroll, reinvest, exam_cap, timing, recoup):
    validate_replay_inputs(indices, arrays, plan, bankroll, True, 0, reinvest, False)
    if (
        type(exam_cap) is not int
        or exam_cap not in (1, 2, 3, 4, 6)
        or type(timing) is not int
        or timing not in (0, 1, 2)
    ):
        raise ValueError("Invalid personal admission controls")
    if type(recoup) is not bool or arrays[0][plan[0], 0] != 10000:
        raise ValueError("Expected one initial10K ticket and boolean recoup control")


def summarize(values, monthly, extra, fx):
    if not all(np.isfinite(a).all() for a in (values, monthly, extra)):
        raise ValueError("Non-finite personal output")
    if np.max(values[:, 8]) > 1e-6 or np.any(extra[:, 3] != 1) or np.any(np.diff(monthly[:, :, 1:], axis=1) < -1e-7):
        raise ValueError("Personal cashflow invariant failed")
    if np.any(monthly[:, :, 1] > monthly[:, :, 3] + 1e-7) or not np.allclose(
        monthly[:, -1, 0], values[:, 1], atol=1e-7, rtol=0
    ):
        raise ValueError("Withdrawal or wealth reconciliation failed")
    result = {
        "paths": len(values),
        "mean_fees_usd": float(values[:, 3].mean()),
        "mean_tickets": float(values[:, 9].mean()),
        "worst_loss_p90_usd": float(np.quantile(-extra[:, 0], 0.9)),
        "worst_loss_max_usd": float(np.max(-extra[:, 0])),
        "median36_usd": float(np.median(values[:, 1])),
        "mean36_usd": float(values[:, 1].mean()),
    }
    days = values[:, 6] * 365.2425 / 252
    result["first_payout_capped_days"] = float(
        np.median(np.where(values[:, 6] > 0, np.minimum(days, 1095.7275), 1095.7275))
    )
    result["first_payout_conditional_days"] = (
        float(np.median(days[values[:, 6] > 0])) if np.any(values[:, 6] > 0) else None
    )
    result["never_payout36_pct"] = float(100 * np.mean(values[:, 6] <= 0))
    for m in (6, 12, 24, 36):
        current = monthly[:, m - 1]
        prior = monthly[:, m - 7, 1] if m > 6 else 0.0
        average = (current[:, 1] - prior) / 6
        result[str(m)] = {
            "median_net_usd": float(np.median(current[:, 0])),
            "loss_pct": float(100 * np.mean(current[:, 0] <= 0)),
            "median_profit_withdrawn_usd": float(np.median(current[:, 1])),
            "median_trailing6_monthly_usd": float(np.median(average)),
            "p10_trailing6_monthly_usd": float(np.quantile(average, 0.1)),
            "monthly_ge3m_pct": float(100 * np.mean(average * fx >= 3e6)),
            "monthly_ge5m_pct": float(100 * np.mean(average * fx >= 5e6)),
            "payout_reached_pct": float(100 * np.mean((values[:, 6] > 0) & (values[:, 6] <= m * 21))),
            "cash_break_even_pct": float(100 * np.mean((extra[:, 1] > 0) & (extra[:, 1] <= m * 21))),
            "zero_profit_withdrawal_months_mean": float(
                np.mean(
                    np.diff(np.concatenate((np.zeros((len(values), 1)), monthly[:, :m, 1]), axis=1), axis=1) <= 1e-9
                )
                * m
            ),
        }
    return result
