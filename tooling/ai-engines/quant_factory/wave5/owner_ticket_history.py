"""Observe ticket histories without changing the pinned owner-wallet state machine."""

from __future__ import annotations

import ast
import inspect
from functools import lru_cache

import numpy as np
from numba import njit

from quant_factory.wave5.owner_budget_simulator import replay_wallet

FIELDS = ("status", "purchase_day", "pass_day", "retirement_day", "retirement_reason")
STATUSES = {
    0: "unused",
    1: "pending_p1",
    2: "pending_p2",
    3: "passed",
    4: "failed_p1",
    5: "failed_p2",
    6: "passed_then_lost",
}


def instrument_source(source: str) -> str:
    """Insert observation-only writes at exact state transitions; reject hook drift."""
    tree = ast.parse(source)
    function = tree.body[0]
    if not isinstance(function, ast.FunctionDef) or function.name != "replay_wallet":
        raise ValueError("Expected canonical replay_wallet function")
    function.name = "replay_wallet_with_history"
    function.decorator_list = []
    function.args.args.append(ast.arg(arg="ticket_capacity"))
    function.args.defaults.append(ast.Constant(value=0))
    hooks = {k: 0 for k in ("allocate", "slots", "purchase", "advance", "retire", "return")}

    def statements(text):
        return ast.parse(text).body

    class Recorder(ast.NodeTransformer):
        def visit_Assign(self, node):
            self.generic_visit(node)
            target = ast.unparse(node.targets[0])
            if target == "result":
                hooks["allocate"] += 1
                return [node, *statements("history = np.zeros((n_paths, ticket_capacity, 5), dtype=np.int16)")]
            if target == "refunded":
                hooks["slots"] += 1
                return [node, *statements("ticket_for_slot = np.full(max_slots, -1, dtype=np.int32)")]
            return node

        def visit_AugAssign(self, node):
            self.generic_visit(node)
            target = ast.unparse(node.target)
            if target == "purchases":
                hooks["purchase"] += 1
                return [
                    node,
                    *statements(
                        "if purchases > ticket_capacity:\n    raise ValueError('Ticket history capacity exceeded')\n"
                        "ticket_for_slot[s] = purchases - 1\n"
                        "history[b, purchases - 1, 0] = 1\n"
                        "history[b, purchases - 1, 1] = day + 1"
                    ),
                ]
            if target == "stage[s]":
                hooks["advance"] += 1
                return [
                    node,
                    *statements(
                        "history[b, ticket_for_slot[s], 0] = 2 if st == 1 else 3\n"
                        "if st == 2:\n    history[b, ticket_for_slot[s], 2] = day + 1"
                    ),
                ]
            return node

        def visit_If(self, node):
            self.generic_visit(node)
            first = node.body[0]
            if (
                isinstance(first, ast.Assign)
                and ast.unparse(first.targets[0]) == "stage[s]"
                and ast.unparse(first.value) == "0"
            ):
                hooks["retire"] += 1
                reason = 1 if ast.unparse(node.test) == "breach" else 2
                node.body[:0] = statements(
                    "history[b, ticket_for_slot[s], 0] = 4 if st == 1 else (5 if st == 2 else 6)\n"
                    "history[b, ticket_for_slot[s], 3] = day + 1\n"
                    f"history[b, ticket_for_slot[s], 4] = {reason}"
                )
            return node

        def visit_Return(self, node):
            if ast.unparse(node.value) != "result":
                raise ValueError("Unexpected canonical return")
            hooks["return"] += 1
            return ast.Return(
                value=ast.Tuple(
                    elts=[ast.Name(id="result", ctx=ast.Load()), ast.Name(id="history", ctx=ast.Load())], ctx=ast.Load()
                )
            )

    tree = Recorder().visit(tree)
    if hooks != {"allocate": 1, "slots": 1, "purchase": 1, "advance": 1, "retire": 2, "return": 1}:
        raise ValueError(f"Canonical history hooks changed: {hooks}")
    return ast.unparse(ast.fix_missing_locations(tree)) + "\n"


@lru_cache(maxsize=1)
def history_replay():
    source = instrument_source(inspect.getsource(replay_wallet.py_func))
    namespace = dict(replay_wallet.py_func.__globals__)
    exec(compile(source, "<owner-ticket-history>", "exec"), namespace)
    return njit(cache=False, nogil=True)(namespace["replay_wallet_with_history"])


