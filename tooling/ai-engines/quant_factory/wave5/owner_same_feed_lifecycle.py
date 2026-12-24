"""Opt-in offline, independently regenerated one-ticket same-feed lifecycle replay.

Native reports are reconciliation outputs only. No native state enters sizing,
signal generation, phase transitions or the Python account path.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import re
from collections import Counter, defaultdict
from collections.abc import Callable, Mapping
from dataclasses import asdict, replace
from datetime import UTC, date, datetime, timedelta
from numbers import Real
from pathlib import Path
from typing import Any

import numpy as np

from quant_core.io_utils import atomic_write_json, sha256_file

from quant_factory.wave4 import same_feed_mt5_parity as sfp

ORDER_SEND_CAPABLE = False
ORDER_SEND_COUNT = 0
PHASE_FIELDS = (
    "base_phase_mult",
    "target_profit_pct",
    "profit_lock_pct",
    "profit_lock_mult",
    "amber_dd_pct",
    "amber_mult",
    "red_dd_pct",
    "red_mult",
    "kill_daily_dd_pct",
    "kill_static_dd_pct",
    "sizing_mode",
    "max_symbol_risk_pct",
    "max_usd_cluster_pct",
    "max_jpy_cluster_pct",
    "max_idx_cluster_pct",
    "max_total_open_risk_pct",
)
PHASE_INPUT_FIELDS = dict(
    zip(
        PHASE_FIELDS,
        (
            "InpBasePhaseMult",
            "InpTargetProfitPct",
            "InpProfitLockPct",
            "InpProfitLockMult",
            "InpAmberDdPct",
            "InpAmberMult",
            "InpRedDdPct",
            "InpRedMult",
            "InpKillDailyDdPct",
            "InpKillStaticDdPct",
            "InpSizingMode",
            "InpMaxSymbolRiskPct",
            "InpMaxUsdClusterPct",
            "InpMaxJpyClusterPct",
            "InpMaxIdxClusterPct",
            "InpMaxTotalOpenRiskPct",
        ),
        strict=True,
    )
)
DEFAULT_NATIVE = sfp.REPO_ROOT / ".runtime/offensive5/owner-event-repair/qualification/lifecycle-03"
DEFAULT_OUTPUT = DEFAULT_NATIVE.parent / "wallet-parity-20261208/same-feed"
DEFAULT_M1 = sfp.REPO_ROOT / ".runtime/offensive4/m1/ftmo_dev_m1"
DEFAULT_PRESET_DIR = DEFAULT_NATIVE.parent.parent / "presets"
ADMISSION_COLUMNS = (
    "utc",
    "phase",
    "engine",
    "balance",
    "equity",
    "anchor",
    "capital",
    "base_pct",
    "mult",
    "raw_loss",
    "sym_headroom",
    "factor_headroom",
    "free_margin",
    "margin_perlot",
    "minimum",
    "step",
    "maximum",
    "lots",
)
ADMISSION_ENGINES = {
    "E1_USDJPY_TOKYO",
    "E2_USDJPY_EXP80",
    "E3_GBPUSD_VH",
    "E4_US100_SESS40",
    "E5_US100_RS1130",
    "E6_EURJPY_VOLCOMP",
    "E7_USDJPY_NY10ET",
}
NATIVE_TIMING_COLUMNS = {
    "signal_utc",
    "process_utc",
    "server_time",
    "tick_server_time",
    "tick_server_msc",
    "phase",
    "engine",
    "symbol",
    "bid",
    "ask",
    "usdjpy_bid",
    "usdjpy_ask",
    "usdjpy_tick_loss",
}
NATIVE_DEAL_COLUMNS = {
    "deal_server_time",
    "deal_server_msc",
    "phase",
    "position_id",
    "entry_deal",
    "deal",
    "magic",
    "symbol",
    "entry_type",
    "entry_price",
    "exit_price",
    "volume",
    "quote_pnl",
    "profit",
    "commission",
    "implied_rate",
    "symbol_bid",
    "symbol_ask",
    "symbol_tick_loss",
    "usdjpy_bid",
    "usdjpy_ask",
    "usdjpy_tick_loss",
    "server_now",
    "timer_utc",
}
LEGACY_TIMING_COLUMNS = {
    "signal_utc",
    "process_utc",
    "server_utc",
    "tick_time",
    "tick_msc",
    "phase",
    "engine",
    "symbol",
    "bid",
    "ask",
    "usdjpy_bid",
    "usdjpy_ask",
    "usdjpy_tick_loss",
}
LEGACY_DEAL_COLUMNS = {
    "utc",
    "deal_msc",
    *(NATIVE_DEAL_COLUMNS - {"deal_server_time", "deal_server_msc"}),
}
REGISTERED_PARITY_PROFILES = {"T3_BALANCED_EV", "C10_NEWS_ON"}
REPORT_MONEY_TOLERANCE_USD = 0.010001
INITIAL_PHASE_START_MAX_SKEW_SEC = 300


def phase_config(base: sfp.PresetConfig, values: list[float]) -> sfp.PresetConfig:
    if len(values) != len(PHASE_FIELDS):
        raise ValueError("Expected exact native 16-field phase profile")
    fields = dict(zip(PHASE_FIELDS, values, strict=True))
    fields["target_profit_pct"] *= 100.0
    fields["sizing_mode"] = int(fields["sizing_mode"])
    return replace(base, **fields)


def reset_date(key: int) -> date:
    # Existing simulator uses one-based tm_yday, unlike MQL's zero-based key.
    return date(key // 1000, 1, 1) + timedelta(days=key % 1000 - 1)


class OneTicketLifecycle:
    """OwnerCycle port over Python-generated account state only."""

    def __init__(
        self,
        configs: list[sfp.PresetConfig],
        *,
        fee: float = 70.4175,
        minimum_days: int = 4,
        cycle_days: int = 10,
        checkpoint: Callable[[Mapping[str, Any]], None] | None = None,
    ):
        for config in configs:
            sfp._validate_lifecycle_action({"config": config})
        if len(configs) != 3 or any(c.initial_balance_usd != 10000 for c in configs):
            raise ValueError("Registered lifecycle requires three 10K phase profiles")
        if isinstance(fee, bool) or not isinstance(fee, (int, float)) or not math.isfinite(fee) or fee <= 0:
            raise ValueError("Lifecycle fee must be finite and positive")
        for name, count in (("minimum_days", minimum_days), ("cycle_days", cycle_days)):
            if type(count) is not int or count <= 0:
                raise ValueError(f"Lifecycle {name} must be a positive integer")
        self.configs = list(configs)
        self.fee = fee
        self.minimum_days = minimum_days
        self.cycle_days = cycle_days
        self.checkpoint = checkpoint
        self.phase = 0
        self.pending: int | None = None
        self.pass_day: int | None = None
        self.traded_days = 0
        self.last_trade_day: int | None = None
        self.last_cycle_day: int | None = None
        self.funded_days = 0
        self.rewards = 0.0
        self.refund = 0.0
        self.discarded = 0.0
        self.retired = False
        self.started = False
        self.minimum_equity = 10000.0
        self.max_daily_loss_pct = 0.0
        self.events: list[dict[str, Any]] = []
        self.last_state: dict[str, Any] = {}
        self.last_progress_day: int | None = None

    def emit(self, event: str, state: Mapping[str, Any], **amounts: Any) -> None:
        self.events.append(
            {
                "utc": state["utc"],
                "event": event,
                "phase": self.phase,
                "balance": state["balance"],
                "equity": state["equity"],
                "anchor": state["anchor"],
                "positions": state["positions"],
                "traded_days": self.traded_days,
                "cycle_days": self.funded_days,
                "amount": 0.0,
                "cash": 0.0,
                "refund": 0.0,
                "rewards_total": self.rewards,
                "refund_total": self.refund,
                "minimum_equity": self.minimum_equity,
                "max_daily_loss_pct": self.max_daily_loss_pct,
                **amounts,
            }
        )

    def __call__(self, event: str, state: Mapping[str, Any]) -> dict[str, Any]:
        s = dict(state)
        self.last_state = {k: v for k, v in s.items() if k not in ("config", "entry")}
        day = int(s["reset_day"])
        action: dict[str, Any] = {"phase": self.phase}
        if event == "retired":
            self.emit("RETIRED", s)
            return {**action, "stop": True}
        if self.retired:
            return {**action, "stop": True}
        if not self.started:
            self.started = True
            self.last_cycle_day = day
            self.emit("PHASE_STARTED", s)
        if event == "entry":
            if day != self.last_trade_day:
                self.traded_days += 1
                self.last_trade_day = day
            self.emit("ENTRY_DEAL", s, entry=s["entry"])
            return action
        if event == "before":
            if day != self.last_progress_day:
                self.last_progress_day = day
                if self.checkpoint:
                    self.checkpoint(
                        {**self.last_state, "phase": self.phase, "events": len(self.events), "rewards": self.rewards}
                    )
            if self.pending is not None:
                if day == self.pass_day:
                    return {**action, "block": True}
                if s["positions"]:
                    self.emit("HANDOFF_NOT_FLAT", s)
                    self.retired = True
                    return {**action, "stop": True}
                self.phase = self.pending
                self.pending = None
                self.traded_days = 0
                self.last_trade_day = None
                self.funded_days = 0
                self.last_cycle_day = day
                self.minimum_equity = 10000.0
                self.max_daily_loss_pct = 0.0
                s["anchor"] = 10000.0
                action.update(
                    phase=self.phase,
                    config=self.configs[self.phase],
                    anchor=10000.0,
                    anchor_equity=10000.0,
                    auto_kill_active=False,
                )
                self.emit("PHASE_STARTED", s)
            self._observe(s)
            eq = s["equity"]
            firm = eq <= 9000 + 1e-8 or eq <= s["anchor"] - 500 + 1e-8
            internal = eq <= 10000 * (1 - self.configs[self.phase].kill_static_dd_pct / 100) + 1e-8
            if firm or internal:
                self.emit("FIRM_BREACH" if firm else "INTERNAL_STATIC_RETIRE", s)
                self.retired = True
                return {**action, "stop": True, "close_reason": "OWNER_LIFECYCLE_RETIRE"}
            return action
        if event != "after":
            raise ValueError(f"Unknown lifecycle event {event}")
        self._observe(s)
        if s["equity"] <= 10000 * (1 - self.configs[self.phase].kill_static_dd_pct / 100) + 1e-8:
            self.emit("INTERNAL_STATIC_RETIRE", s)
            self.retired = True
            return {**action, "stop": True}
        bal = s["balance"]
        if (
            self.phase < 2
            and bal >= 10000 * (1 + self.configs[self.phase].target_profit_pct / 100) - 1e-8
            and self.traded_days >= self.minimum_days
            and s["positions"] == 0
        ):
            excess = bal - 10000
            self.emit("PHASE_PASS", s, amount=excess)
            self.discarded += excess
            s.update(balance=10000.0, equity=10000.0)
            self.emit("EVAL_PROFIT_DISCARDED", s, amount=excess)
            self.pending = self.phase + 1
            self.pass_day = day
            return {**action, "balance": 10000.0}
        if self.phase == 2:
            if day != self.last_cycle_day:
                at, last = reset_date(self.last_cycle_day), reset_date(day)
                while at < last:
                    at += timedelta(days=1)
                    self.funded_days += at.weekday() < 5
                self.last_cycle_day = day
            if self.funded_days >= self.cycle_days and s["positions"] == 0:
                profit = bal - 10000
                if profit * 0.8 >= 50 - 1e-8:
                    cash = profit * 0.8 * 0.985
                    refund = self.fee if self.refund == 0 else 0.0
                    self.emit("PAYOUT_ELIGIBLE", s, amount=profit, cash=cash, refund=refund)
                    self.rewards += cash
                    self.refund += refund
                    s.update(balance=10000.0, equity=10000.0, anchor=s["anchor"] - profit)
                    self.emit("VIRTUAL_PAYOUT", s, amount=profit, cash=cash, refund=refund)
                    action.update(balance=10000.0, anchor=s["anchor"], anchor_equity=state["anchor_equity"] - profit)
                self.funded_days = 0
                self.emit("PAYOUT_CYCLE_RESET", s)
        return action

    def _observe(self, state: Mapping[str, Any]) -> None:
        self.minimum_equity = min(self.minimum_equity, state["equity"])
        self.max_daily_loss_pct = max(self.max_daily_loss_pct, max(0, (state["anchor"] - state["equity"]) / 100))


def source_preset(source: Path, output: Path) -> sfp.PresetConfig:
    """Reconstruct declared native inputs, never its observed trading states."""
    text = source.read_text(encoding="utf-8")
    kv = re.findall(r"^\s*(?:input\s+)?(?:bool|int|long|double|string)\s+(Inp\w+)\s*=\s*([^;]+);", text, re.M)
    if len(kv) < 60:
        raise ValueError("Native source inputs could not be reconstructed")
    output.write_text("\n".join(f"{k}={v.strip().strip(chr(34))}" for k, v in kv) + "\n", encoding="utf-8")
    return sfp.load_v103_preset(output)


def _preset_inputs(config: sfp.PresetConfig) -> dict[str, Any]:
    values = asdict(config)
    values.pop("preset_name", None)
    values.pop("contract_sku", None)
    return values


def _normalized_input(value: str) -> str:
    text = value.strip().strip('"')
    lowered = text.lower()
    if lowered in ("true", "false"):
        return lowered
    try:
        return format(float(text), ".17g")
    except ValueError:
        return text


def _verify_raw_preset_binding(
    declared_path: Path,
    effective_path: Path,
    expected: sfp.PresetConfig,
) -> None:
    declared = sfp.parse_set_kv(declared_path)
    effective = sfp.parse_set_kv(effective_path)
    if set(declared) != set(effective):
        missing = sorted(set(declared) - set(effective))
        extra = sorted(set(effective) - set(declared))
        raise ValueError(f"Effective native preset key drift: missing={missing}, extra={extra}")
    for field, input_name in PHASE_INPUT_FIELDS.items():
        declared[input_name] = str(getattr(expected, field))
    declared["InpGuardMaxDailyLossPct"] = str(expected.kill_daily_dd_pct)
    declared["InpGuardMaxSymbolRiskPct"] = str(expected.max_symbol_risk_pct)
    metadata_only = {"InpContractSku"}
    drift = {
        key: (declared.get(key), effective.get(key))
        for key in sorted(declared)
        if key not in metadata_only
        and _normalized_input(declared[key]) != _normalized_input(effective[key])
    }
    if drift:
        raise ValueError(f"Effective native preset differs from declared inputs: {drift}")


def reconcile(
    python_positions: list[dict[str, Any]],
    native: Mapping[str, Any],
    python_events: list[dict[str, Any]],
    native_events: list[dict[str, Any]],
    *,
    python_admissions: list[dict[str, Any]] | None = None,
    native_admissions: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Match independently produced opportunities by engine/day/side and sequence.

    Every raw entry/exit server timestamp and numeric field remains compared.
    Matching never feeds back into the independently completed simulation.
    """

    def key(p: Mapping[str, Any]) -> tuple[str, ...]:
        return p["engine_id"], p["symbol"], p["side"], p["entry_server_time"][:10]

    py_groups: dict[tuple[str, ...], list[dict[str, Any]]] = defaultdict(list)
    nt_groups: dict[tuple[str, ...], list[dict[str, Any]]] = defaultdict(list)
    for p in python_positions:
        py_groups[key(p)].append(p)
    for p in native["positions"]:
        nt_groups[key(p)].append(p)
    numeric = {
        "entry_price": 1e-9,
        "exit_price": 1e-9,
        "sl_price": 1e-9,
        "lots": 1e-9,
        "net_pnl_usd": REPORT_MONEY_TOLERANCE_USD,
        "commission_usd": REPORT_MONEY_TOLERANCE_USD,
        "swap_usd": REPORT_MONEY_TOLERANCE_USD,
    }
    matched = []
    unmatched_python, unmatched_native = [], []
    for k in sorted(set(py_groups) | set(nt_groups)):
        pp = sorted(py_groups[k], key=lambda p: p["entry_server_time"])
        nn = sorted(nt_groups[k], key=lambda p: p["entry_server_time"])
        for py, nt in zip(pp, nn, strict=False):
            differences = {
                f: {"python": py[f], "native": nt[f], "delta": py[f] - nt[f]}
                for f, tol in numeric.items()
                if abs(py[f] - nt[f]) > tol
            }
            for f in ("entry_server_time", "exit_server_time"):
                if py[f] != nt[f]:
                    differences[f] = {"python": py[f], "native": nt[f]}
            matched.append(
                {
                    "key": list(k),
                    "python_position": py["position_id"],
                    "native_position": nt["position_id"],
                    "differences": differences,
                }
            )
        unmatched_python.extend(pp[len(nn) :])
        unmatched_native.extend(nn[len(pp) :])
    keep = {
        "PHASE_STARTED",
        "PHASE_PASS",
        "EVAL_PROFIT_DISCARDED",
        "PAYOUT_ELIGIBLE",
        "VIRTUAL_PAYOUT",
        "PAYOUT_CYCLE_RESET",
        "FIRM_BREACH",
        "INTERNAL_STATIC_RETIRE",
        "RETIRED",
    }
    py_e = [e for e in python_events if e["event"] in keep]
    nt_e = [e for e in native_events if e["event"] in keep]
    event_diffs = []
    for i in range(max(len(py_e), len(nt_e))):
        pe, ne = py_e[i] if i < len(py_e) else None, nt_e[i] if i < len(nt_e) else None
        fields = ("utc", "event", "phase", "amount", "cash", "refund")
        initial_phase_start = (
            i == 0
            and pe is not None
            and ne is not None
            and pe.get("event") == "PHASE_STARTED"
            and ne.get("event") == "PHASE_STARTED"
            and abs(int(pe["utc"]) - int(ne["utc"])) <= INITIAL_PHASE_START_MAX_SKEW_SEC
        )
        same = (
            pe is not None
            and ne is not None
            and all(
                abs(float(pe.get(f, 0)) - float(ne.get(f, 0))) <= REPORT_MONEY_TOLERANCE_USD
                if f in ("amount", "cash", "refund")
                else (
                    initial_phase_start or str(pe[f]) == str(ne[f])
                    if f == "utc"
                    else str(pe[f]) == str(ne[f])
                )
                for f in fields
            )
        )
        if not same:
            event_diffs.append({"index": i, "python": pe, "native": ne})
    mismatch = sum(bool(p["differences"]) for p in matched)
    admission_gate_enabled = python_admissions is not None and native_admissions is not None
    admission_reconciliation = (
        reconcile_admissions(python_admissions, native_admissions)
        if admission_gate_enabled
        else {
            "verdict": "MISSING",
            "python_count": 0 if python_admissions is None else len(python_admissions),
            "native_count": 0 if native_admissions is None else len(native_admissions),
            "matched_count": 0,
            "exact_count": 0,
            "field_mismatches": {},
            "matched": [],
            "unmatched_python": [],
            "unmatched_native": [],
        }
    )
    admission_failed = admission_reconciliation["verdict"] != "PASS"
    native_unclosed_failed = int(native.get("unclosed_remaining", 0)) != 0
    return {
        "verdict": (
            "PASS"
            if not (
                mismatch
                or unmatched_python
                or unmatched_native
                or event_diffs
                or admission_failed
                or native_unclosed_failed
            )
            else "MISMATCH"
        ),
        "python_count": len(python_positions),
        "native_count": len(native["positions"]),
        "matched_opportunity_count": len(matched),
        "exact_trade_count": len(matched) - mismatch,
        "mismatched_trade_count": mismatch,
        "matched": matched,
        "unmatched_python": unmatched_python,
        "unmatched_native": unmatched_native,
        "lifecycle_event_differences": event_diffs,
        "admission_gate_enabled": admission_gate_enabled,
        "admission_reconciliation": admission_reconciliation,
        "python_trade_net_usd": round(sum(p["net_pnl_usd"] for p in python_positions), 2),
        "native_trade_net_usd": round(sum(p["net_pnl_usd"] for p in native["positions"]), 2),
        "native_report_unclosed": native["unclosed_remaining"],
        "matching_limit": (
            "Native HTML positions use existing engine parser FIFO/exact-volume; raw reports "
            "retained for ambiguous simultaneous lots."
        ),
    }


def read_native_admissions(path: Path) -> list[dict[str, Any]]:
    rows = []
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        if tuple(reader.fieldnames or ()) != ADMISSION_COLUMNS:
            raise ValueError(f"Native admission trace columns drifted: {path}")
        for raw in reader:
            engine = raw.pop("engine")
            phase = int(raw.pop("phase"))
            row = {"engine_id": engine, "phase": phase}
            row.update(
                {
                    name: (int(value) if name == "utc" else float(value))
                    for name, value in raw.items()
                }
            )
            rows.append(row)
    if not rows:
        raise ValueError(f"Native admission trace is empty: {path}")
    _validate_admission_rows(rows, "Native admission")
    return rows


def read_native_observability(
    timing_path: Path,
    deal_path: Path,
    expected_entries: int,
    native_admissions: list[dict[str, Any]],
    native_positions: list[dict[str, Any]],
) -> dict[str, Any]:
    with timing_path.open(encoding="utf-8-sig", newline="") as f:
        timing_reader = csv.DictReader(f)
        timing_fields = set(timing_reader.fieldnames or ())
        if timing_fields not in (NATIVE_TIMING_COLUMNS, LEGACY_TIMING_COLUMNS):
            raise ValueError(f"Native timing trace columns drifted: {timing_path}")
        timing_rows = [
            {
                ("server_time" if key == "server_utc" else "tick_server_time" if key == "tick_time"
                 else "tick_server_msc" if key == "tick_msc" else key): value
                for key, value in row.items()
            }
            for row in timing_reader
        ]
    with deal_path.open(encoding="utf-8-sig", newline="") as f:
        deal_reader = csv.DictReader(f)
        deal_fields = set(deal_reader.fieldnames or ())
        if deal_fields not in (NATIVE_DEAL_COLUMNS, LEGACY_DEAL_COLUMNS):
            raise ValueError(f"Native deal trace columns drifted: {deal_path}")
        deal_rows = [
            {
                ("deal_server_time" if key == "utc" else "deal_server_msc" if key == "deal_msc" else key): value
                for key, value in row.items()
            }
            for row in deal_reader
        ]
    if len(timing_rows) != expected_entries or len(deal_rows) != expected_entries:
        raise ValueError(
            f"Native observability coverage drift: timing={len(timing_rows)}, "
            f"deals={len(deal_rows)}, expected={expected_entries}"
        )
    engine_symbols = {
        "E1_USDJPY_TOKYO": "USDJPY",
        "E2_USDJPY_EXP80": "USDJPY",
        "E3_GBPUSD_VH": "GBPUSD",
        "E4_US100_SESS40": "US100.cash",
        "E5_US100_RS1130": "US100.cash",
        "E6_EURJPY_VOLCOMP": "EURJPY",
        "E7_USDJPY_NY10ET": "USDJPY",
    }
    admission_counts: dict[tuple[int, int, str], int] = Counter()
    for row in native_admissions:
        admission_counts[(int(row["utc"]), int(row["phase"]), str(row["engine_id"]))] += 1
    timing_counts: dict[tuple[int, int, str], int] = Counter()
    for index, row in enumerate(timing_rows):
        if row["engine"] not in ADMISSION_ENGINES:
            raise ValueError(f"Native timing row {index} has invalid engine")
        for field in (
            "signal_utc",
            "process_utc",
            "server_time",
            "tick_server_time",
            "tick_server_msc",
            "phase",
        ):
            value = int(row[field])
            if value < 0:
                raise ValueError(f"Native timing row {index} has negative {field}")
        for field in (
            "bid",
            "ask",
            "usdjpy_bid",
            "usdjpy_ask",
            "usdjpy_tick_loss",
        ):
            if not math.isfinite(float(row[field])) or float(row[field]) <= 0:
                raise ValueError(f"Native timing row {index} has invalid {field}")
        if int(row["process_utc"]) != int(row["signal_utc"]):
            raise ValueError(f"Native timing row {index} changed the event identity")
        if int(row["tick_server_msc"]) != int(row["tick_server_time"]) * 1000:
            raise ValueError(f"Native timing row {index} has tick millisecond drift")
        expected_server = int(
            sfp.encode_utc_to_ftmo_server_times(np.asarray([int(row["process_utc"])], dtype=np.int64))[0]
        )
        if int(row["server_time"]) != expected_server or int(row["tick_server_time"]) != expected_server:
            raise ValueError(f"Native timing row {index} server/UTC conversion drift")
        key = (int(row["signal_utc"]), int(row["phase"]), row["engine"])
        timing_counts[key] += 1
        if row["symbol"] != engine_symbols[row["engine"]]:
            raise ValueError(f"Native timing row {index} symbol/engine identity drift")
        if int(row["process_utc"]) != int(row["signal_utc"]):
            raise ValueError(f"Native timing row {index} process/signal identity drift")
    if timing_counts != admission_counts:
        raise ValueError("Native timing trace does not bind to admission identity multiset")
    native_by_position = {str(row["position_id"]): row for row in native_positions}
    if len(native_by_position) != len(native_positions):
        raise ValueError("Native positions contain duplicate position identity")
    bound_positions: set[str] = set()
    for index, row in enumerate(deal_rows):
        for field in (
            "entry_price",
            "exit_price",
            "volume",
            "symbol_bid",
            "symbol_ask",
            "symbol_tick_loss",
            "usdjpy_bid",
            "usdjpy_ask",
            "usdjpy_tick_loss",
        ):
            if not math.isfinite(float(row[field])) or float(row[field]) <= 0:
                raise ValueError(f"Native deal row {index} has invalid {field}")
        for field in (
            "deal_server_time",
            "deal_server_msc",
            "phase",
            "position_id",
            "entry_deal",
            "deal",
            "magic",
            "entry_type",
        ):
            if int(row[field]) < 0:
                raise ValueError(f"Native deal row {index} has invalid {field}")
        if int(row["deal_server_msc"]) != int(row["deal_server_time"]) * 1000:
            raise ValueError(f"Native deal row {index} has millisecond drift")
        for field in ("quote_pnl", "profit", "commission", "implied_rate"):
            if not math.isfinite(float(row[field])):
                raise ValueError(f"Native deal row {index} has nonfinite {field}")
        position_id = str(row["position_id"])
        if position_id in bound_positions or position_id not in native_by_position:
            raise ValueError(f"Native deal row {index} has invalid or duplicate position identity")
        position = native_by_position[position_id]
        expected_server = int(
            sfp.encode_utc_to_ftmo_server_times(np.asarray([int(row["timer_utc"])], dtype=np.int64))[0]
        )
        if int(row["deal_server_time"]) != expected_server or int(row["server_now"]) != expected_server:
            raise ValueError(f"Native deal row {index} server/UTC conversion drift")
        if (
            row["symbol"] != position["symbol"]
            or int(row["magic"]) != int(position["magic"])
            or (int(row["entry_type"]) == 0) != (position["side"] == "BUY")
            or abs(float(row["entry_price"]) - float(position["entry_price"])) > 1e-9
            or abs(float(row["exit_price"]) - float(position["exit_price"])) > 1e-9
            or abs(float(row["volume"]) - float(position["lots"])) > 1e-9
            or int(row["timer_utc"]) != int(position["exit_utc_ts"])
            or abs(float(row["profit"]) - float(position["gross_pnl_usd"])) > REPORT_MONEY_TOLERANCE_USD
            or abs(float(row["commission"]) * 2.0 - float(position["commission_usd"])) > REPORT_MONEY_TOLERANCE_USD
        ):
            raise ValueError(f"Native deal row {index} does not bind to parsed native position")
        bound_positions.add(position_id)
    if bound_positions != set(native_by_position):
        raise ValueError("Native deal trace does not cover every parsed native position")
    return {"timing": timing_rows, "deals": deal_rows}