def verify_history(history: np.ndarray, values: np.ndarray, horizon: int) -> None:
    if (
        history.ndim != 3
        or history.shape[2] != 5
        or history.dtype.kind not in "iu"
        or values.shape != (len(history), 18)
    ):
        raise ValueError("Invalid ticket history shape")
    status, opened, passed, ended, reason = (history[:, :, i] for i in range(5))
    used = status != 0
    won = (status == 3) | (status == 6)
    failed = (status == 4) | (status == 5)
    retired = failed | (status == 6)
    if np.any(status > 6) or np.any(status < 0) or np.any(history[~used] != 0):
        raise ValueError("Unknown history status or unused record")
    if np.any(used & ((opened < 1) | (opened > horizon))):
        raise ValueError("Invalid purchase day")
    if np.any(won & ((passed <= opened) | (passed > horizon))) or np.any((~won) & (passed != 0)):
        raise ValueError("Pass/pending history is inconsistent")
    if np.any(retired & ((ended < opened) | (ended > horizon))) or np.any((~retired) & ((ended != 0) | (reason != 0))):
        raise ValueError("Retirement/pending history is inconsistent")
    if np.any(retired & ~np.isin(reason, [1, 2])) or np.any((status == 6) & (ended <= passed)):
        raise ValueError("Invalid retirement reason or funded lifetime")
    if np.any((status == 5) & (ended <= opened)):
        raise ValueError("P2 retirement cannot precede P1 completion")
    if history.shape[1] > 1:
        if np.any(used[:, 1:] & (~used[:, :-1])) or np.any(used[:, 1:] & (opened[:, 1:] < opened[:, :-1])):
            raise ValueError("Purchase ordering or trace holes")
    if not np.array_equal(used.sum(axis=1), values[:, 9]) or not np.array_equal(
        (status == 6).sum(axis=1), values[:, 10]
    ):
        raise ValueError("Ticket/funded-loss accounting mismatch")
    earliest = (
        np.min(np.where(won, passed, horizon + 1), axis=1) if history.shape[1] else np.full(len(history), horizon + 1)
    )
    earliest = np.where(earliest > horizon, -1, earliest)
    if not np.array_equal(earliest, values[:, 14]) or np.any((values[:, 6] > 0) & (values[:, 6] <= earliest)):
        raise ValueError("Funded/payout timing mismatch")


def summarize_history(history: np.ndarray, values: np.ndarray, horizon: int) -> dict:
    verify_history(history, values, horizon)
    status = history[:, :, 0]
    passed, failed, pending = (
        (status == 3) | (status == 6),
        (status == 4) | (status == 5),
        (status == 1) | (status == 2),
    )
    counts = {
        "bought": (status != 0).sum(axis=1),
        "passed": passed.sum(axis=1),
        "failed": failed.sum(axis=1),
        "pending": pending.sum(axis=1),
        "pending_p1": (status == 1).sum(axis=1),
        "pending_p2": (status == 2).sum(axis=1),
        "funded_active": (status == 3).sum(axis=1),
        "funded_lost": (status == 6).sum(axis=1),
    }
    streak, longest = np.zeros(len(history), dtype=int), np.zeros(len(history), dtype=int)
    seen_pass, seen_fail, fail_after_pass, pass_after_fail = (np.zeros(len(history), dtype=bool) for _ in range(4))
    for j in range(status.shape[1]):
        fail_after_pass |= seen_pass & failed[:, j]
        pass_after_fail |= seen_fail & passed[:, j]
        seen_pass |= passed[:, j]
        seen_fail |= failed[:, j]
        streak = np.where(failed[:, j], streak + 1, 0)
        longest = np.maximum(longest, streak)
    prefix = np.zeros((len(history), 3), dtype=int)
    length = min(3, status.shape[1])
    prefix[:, :length] = np.array([0, 1, 1, 2, 3, 3, 2])[status[:, :length]]
    codes = prefix @ np.array([16, 4, 1])
    patterns = []
    for code in np.unique(codes):
        mask = codes == code
        digits = [(int(code) // divisor) % 4 for divisor in (16, 4, 1)]
        name = "".join(" WPF"[d] for d in digits).rstrip()
        patterns.append(
            {
                "code": name,
                "count": int(mask.sum()),
                "pct": float(100 * mask.mean()),
                "median36": float(np.median(values[mask, 1])),
                "loss36": float(100 * np.mean(values[mask, 1] <= 0)),
            }
        )
    return {
        "paths": len(history),
        "ticket_means": {k: float(v.mean()) for k, v in counts.items()},
        "owner_pct": {
            k: float(100 * v.mean())
            for k, v in {
                "ever_passed": seen_pass,
                "ever_failed": seen_fail,
                "failed_after_pass": fail_after_pass,
                "passed_after_fail": pass_after_fail,
                "two_consecutive_failures": longest >= 2,
                "three_consecutive_failures": longest >= 3,
                "lost_funded": counts["funded_lost"] > 0,
            }.items()
        },
        "patterns": sorted(patterns, key=lambda x: (-x["count"], x["code"])),
        "longest_failure_streak": {str(n): int(np.sum(longest == n)) for n in np.unique(longest)},
    }