def _validate_admission_rows(rows: list[dict[str, Any]], label: str) -> None:
    required = set(ADMISSION_COLUMNS) - {"engine"}
    required.add("engine_id")
    positive = (
        "balance",
        "equity",
        "anchor",
        "capital",
        "base_pct",
        "raw_loss",
        "margin_perlot",
        "minimum",
        "step",
        "maximum",
        "lots",
    )
    nonnegative = ("sym_headroom", "factor_headroom", "free_margin", "mult")
    for index, row in enumerate(rows):
        if set(required) - set(row):
            raise ValueError(f"{label} row {index} is missing required fields")
        engine = row["engine_id"]
        if not isinstance(engine, str) or engine not in ADMISSION_ENGINES:
            raise ValueError(f"{label} row {index} has invalid engine identity")
        for field in ("utc", "phase"):
            value = row[field]
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError(f"{label} row {index} has non-integral {field}")
        if row["phase"] not in (0, 1, 2):
            raise ValueError(f"{label} row {index} has invalid phase")
        if not 1704153600 <= row["utc"] < 1735689600:
            raise ValueError(f"{label} row {index} breached sealed 2024 window")
        for field in positive + nonnegative:
            value = row[field]
            if isinstance(value, bool) or not isinstance(value, Real) or not math.isfinite(float(value)):
                raise ValueError(f"{label} row {index} has nonfinite or invalid {field}")
        for field in positive:
            if float(row[field]) <= 0:
                raise ValueError(f"{label} row {index} field {field} must be positive")
        for field in nonnegative:
            if float(row[field]) < 0:
                raise ValueError(f"{label} row {index} field {field} must be nonnegative")
        if row["maximum"] < row["minimum"] or not row["minimum"] <= row["lots"] <= row["maximum"]:
            raise ValueError(f"{label} row {index} lots are outside the contract range")
        if abs(float(row["lots"]) / float(row["step"]) - round(float(row["lots"]) / float(row["step"]))) > 1e-6:
            raise ValueError(f"{label} row {index} lots do not respect volume step")


def reconcile_admissions(
    python_admissions: list[dict[str, Any]],
    native_admissions: list[dict[str, Any]],
) -> dict[str, Any]:
    """Reconcile admission identity before fill/accounting interpretation."""
    _validate_admission_rows(python_admissions, "Python admission")
    _validate_admission_rows(native_admissions, "Native admission")
    numeric_fields = (
        "balance",
        "equity",
        "anchor",
        "capital",
        "base_pct",
        "mult",
        "raw_loss",
        "sym_headroom",
        "factor_headroom",
        "free_margin",
        "margin_perlot",
        "minimum",
        "step",
        "maximum",
        "lots",
    )

    def key(row: Mapping[str, Any]) -> tuple[int, int, str]:
        return row["utc"], row["phase"], row["engine_id"]

    python_by_key: dict[tuple[int, int, str], list[dict[str, Any]]] = defaultdict(list)
    native_by_key: dict[tuple[int, int, str], list[dict[str, Any]]] = defaultdict(list)
    for row in python_admissions:
        python_by_key[key(row)].append(row)
    for row in native_admissions:
        native_by_key[key(row)].append(row)

    matched = []
    unmatched_python = []
    unmatched_native = []
    field_mismatches: dict[str, int] = defaultdict(int)
    for k in sorted(set(python_by_key) | set(native_by_key)):
        py_rows = python_by_key[k]
        native_rows = native_by_key[k]
        for py, native in zip(py_rows, native_rows, strict=False):
            differences = {}
            for field in numeric_fields:
                if abs(float(py[field]) - float(native[field])) > 1e-8:
                    differences[field] = {
                        "python": py[field],
                        "native": native[field],
                        "delta": float(py[field]) - float(native[field]),
                    }
                    field_mismatches[field] += 1
            matched.append({"key": list(k), "differences": differences})
        unmatched_python.extend(py_rows[len(native_rows) :])
        unmatched_native.extend(native_rows[len(py_rows) :])
    exact = len([row for row in matched if not row["differences"]])
    decision_tolerances = {
        "balance": 0.101,
        "equity": 0.101,
        "anchor": 0.011,
        "mult": 1e-4,
        "sym_headroom": 1e-5,
        "factor_headroom": 1e-5,
    }
    ignored_diagnostics = {"free_margin", "margin_perlot"}
    decision_mismatches = []
    for row in matched:
        blocking = {}
        for field, delta in row["differences"].items():
            if field in ignored_diagnostics:
                continue
            tolerance = decision_tolerances.get(field, 1e-8)
            if abs(float(delta["delta"])) > tolerance:
                blocking[field] = delta
        if blocking:
            decision_mismatches.append({"key": row["key"], "differences": blocking})
    decision_equivalent_count = len(matched) - len(decision_mismatches)
    return {
        "verdict": (
            "PASS"
            if python_admissions
            and native_admissions
            and not decision_mismatches
            and not unmatched_python
            and not unmatched_native
            else "MISMATCH"
        ),
        "python_count": len(python_admissions),
        "native_count": len(native_admissions),
        "matched_count": len(matched),
        "exact_count": exact,
        "decision_equivalent_count": decision_equivalent_count,
        "decision_mismatches": decision_mismatches,
        "decision_tolerances": decision_tolerances,
        "diagnostic_only_fields": sorted(ignored_diagnostics),
        "field_mismatches": dict(sorted(field_mismatches.items())),
        "matched": matched,
        "unmatched_python": unmatched_python,
        "unmatched_native": unmatched_native,
    }


def read_native_events(path: Path) -> list[dict[str, Any]]:
    with path.open(encoding="utf-8-sig", newline="") as f:
        return [dict(row) for row in csv.DictReader(f) if row["event"] != "MARK"]


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    fields = list(dict.fromkeys(k for row in rows for k in row))
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def _verify_native_binding(
    folder: Path,
    preset_dir: Path,
    profile: str,
) -> tuple[Path, sfp.PresetConfig, dict[str, Any], dict[str, Any]]:
    preset = preset_dir / f"{profile}_P1_RESEARCH_ONLY.set"
    registration = json.loads((folder / "run-registration.json").read_text(encoding="utf-8"))
    expected = {
        "protocol_sha256": folder.parent / "protocol.json",
        "tester_ea_sha256": folder / "OwnerLifecycle.mq5",
        "guard_sha256": folder / "Include/Naqex_PropGuard.mqh",
        "preset_sha256": preset,
        "ini_sha256": folder / "tester.ini",
        "signal_include_sha256": folder / "Include/Naqex_Signals_7E.mqh",
    }
    for field, path in expected.items():
        if sha256_file(path) != registration.get(field):
            raise ValueError(f"Native run binding mismatch for {profile}: {field}")
    result = json.loads((folder / "result.json").read_text(encoding="utf-8"))
    if (
        result.get("profile") != profile
        or result.get("native_completed") is not True
        or result.get("audit", {}).get("passed") is not True
    ):
        raise ValueError(f"Native completed receipt is invalid for {profile}")
    output_hashes = {
        "raw_trace_sha256": folder / "OwnerLifecycle.csv",
        "raw_entry_sha256": folder / "OwnerQualificationEntries.csv",
    }
    for field, name in (
        ("admission_timing_sha256", "OwnerAdmissionTiming.csv"),
        ("deal_trace_sha256", "OwnerDealTrace.csv"),
    ):
        if field not in result:
            raise ValueError(f"Native completed receipt is missing {field}: {profile}")
        output_hashes[field] = folder / name
    for field, path in output_hashes.items():
        if sha256_file(path) != result.get(field):
            raise ValueError(f"Native output binding mismatch for {profile}: {field}")
    delivery_path = folder.parent / "delivery-audit.json"
    report_path = folder / "native_completed_actual.htm"
    if delivery_path.exists():
        delivery = json.loads(delivery_path.read_text(encoding="utf-8"))
        if delivery.get("passed") is not True or delivery.get("native_not_replayed") is not True:
            raise ValueError("Native delivery audit is not an unchanged completed-run receipt")
        rows = [row for row in delivery.get("rows", []) if row.get("profile") == profile]
        if len(rows) != 1:
            raise ValueError(f"Native delivery audit has ambiguous profile binding: {profile}")
        row = rows[0]
        report_path = folder.parent / Path(row["correct_report"])
        if report_path.resolve() != (folder / "native_completed_actual.htm").resolve():
            raise ValueError(f"Native delivery audit selected an unexpected report: {profile}")
        if sha256_file(report_path) != row.get("correct_report_sha256"):
            raise ValueError(f"Native corrected report binding mismatch: {profile}")
    else:
        row = None
        report = sorted(folder.glob("owner_*.htm")) + sorted(folder.glob("owner_*.html"))
        if len(report) != 1:
            raise ValueError(f"Native report receipt is missing or ambiguous for {profile}")
        report_path = report[0]
        if sha256_file(report_path) != result.get("report_sha256"):
            raise ValueError(f"Native report result binding mismatch: {profile}")
    return preset, sfp.load_v103_preset(preset), registration, {
        "result": result,
        "delivery_row": row,
        "report_path": str(report_path),
    }


def run(
    native_dir: Path,
    m1_dir: Path,
    output: Path,
    profiles: list[str],
    preset_dir: Path = DEFAULT_PRESET_DIR,
) -> dict[str, Any]:
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.GetCurrentProcess.restype = wintypes.HANDLE
        kernel.SetPriorityClass.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        kernel.SetPriorityClass.restype = wintypes.BOOL
        if not kernel.SetPriorityClass(kernel.GetCurrentProcess(), 0x4000):
            raise OSError("Could not set BelowNormal priority")
    output.mkdir(parents=True, exist_ok=True)
    registration_path = output / "protocol.json"
    if registration_path.exists():
        raise FileExistsError("Existing preregistration preserved; use a new attempt directory")
    native_protocol = json.loads((native_dir / "protocol.json").read_text(encoding="utf-8"))
    if native_protocol["window"] != ["2024-01-02", "2024-12-31"] or native_protocol["model"] != 1:
        raise ValueError("Only registered 2024 Model1 lifecycle supported")
    if any(p not in ("T3_BALANCED_EV", "C10_NEWS_ON") for p in profiles):
        raise ValueError("Only registered T3/C10 profiles supported")
    configs = {}
    native_registrations = {}
    native_report_paths: dict[str, Path] = {}
    sources = [
        Path(__file__).resolve(),
        Path(sfp.__file__).resolve(),
        native_dir / "protocol.json",
        Path(sfp.load_exported_m1.__code__.co_filename),
        Path(sfp.atomic_write_json.__code__.co_filename),
        Path(sfp.normalize_symbol_alias.__code__.co_filename),
        sfp.DEFAULT_RED_NEWS_CSV,
        m1_dir / "manifest.json",
    ]
    manifest = json.loads((m1_dir / "manifest.json").read_text(encoding="utf-8"))
    sources += [m1_dir / manifest["symbols"][s]["npz_file"] for s in sfp.PORT_7E_SYMBOLS]
    for profile in profiles:
        folder = native_dir / profile
        derived = output / f"{profile}-declared-inputs.set"
        declared = source_preset(folder / "OwnerLifecycle.mq5", derived)
        effective_preset, effective, native_registration, native_outputs = _verify_native_binding(
            folder,
            preset_dir,
            profile,
        )
        phase_zero = native_protocol["profiles"][profile]["phases"][0]
        expected_phase = phase_config(declared, phase_zero)
        if _preset_inputs(expected_phase) != _preset_inputs(effective):
            raise ValueError(f"Effective native preset differs from declared phase inputs: {profile}")
        _verify_raw_preset_binding(derived, effective_preset, expected_phase)
        configs[profile] = [
            phase_config(effective, values)
            for values in native_protocol["profiles"][profile]["phases"]
        ]
        native_registrations[profile] = {
            "run_registration": native_registration,
            **native_outputs,
        }
        native_report_paths[profile] = Path(native_outputs["report_path"])
        sources += [
            derived,
            folder / "OwnerLifecycle.mq5",
            folder / "OwnerLifecycle.ex5",
            folder / "compile.log",
            folder / "run-registration.json",
            folder / "result.json",
            folder / "OwnerLifecycle.csv",
            folder / "OwnerQualificationEntries.csv",
            folder / "tester.ini",
            effective_preset,
            Path(native_outputs["report_path"]),
        ]
        if (native_dir / "delivery-audit.json").exists():
            sources.append(native_dir / "delivery-audit.json")
        for name in ("OwnerAdmissionTiming.csv", "OwnerDealTrace.csv"):
            path = folder / name
            if path.exists():
                sources.append(path)
        sources += sorted((folder / "Include").glob("*.mqh"))
        sources += sorted(folder.glob("phase*-entries.csv"))
    pins = {str(p.resolve()): sha256_file(p) for p in dict.fromkeys(sources)}
    registration = {
        "schema": "owner-independent-same-feed-lifecycle-v1",
        "registered_utc": datetime.now(UTC).isoformat(),
        "pid": os.getpid(),
        "profiles": profiles,
        "source_sha256": pins,
        "parameters": {p: [asdict(c) for c in configs[p]] for p in profiles},
        "native_run_registrations": native_registrations,
        "window": native_protocol["window"],
        "model": 1,
        "lifecycle": {
            k: native_protocol[k]
            for k in ("minimum_phase_trading_days", "phase_handoff", "payout", "retirement", "entry_fee_usd")
        },
        "independent_inputs": (
            "sealed M1 NPZ + news + declared native inputs/profile; zero native observed "
            "entry/account states"
        ),
        "reconciliation": (
            "post-run raw native report prices/times/SL/lots/commission/net and lifecycle "
            "events; exact gate, retain mismatches"
        ),
        "limitations": [
            "Inherited 4 synthetic ticks per M1 and cross-symbol quote synchronization model",
            "Native tick-value/cache states are unavailable and never injected",
            "No full owner wallet reinvestment or stochastic survival inference",
        ],
        "holdout_rows_analysed": 0,
        "broker_order_calls": 0,
        "spend_vnd": 0,
        "resume": (
            "Restart only into a new source-pinned attempt; daily checkpoint is diagnostic, "
            "not resumable engine state"
        ),
    }
    atomic_write_json(registration_path, registration)
    atomic_write_json(
        output / "status.json", {"phase": "loading_sealed_m1", "pid": os.getpid(), "utc": datetime.now(UTC).isoformat()}
    )
    bundle = sfp.load_ftmo_m1_bundle(m1_dir, verify_sha=True)
    news = sfp.load_mt5_red_news_csv()
    summary = {}
    for profile in profiles:

        def checkpoint(state: Mapping[str, Any], current_profile: str = profile) -> None:
            atomic_write_json(
                output / "status.json",
                {
                    "phase": "replaying",
                    "profile": current_profile,
                    "pid": os.getpid(),
                    "utc": datetime.now(UTC).isoformat(),
                    "last_generated_state": dict(state),
                },
            )

        ctl = OneTicketLifecycle(
            configs[profile],
            fee=native_protocol["entry_fee_usd"],
            minimum_days=native_protocol["minimum_phase_trading_days"],
            checkpoint=checkpoint,
        )
        result = sfp.simulate_v103_same_feed_m1(
            bundle,
            configs[profile][0],
            news,
            lifecycle_hook=ctl,
            native_tester_tick_value_cache=True,
        )
        folder = output / profile
        folder.mkdir()
        result.update(
            lifecycle={
                "phase": ctl.phase,
                "retired": ctl.retired,
                "rewards_cash_usd": ctl.rewards,
                "refund_usd": ctl.refund,
                "discarded_evaluation_profit_usd": ctl.discarded,
            },
            trade_net_usd=round(sum(p["net_pnl_usd"] for p in result["positions"]), 2),
            protocol_sha256=sha256_file(registration_path),
        )
        atomic_write_json(folder / "python-replay.json", result)
        write_csv(folder / "python-trades.csv", result["positions"])
        atomic_write_json(folder / "python-lifecycle-events.json", ctl.events)
        native = sfp.parse_v103_mt5_html_positions(native_report_paths[profile])
        native_events = read_native_events(native_dir / profile / "OwnerLifecycle.csv")
        native_admissions = read_native_admissions(
            native_dir / profile / "OwnerQualificationEntries.csv"
        )
        native_observability = read_native_observability(
            native_dir / profile / "OwnerAdmissionTiming.csv",
            native_dir / profile / "OwnerDealTrace.csv",
            len(native_admissions),
            native_admissions,
            native["positions"],
        )
        atomic_write_json(folder / "native-observability.json", native_observability)
        rec = reconcile(
            result["positions"],
            native,
            ctl.events,
            native_events,
            python_admissions=result["admission_decisions"],
            native_admissions=native_admissions,
        )
        atomic_write_json(folder / "reconciliation.json", rec)
        summary[profile] = {
            k: v
            for k, v in rec.items()
            if k
            not in (
                "matched",
                "unmatched_python",
                "unmatched_native",
                "lifecycle_event_differences",
                "admission_reconciliation",
            )
        }
        summary[profile].update(
            admission_gate=rec["admission_reconciliation"]["verdict"],
            admission_exact=rec["admission_reconciliation"]["exact_count"],
            admission_decision_equivalent=rec["admission_reconciliation"]["decision_equivalent_count"],
            admission_total=rec["admission_reconciliation"]["matched_count"],
            admission_python_count=rec["admission_reconciliation"]["python_count"],
            admission_native_count=rec["admission_reconciliation"]["native_count"],
            admission_unmatched_python=len(rec["admission_reconciliation"]["unmatched_python"]),
            admission_unmatched_native=len(rec["admission_reconciliation"]["unmatched_native"]),
            admission_field_mismatches=rec["admission_reconciliation"]["field_mismatches"],
            native_timing_rows=len(native_observability["timing"]),
            native_deal_rows=len(native_observability["deals"]),
            lifecycle=result["lifecycle"],
            end_balance_usd=result["end_balance_usd"],
            event_mismatch_count=len(rec["lifecycle_event_differences"]),
        )
    drift = [p for p, h in pins.items() if sha256_file(p) != h]
    all_profiles_pass = (
        set(profiles) == REGISTERED_PARITY_PROFILES
        and all(s["verdict"] == "PASS" for s in summary.values())
    )
    exact_diagnostics_match = (
        all_profiles_pass
        and all(
            s["admission_exact"] == s["admission_total"]
            and s["admission_unmatched_python"] == 0
            and s["admission_unmatched_native"] == 0
            for s in summary.values()
        )
    )
    receipt = {
        "schema": "owner-independent-same-feed-lifecycle-result-v1",
        "completed_utc": datetime.now(UTC).isoformat(),
        "source_pin_intact": not drift,
        "source_drift": drift,
        "profiles": summary,
        "full_python_ea_decision_parity": not drift and all_profiles_pass,
        "full_python_ea_exact_diagnostic_parity": not drift and exact_diagnostics_match,
        "parity_resolution": {
            "money_usd": REPORT_MONEY_TOLERANCE_USD,
            "initial_phase_start_skew_seconds": INITIAL_PHASE_START_MAX_SKEW_SEC,
            "admission_mode": "decision-equivalent with raw trace retained",
        },
        "authority": "offline research only; no broker operation or live qualification",
        "holdout_rows_analysed": 0,
        "broker_order_calls": 0,
        "spend_vnd": 0,
    }
    atomic_write_json(output / "receipt.json", receipt)
    atomic_write_json(
        output / "status.json",
        {
            "phase": "completed",
            "pid": os.getpid(),
            "utc": datetime.now(UTC).isoformat(),
            "receipt": str(output / "receipt.json"),
            "full_python_ea_decision_parity": receipt["full_python_ea_decision_parity"],
            "full_python_ea_exact_diagnostic_parity": receipt[
                "full_python_ea_exact_diagnostic_parity"
            ],
        },
    )
    return receipt


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--native-dir", type=Path, default=DEFAULT_NATIVE)
    parser.add_argument("--m1-dir", type=Path, default=DEFAULT_M1)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--preset-dir", type=Path, default=DEFAULT_PRESET_DIR)
    parser.add_argument("--profiles", nargs="+", default=["T3_BALANCED_EV", "C10_NEWS_ON"])
    args = parser.parse_args()
    try:
        receipt = run(args.native_dir, args.m1_dir, args.output, args.profiles, args.preset_dir)
        print(json.dumps(receipt, indent=2))
    except Exception as exc:
        if args.output.exists():
            atomic_write_json(
                args.output / "failure.json",
                {"error_type": type(exc).__name__, "message": str(exc), "utc": datetime.now(UTC).isoformat()},
            )
        raise


if __name__ == "__main__":
    main()
