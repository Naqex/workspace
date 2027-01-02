"""Single-owner Node2 T3 Demo runner.

Prearm mode is read-only. Run mode requires the merged, signed Demo contract;
the only entry-order call is guarded by validate_admission immediately before
the broker request.
"""

from __future__ import annotations

import argparse
import csv
import ctypes
import hashlib
import hmac
import importlib
import json
import math
import os
import re
import secrets
import sys
import time
from ctypes import wintypes
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Mapping

if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

try:
    from .node2_demo_execution import (
        DEFAULT_POLICY_PATH,
        DEMO_TRADE_MODE,
        DemoAccountSnapshot,
        DemoAdmission,
        DemoAdmissionRejected,
        DemoExecutionContractError,
        _finite,
        _metatester_processes,
        _mt5_files_root,
        _runtime_file,
        _windows_process_ids,
        load_policy,
        release_executor_lock,
        validate_admission,
        validate_arm,
        validate_demo_preset,
        validate_identity,
        validate_kill_flat,
    )
except ImportError:
    from node2_demo_execution import (  # type: ignore[no-redef]
        DEFAULT_POLICY_PATH,
        DEMO_TRADE_MODE,
        DemoAccountSnapshot,
        DemoAdmission,
        DemoAdmissionRejected,
        DemoExecutionContractError,
        _finite,
        _metatester_processes,
        _mt5_files_root,
        _runtime_file,
        _windows_process_ids,
        load_policy,
        release_executor_lock,
        validate_admission,
        validate_arm,
        validate_demo_preset,
        validate_identity,
        validate_kill_flat,
    )


_INTENT_HEADER = (
    "utc_ts",
    "account_login",
    "intent_id",
    "engine_id",
    "magic",
    "symbol",
    "side",
    "sl_price",
    "base_risk_pct",
    "risk_mult",
    "proposed_lots",
    "signal_price",
    "allowed_risk_pct",
    "tick_lag_ms",
    "contract_sku",
    "producer_auth",
)
_INTENT_ID = re.compile(r"^[A-Za-z0-9_.:-]{6,96}$")
_CURSOR_FILENAME = "node2-t3-demo-intent-cursor.json"
_SKIPS_FILENAME = "node2-t3-demo-intent-skips.jsonl"
_STOP_FILENAME = "NODE2_T3_DEMO_STOP.flag"
_INTENT_MAX_AGE_SECONDS = 120
_INTENT_FUTURE_TOLERANCE_SECONDS = 5
_MAX_INIT_TIMEOUT_SECONDS = 10
_MAX_FLATTEN_INIT_TIMEOUT_SECONDS = 60
_NON_FATAL_REJECT_RETCODES = frozenset(
    {
        10004,  # requote
        10006,  # rejected
        10007,  # canceled
        10013,  # invalid request
        10014,  # invalid volume
        10015,  # invalid price
        10016,  # invalid stops
        10017,  # trade disabled
        10018,  # market closed
        10019,  # no money
        10020,  # price changed
        10021,  # off quotes
        10024,  # too frequent requests
        10030,  # unsupported filling mode
        10033,  # order limit reached
        10034,  # volume limit reached
        10040,  # position limit reached
    }
)


class DemoRunnerError(RuntimeError):
    """Raised on runner state or broker boundary failures."""


class DemoIntentSkipped(DemoRunnerError):
    """Only this intent was skipped; the run may continue safely."""

    def __init__(
        self,
        message: str,
        *,
        intent_id: str | None = None,
        sent: bool = False,
    ) -> None:
        super().__init__(message)
        self.intent_id = intent_id
        self.sent = sent


@dataclass(frozen=True)
class DemoIntent:
    intent_id: str
    engine_id: str
    magic: int
    symbol: str
    side: str
    sl_price: float
    risk_mult: float
    proposed_lots: float
    signal_price: float
    account_login: int
    tick_lag_ms: int
    contract_sku: str
    signal_utc_ts: int = 0


def _atomic_json(path: Path, value: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    raw = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("utf-8")
    descriptor = os.open(
        temporary,
        os.O_WRONLY | os.O_CREAT | os.O_TRUNC,
        0o600,
    )
    try:
        os.write(descriptor, raw)
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
    os.replace(temporary, path)


def _append_jsonl(path: Path, value: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = (
        json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        + "\n"
    ).encode("utf-8")
    descriptor = os.open(
        path,
        os.O_WRONLY | os.O_CREAT | os.O_APPEND,
        0o600,
    )
    try:
        os.write(descriptor, raw)
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _write_exclusive(path: Path, raw: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(
        path,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL,
        0o600,
    )
    try:
        os.write(descriptor, raw)
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _archive_existing_file(path: Path) -> Path | None:
    if path.is_symlink():
        raise DemoRunnerError(f"Refusing to archive symlinked file: {path.name}")
    if not path.is_file():
        return None
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    suffix = secrets.token_hex(3)
    target = path.with_name(f"{path.stem}.archived-{stamp}-{suffix}{path.suffix}")
    os.replace(path, target)
    return target


def _log_intent_skip(
    policy: Mapping[str, Any],
    intent_id: str | None,
    reason: str,
    *,
    sent: bool = False,
) -> None:
    _append_jsonl(
        _runtime_file(policy, _SKIPS_FILENAME, "Demo intent skip log"),
        {
            "schema": "node2-t3-demo-intent-skip-v1",
            "captured_utc": datetime.now(UTC).isoformat(),
            "intent_id": intent_id,
            "reason": reason[:512],
            "sent": sent,
            "holdout_rows_analysed": 0,
            "spend_vnd": 0,
        },
    )


def _initialize_producer_key(
    policy: Mapping[str, Any],
) -> tuple[Path, Path]:
    filename = policy["executor"]["producer_key_filename"]
    runtime_path = _runtime_file(
        policy,
        filename,
        "Demo producer key",
    )
    mt5_path = _mt5_files_root(policy) / filename
    secret = secrets.token_hex(32).encode("ascii")
    _write_exclusive(runtime_path, secret)
    try:
        _write_exclusive(mt5_path, secret)
    except BaseException:
        runtime_path.unlink(missing_ok=True)
        raise
    return runtime_path, mt5_path


def _sdk() -> Any:
    return importlib.import_module("MetaTrader5")


def _mt5_initialized(
    sdk: Any,
    *,
    timeout_ms: int | None = None,
) -> bool:
    if timeout_ms is None:
        return sdk.initialize() is True
    return sdk.initialize(timeout=timeout_ms) is True


def _collect_runtime_snapshot(
    policy: Mapping[str, Any],
    *,
    arm: bool,
    require_flat: bool,
    initialize_timeout_ms: int | None = None,
    sdk: Any | None = None,
) -> DemoAccountSnapshot:
    sdk = sdk or _sdk()
    if not _mt5_initialized(sdk, timeout_ms=initialize_timeout_ms):
        raise DemoRunnerError("MT5 prearm IPC attach failed")
    try:
        account = sdk.account_info()
        terminal = sdk.terminal_info()
        positions = sdk.positions_get()
        orders = sdk.orders_get()
        if account is None or terminal is None or positions is None or orders is None:
            raise DemoRunnerError("MT5 prearm snapshot read failed")
        values = account._asdict()
        terminal_values = terminal._asdict()
        connected = terminal_values.get("connected")
        trade_allowed = terminal_values.get("trade_allowed")
        if type(connected) is not bool or type(trade_allowed) is not bool:
            raise DemoRunnerError("MT5 terminal state is not boolean")
        snapshot = DemoAccountSnapshot(
            actual_login=values.get("login"),
            actual_server=values.get("server"),
            trade_mode=values.get("trade_mode"),
            currency=values.get("currency"),
            leverage=values.get("leverage"),
            balance_usd=values.get("balance"),
            equity_usd=values.get("equity"),
            terminal_connected=connected,
            terminal_trade_allowed=trade_allowed,
            positions=len(positions),
            orders=len(orders),
            captured_utc=datetime.now(UTC).isoformat(),
            metatester_processes=_metatester_processes(),
        )
        login = snapshot.actual_login
        if (
            type(login) is not int
            or hashlib.sha256(str(login).encode("ascii")).hexdigest()
            != policy["account"]["expected_login_sha256"]
        ):
            raise DemoRunnerError("Prearm account login hash mismatch")
        validation_snapshot = (
            snapshot
            if require_flat
            else replace(snapshot, positions=0, orders=0)
        )
        validate_identity(
            validation_snapshot,
            expected_login=login,
            expected_server="FTMO-Demo",
            policy=policy,
            arm=arm,
            require_exact_capital=require_flat,
        )
        return snapshot
    finally:
        sdk.shutdown()


def _validate_deployed_pins(
    policy: Mapping[str, Any],
) -> dict[str, str]:
    executor = policy["executor"]
    source_raw = _runtime_file(
        policy,
        executor["bridge_source_filename"],
        "Demo bridge source",
    ).read_bytes()
    preset_raw = _runtime_file(
        policy,
        executor["preset_filename"],
        "Demo execution preset",
    ).read_bytes()
    source_sha = hashlib.sha256(source_raw).hexdigest()
    preset_sha = hashlib.sha256(preset_raw).hexdigest()
    if source_sha != policy["strategy"]["source_sha256"]:
        raise DemoRunnerError("Deployed Demo bridge source hash mismatch")
    validate_demo_preset(policy, preset_raw)
    binary_raw = _runtime_file(
        policy,
        policy["executor"]["binary_filename"],
        "Demo binary",
    ).read_bytes()
    return {
        "source_sha256": source_sha,
        "preset_sha256": preset_sha,
        "binary_sha256": hashlib.sha256(binary_raw).hexdigest(),
    }


def prearm_once(
    policy_path: Path = DEFAULT_POLICY_PATH,
    *,
    sdk: Any | None = None,
    arm: bool = False,
    require_flat: bool = True,
    initialize_timeout_ms: int | None = None,
) -> dict[str, Any]:
    policy = load_policy(policy_path)
    if initialize_timeout_ms is None:
        initialize_timeout_ms = (
            min(
                policy["executor"]["reconnect_grace_seconds"],
                _MAX_INIT_TIMEOUT_SECONDS,
            )
            * 1000
        )
    pins = _validate_deployed_pins(policy)
    snapshot = _collect_runtime_snapshot(
        policy,
        arm=arm,
        require_flat=require_flat,
        initialize_timeout_ms=initialize_timeout_ms,
        sdk=sdk,
    )
    captured = datetime.fromisoformat(snapshot.captured_utc).astimezone(UTC)
    age_ms = max(0, int((datetime.now(UTC) - captured).total_seconds() * 1000))
    heartbeat = {
        "schema": "node2-t3-demo-prearm-heartbeat-v1"
        if not arm
        else "node2-t3-demo-run-heartbeat-v1",
        "mode": "PREARM_READ_ONLY" if not arm else "ARMED_PAIRED_RUN",
        "captured_utc": snapshot.captured_utc,
        "snapshot_age_ms": age_ms,
        "snapshot_max_age_ms": policy["executor"]["snapshot_max_age_seconds"]
        * 1000,
        "account": asdict(snapshot),
        "pins": pins,
        "python_pid": os.getpid(),
        "order_send_count": 0,
        "holdout_rows_analysed": 0,
        "spend_vnd": 0,
        "armed": arm,
        "passed": age_ms <= policy["executor"]["snapshot_max_age_seconds"] * 1000,
    }
    heartbeat_path = _runtime_file(
        policy,
        policy["executor"]["heartbeat_filename"],
        "Demo heartbeat",
    )
    _atomic_json(heartbeat_path, heartbeat)
    if not heartbeat["passed"]:
        raise DemoRunnerError("Prearm snapshot exceeded the 5s contract")
    return heartbeat


_RECONNECTABLE_PREARM_ERRORS = frozenset(
    {
        "MT5 prearm IPC attach failed",
        "MT5 prearm snapshot read failed",
        "Terminal connectivity is not verified true",
    }
)


def _sdk_last_error(sdk: Any) -> dict[str, Any] | None:
    reader = getattr(sdk, "last_error", None)
    if not callable(reader):
        return None
    try:
        raw = reader()
    except Exception as exc:
        return {
            "read_error": f"{type(exc).__name__}:{str(exc)[:256]}",
        }
    if (
        isinstance(raw, tuple)
        and len(raw) == 2
        and type(raw[0]) is int
        and isinstance(raw[1], str)
    ):
        return {"code": raw[0], "message": raw[1][:256]}
    return {
        "value": str(raw)[:256],
    }


def _write_reconnect_heartbeat(
    policy: Mapping[str, Any],
    *,
    deadline: datetime,
    completed: dict[str, Any],
    diagnostics: dict[str, Any],
    mode: str,
) -> None:
    completed["reconnect_diagnostics"] = diagnostics
    _atomic_json(
        _runtime_file(
            policy,
            policy["executor"]["heartbeat_filename"],
            "Demo heartbeat",
        ),
        {
            "schema": "node2-t3-demo-run-heartbeat-v1",
            "mode": mode,
            "captured_utc": datetime.now(UTC).isoformat(),
            "deadline_utc": deadline.astimezone(UTC).isoformat(),
            "lease_armed": True,
            "armed": False,
            "order_intake_blocked": True,
            "order_send_count": completed["order_send_count"],
            "entries_seen": completed["entries_seen"],
            "passed": False,
            "reconnect_diagnostics": diagnostics,
        },
    )


def _prearm_with_reconnect(
    policy_path: Path,
    *,
    sdk: Any,
    poll_seconds: float,
    deadline: datetime,
    completed: dict[str, Any],
    stop_path: Path | None = None,
) -> dict[str, Any]:
    policy = load_policy(policy_path)
    grace_seconds = policy["executor"]["reconnect_grace_seconds"]
    started = time.monotonic()
    attempts = 0
    failures = 0
    while True:
        if stop_path is not None and stop_path.exists():
            raise DemoRunnerError("Stop flag detected during MT5 reconnect")
        elapsed_seconds = max(0.0, time.monotonic() - started)
        remaining_seconds = (
            deadline.astimezone(UTC) - datetime.now(UTC)
        ).total_seconds()
        remaining_grace_seconds = grace_seconds - elapsed_seconds
        initialize_timeout_ms = max(
            1,
            int(
                min(
                    remaining_grace_seconds,
                    remaining_seconds,
                    _MAX_INIT_TIMEOUT_SECONDS,
                )
                * 1000
            ),
        )
        if remaining_grace_seconds <= 0 or remaining_seconds <= 0:
            reason = (
                "MT5 reconnect grace expired before another attach"
                if remaining_grace_seconds <= 0
                else "MT5 reconnect authorization deadline expired before attach"
            )
            diagnostics = {
                "attempts": attempts,
                "failures": failures,
                "elapsed_ms": int(elapsed_seconds * 1000),
                "grace_ms": grace_seconds * 1000,
                "recovered": False,
                "last_error_type": "DemoRunnerError",
                "last_error": reason,
                "sdk_last_error": _sdk_last_error(sdk),
                "retryable": False,
                "will_retry": False,
            }
            _write_reconnect_heartbeat(
                policy,
                deadline=deadline,
                completed=completed,
                diagnostics=diagnostics,
                mode="ARMED_PAIRED_RECONNECT_BLOCKED",
            )
            raise DemoRunnerError(reason)
        attempts += 1
        try:
            heartbeat = prearm_once(
                policy_path,
                sdk=sdk,
                arm=True,
                require_flat=False,
                initialize_timeout_ms=initialize_timeout_ms,
            )
        except (DemoRunnerError, DemoExecutionContractError) as exc:
            failures += 1
            elapsed_seconds = max(0.0, time.monotonic() - started)
            remaining_seconds = (
                deadline.astimezone(UTC) - datetime.now(UTC)
            ).total_seconds()
            retryable = str(exc) in _RECONNECTABLE_PREARM_ERRORS
            will_retry = (
                retryable
                and elapsed_seconds < grace_seconds
                and remaining_seconds > 0
            )
            diagnostics = {
                "attempts": attempts,
                "failures": failures,
                "elapsed_ms": int(elapsed_seconds * 1000),
                "grace_ms": grace_seconds * 1000,
                "recovered": False,
                "last_error_type": type(exc).__name__,
                "last_error": str(exc)[:256],
                "sdk_last_error": _sdk_last_error(sdk),
                "retryable": retryable,
                "will_retry": will_retry,
            }
            _write_reconnect_heartbeat(
                policy,
                deadline=deadline,
                completed=completed,
                diagnostics=diagnostics,
                mode=(
                    "ARMED_PAIRED_RECONNECT_WAIT"
                    if will_retry
                    else "ARMED_PAIRED_RECONNECT_BLOCKED"
                ),
            )
            if not will_retry:
                raise
            sleep_seconds = min(
                poll_seconds,
                grace_seconds - elapsed_seconds,
                remaining_seconds,
            )
            if sleep_seconds <= 0:
                raise
            time.sleep(sleep_seconds)
            continue
        elapsed_seconds = max(0.0, time.monotonic() - started)
        deadline_expired = datetime.now(UTC) >= deadline.astimezone(UTC)
        grace_expired = failures > 0 and elapsed_seconds >= grace_seconds
        if deadline_expired or grace_expired:
            reason = (
                "MT5 reconnect completed after authorization deadline"
                if deadline_expired
                else "MT5 reconnect completed after grace limit"
            )
            diagnostics = {
                "attempts": attempts,
                "failures": failures,
                "elapsed_ms": int(elapsed_seconds * 1000),
                "grace_ms": grace_seconds * 1000,
                "recovered": False,
                "last_error_type": "DemoRunnerError",
                "last_error": reason,
                "sdk_last_error": _sdk_last_error(sdk),
                "retryable": False,
                "will_retry": False,
            }
            _write_reconnect_heartbeat(
                policy,
                deadline=deadline,
                completed=completed,
                diagnostics=diagnostics,
                mode="ARMED_PAIRED_RECONNECT_BLOCKED",
            )
            raise DemoRunnerError(reason)
        diagnostics = completed.get("reconnect_diagnostics")
        if failures > 0 or not (
            isinstance(diagnostics, dict)
            and (
                diagnostics.get("failures", 0) > 0
                or diagnostics.get("recovered") is True
            )
        ):
            diagnostics = {
                "attempts": attempts,
                "failures": failures,
                "elapsed_ms": int(elapsed_seconds * 1000),
                "grace_ms": grace_seconds * 1000,
                "recovered": failures > 0,
                "last_error_type": None,
                "last_error": None,
                "sdk_last_error": None,
                "retryable": False,
                "will_retry": False,
            }
        completed["reconnect_diagnostics"] = diagnostics
        heartbeat = {
            **heartbeat,
            "reconnect_diagnostics": diagnostics,
        }
        _atomic_json(
            _runtime_file(
                policy,
                policy["executor"]["heartbeat_filename"],
                "Demo heartbeat",
            ),
            heartbeat,
        )
        return heartbeat


def prearm_loop(
    policy_path: Path,
    *,
    interval_seconds: float = 1.0,
    sdk: Any | None = None,
) -> None:
    if interval_seconds <= 0 or interval_seconds > 5:
        raise DemoRunnerError("Prearm interval must be within 5 seconds")
    while True:
        try:
            prearm_once(policy_path, sdk=sdk)
        except BaseException as exc:
            policy = load_policy(policy_path)
            _atomic_json(
                _runtime_file(
                    policy,
                    policy["executor"]["heartbeat_filename"],
                    "Demo heartbeat",
                ),
                {
                    "schema": "node2-t3-demo-prearm-heartbeat-v1",
                    "mode": "PREARM_READ_ONLY_BLOCKED",
                    "captured_utc": datetime.now(UTC).isoformat(),
                    "python_pid": os.getpid(),
                    "armed": False,
                    "passed": False,
                    "error_type": type(exc).__name__,
                    "error": str(exc),
                    "order_send_count": 0,
                },
            )
        time.sleep(interval_seconds)


def parse_intent(
    row: Mapping[str, str],
    *,
    policy: Mapping[str, Any],
) -> DemoIntent:
    if set(row) != set(_INTENT_HEADER):
        raise DemoRunnerError("Demo intent CSV header drifted")
    intent_id = row["intent_id"]
    if not _INTENT_ID.fullmatch(intent_id):
        raise DemoRunnerError("Demo intent ID is invalid")
    producer_auth = row["producer_auth"]
    if (
        not isinstance(producer_auth, str)
        or not re.fullmatch(r"[0-9a-f]{64}", producer_auth)
    ):
        raise DemoRunnerError("Demo intent producer authentication is invalid")
    try:
        signal_utc_ts = int(row["utc_ts"])
        login = int(row["account_login"])
        magic = int(row["magic"])
        tick_lag_ms = int(row["tick_lag_ms"])
    except ValueError as exc:
        raise DemoRunnerError("Demo intent integers are invalid") from exc
    if hashlib.sha256(str(login).encode("ascii")).hexdigest() != policy[
        "account"
    ]["expected_login_sha256"]:
        raise DemoRunnerError("Demo intent account login hash mismatch")
    if magic < 20261120 or magic > 20261199:
        raise DemoRunnerError("Demo intent magic is outside the T3 range")
    if row["contract_sku"] != policy["strategy"]["contract_sku"]:
        raise DemoRunnerError("Demo intent contract SKU drifted")
    side = row["side"]
    if side not in {"BUY", "SELL"}:
        raise DemoRunnerError("Demo intent side is invalid")
    if tick_lag_ms < 0:
        raise DemoRunnerError("Demo intent tick lag is negative")
    if tick_lag_ms > 5000:
        raise DemoIntentSkipped(
            "Demo intent tick lag exceeds the pinned contract",
            intent_id=intent_id,
        )
    values = {
        name: _finite(float(row[name]), name)
        for name in (
            "sl_price",
            "risk_mult",
            "proposed_lots",
            "signal_price",
        )
    }
    if values["sl_price"] <= 0 or values["proposed_lots"] <= 0:
        raise DemoRunnerError("Demo intent SL or lots are invalid")
    return DemoIntent(
        intent_id=intent_id,
        engine_id=row["engine_id"],
        magic=magic,
        symbol=row["symbol"],
        side=side,
        sl_price=values["sl_price"],
        risk_mult=values["risk_mult"],
        proposed_lots=values["proposed_lots"],
        signal_price=values["signal_price"],
        account_login=login,
        tick_lag_ms=tick_lag_ms,
        contract_sku=row["contract_sku"],
        signal_utc_ts=signal_utc_ts,
    )


def _verify_intent_producer(
    row: Mapping[str, str],
    producer_key: bytes,
) -> None:
    payload = "|".join(
        (
            row["utc_ts"],
            row["account_login"],
            row["intent_id"],
            row["engine_id"],
            row["magic"],
            row["symbol"],
            row["side"],
            row["sl_price"],
            row["base_risk_pct"],
            row["risk_mult"],
            row["proposed_lots"],
            row["signal_price"],
            row["allowed_risk_pct"],
            row["tick_lag_ms"],
            row["contract_sku"],
        )
    )
    expected = hashlib.sha256(
        producer_key + b"|" + payload.encode("utf-8")
    ).hexdigest()
    if not hmac.compare_digest(row["producer_auth"], expected):
        raise DemoRunnerError("Demo intent producer authentication failed")


def _read_new_intents(
    intent_path: Path,
    cursor_path: Path,
    policy: Mapping[str, Any],
) -> list[tuple[DemoIntent | DemoIntentSkipped, int]]:
    if not intent_path.is_file():
        return []
    raw = intent_path.read_bytes()
    cursor = 0
    processed_ids: list[str] = []
    if cursor_path.is_file():
        state = json.loads(cursor_path.read_text(encoding="utf-8"))
        candidate = state.get("offset")
        if type(candidate) is not int or candidate <= 0 or candidate > len(raw):
            raise DemoRunnerError("Demo intent cursor offset is invalid")
        cursor = candidate
        expected_prefix = state.get("prefix_sha256")
        if (
            cursor > 0
            and (
                not isinstance(expected_prefix, str)
                or hashlib.sha256(raw[:cursor]).hexdigest() != expected_prefix
            )
        ):
            raise DemoRunnerError("Demo intent cursor prefix was replaced or rewritten")
        candidate_ids = state.get("processed_intent_ids")
        if (
            not isinstance(candidate_ids, list)
            or any(not isinstance(value, str) for value in candidate_ids)
        ):
            raise DemoRunnerError("Demo intent cursor IDs are invalid")
        processed_ids = candidate_ids
    tail = raw[cursor:] if cursor else raw
    lines = tail.splitlines(keepends=True)
    complete_lines = [line for line in lines if line.endswith((b"\n", b"\r"))]
    if not complete_lines:
        return []
    decoded = [line.decode("utf-8").rstrip("\r\n") for line in complete_lines]
    if cursor == 0:
        header = next(csv.reader([decoded[0]]))
        if tuple(header) != _INTENT_HEADER:
            raise DemoRunnerError("Demo intent CSV header drifted")
        decoded = decoded[1:]
        row_lines = complete_lines[1:]
        base_offset = len(complete_lines[0])
    else:
        row_lines = complete_lines
        base_offset = 0
    parsed: list[tuple[DemoIntent | DemoIntentSkipped, int]] = []
    producer_key_path = _runtime_file(
        policy,
        policy["executor"]["producer_key_filename"],
        "Demo producer key",
    )
    producer_key = producer_key_path.read_bytes()
    offset = cursor + base_offset
    for line, raw_line in zip(decoded, row_lines):
        row = next(csv.DictReader([line], fieldnames=_INTENT_HEADER))
        _verify_intent_producer(row, producer_key)
        try:
            intent = parse_intent(row, policy=policy)
        except DemoIntentSkipped as exc:
            if not exc.intent_id:
                raise
            if exc.intent_id in processed_ids:
                raise DemoRunnerError("Demo intent ID replay detected") from exc
            parsed.append((exc, offset + len(raw_line)))
            processed_ids.append(exc.intent_id)
            offset += len(raw_line)
            continue
        if intent.intent_id in processed_ids:
            raise DemoRunnerError("Demo intent ID replay detected")
        parsed.append((intent, offset + len(raw_line)))
        processed_ids.append(intent.intent_id)
        offset += len(raw_line)
    return parsed


def _commit_cursor(
    cursor_path: Path,
    intent_path: Path,
    offset: int,
    intent_id: str,
) -> None:
    raw = intent_path.read_bytes()
    if offset <= 0 or offset > len(raw):
        raise DemoRunnerError("Demo intent cursor offset is out of range")
    previous_ids: list[str] = []
    if cursor_path.is_file():
        state = json.loads(cursor_path.read_text(encoding="utf-8"))
        candidate_ids = state.get("processed_intent_ids", [])
        if not isinstance(candidate_ids, list):
            raise DemoRunnerError("Demo intent cursor IDs are invalid")
        previous_ids = candidate_ids
    if intent_id in previous_ids:
        raise DemoRunnerError("Demo intent ID replay detected")
    previous_ids = [*previous_ids, intent_id]
    _atomic_json(
        cursor_path,
        {
            "schema": "node2-t3-demo-intent-cursor-v1",
            "offset": offset,
            "prefix_sha256": hashlib.sha256(raw[:offset]).hexdigest(),
            "processed_intent_ids": previous_ids[-10000:],
            "updated_utc": datetime.now(UTC).isoformat(),
        },
    )


def _deviation_points(symbol: str) -> int:
    """Match CNaqexPropGuard::RecommendedDeviationPoints (avoid matching USDJPY as US*)."""
    upper = symbol.upper()
    if any(
        token in upper
        for token in (
            "US100",
            "NAS100",
            "NDX",
            "USTEC",
            "US500",
            "SPX",
            "US30",
            "GER40",
            "DE40",
            "DAX",
            "UK100",
            "FTSE",
        )
    ):
        return 450
    if "XAU" in upper or "XAG" in upper:
        return 80
    return 35


def _filling_mode(sdk: Any, symbol_info: Any) -> int:
    filling = int(symbol_info._asdict()["filling_mode"])
    candidates = (
        (sdk.ORDER_FILLING_IOC, 1 << 1),
        (sdk.ORDER_FILLING_RETURN, 1 << 2),
        (sdk.ORDER_FILLING_FOK, 1 << 0),
    )
    for mode, mask in candidates:
        if filling & mask:
            return int(mode)
    raise DemoRunnerError("Symbol has no supported broker filling mode")


class _TransientSessionError(DemoRunnerError):
    """Connectivity or trade-disabled state that may recover later."""


def _account_session_state(sdk: Any) -> tuple[Any, Any, Any, Any]:
    account = sdk.account_info()
    terminal = sdk.terminal_info()
    positions = sdk.positions_get()
    orders = sdk.orders_get()
    if account is None or terminal is None or positions is None or orders is None:
        raise _TransientSessionError("MT5 entry snapshot unavailable")
    if (
        type(account._asdict().get("trade_mode")) is not int
        or account._asdict()["trade_mode"] != DEMO_TRADE_MODE
    ):
        raise DemoRunnerError("MT5 is not connected, trade-enabled, and Demo")
    if (
        terminal._asdict().get("connected") is not True
        or terminal._asdict().get("trade_allowed") is not True
    ):
        raise _TransientSessionError("MT5 is not connected, trade-enabled, and Demo")
    return account, terminal, positions, orders


def _send_broker_request(
    sdk: Any,
    request_factory: Callable[[Any], Mapping[str, Any]],
    *,
    purpose: str,
    admission: DemoAdmission | None = None,
    policy_path: Path = DEFAULT_POLICY_PATH,
    admission_validator: Callable[..., Any] = validate_admission,
    before_send: Callable[[], None] | None = None,
) -> Any:
    if purpose == "ENTRY" and admission is None:
        raise DemoRunnerError("Entry request is missing admission")
    if purpose not in {"ENTRY", "KILL_FLAT"}:
        raise DemoRunnerError("Unknown broker request purpose")
    if not _mt5_initialized(sdk):
        if purpose == "ENTRY":
            raise DemoIntentSkipped("MT5 send-boundary attach failed")
        raise DemoRunnerError("MT5 send-boundary attach failed")
    try:
        _account_session_state(sdk)
    except _TransientSessionError as exc:
        if purpose == "ENTRY":
            raise DemoIntentSkipped(str(exc)) from exc
        raise
    request = request_factory(sdk)
    if before_send is not None:
        before_send()
    if purpose == "ENTRY":
        try:
            approved_volume = admission_validator(admission, policy_path=policy_path)
        except DemoAdmissionRejected as exc:
            raise DemoIntentSkipped(str(exc)) from exc
        if approved_volume is not None:
            approved_volume = _finite(approved_volume, "approved_volume")
            if approved_volume <= 0:
                raise DemoIntentSkipped("Admitted volume must be positive")
            if not isinstance(request, dict):
                raise DemoRunnerError("Entry request must be mutable to apply admitted volume")
            request["volume"] = approved_volume
        if not _mt5_initialized(sdk):
            raise DemoIntentSkipped("MT5 post-admission attach failed")
        try:
            _account_session_state(sdk)
        except _TransientSessionError as exc:
            raise DemoIntentSkipped(str(exc)) from exc
    result = sdk.order_send(dict(request))
    if result is None:
        raise DemoRunnerError("Broker order_send returned None")
    return result


def _signed_pnl(sdk: Any, side: str, symbol: str, lots: float, first: float, last: float) -> float:
    first = _finite(first, "tca_first_price")
    last = _finite(last, "tca_last_price")
    # Zero price distance has zero PnL; MT5 order_calc_profit may return None when first == last.
    if abs(first - last) <= 1e-12:
        return 0.0
    order_type = sdk.ORDER_TYPE_BUY if side == "BUY" else sdk.ORDER_TYPE_SELL
    value = sdk.order_calc_profit(order_type, symbol, lots, first, last)
    if value is None:
        raise DemoRunnerError(
            f"MT5 order_calc_profit failed for TCA ({_sdk_last_error(sdk)})"
        )
    return _finite(value, "tca_profit")


_DEAL_HISTORY_RETRY_ATTEMPTS = 21  # 20 sleeps x 0.15s = 3.0s bounded wait
_DEAL_HISTORY_RETRY_SECONDS = 0.15


def _order_deals(sdk: Any, result: Any) -> list[dict[str, Any]] | None:
    """Return deal dicts matching result.order over a ±1 day window for broker UTC offset."""
    now = datetime.now(UTC)
    deals = sdk.history_deals_get(now - timedelta(days=1), now + timedelta(days=1))
    if deals is None:
        return None
    order = int(getattr(result, "order", 0))
    return [d for d in (deal._asdict() for deal in deals) if int(d.get("order", -1)) == order]


def _resolve_deal_fill(
    sdk: Any,
    result: Any,
    *,
    attempts: int = _DEAL_HISTORY_RETRY_ATTEMPTS,
    retry_seconds: float = _DEAL_HISTORY_RETRY_SECONDS,
) -> tuple[float | None, int | None]:
    """Resolve (fill_price, deal_ticket) with a 3s deal-history wait and open-position fallback."""
    max_attempts = max(1, attempts)
    order = int(getattr(result, "order", 0))
    for attempt in range(max_attempts):
        matches = _order_deals(sdk, result)
        if matches:
            weighted = 0.0
            total_vol = 0.0
            matched_deal: int | None = None
            for values in matches:
                price = float(values.get("price", 0.0) or 0.0)
                vol = float(values.get("volume", 0.0) or 0.0)
                ticket = int(values.get("ticket", 0) or 0)
                if ticket > 0 and matched_deal is None:
                    matched_deal = ticket
                if price > 0.0 and vol > 0.0:
                    weighted += price * vol
                    total_vol += vol
            if total_vol > 0.0:
                return (weighted / total_vol, matched_deal)
        if attempt + 1 < max_attempts:
            time.sleep(retry_seconds)
    # Fallback for MT5 hedging accounts when deal history still lags beyond 3s.
    if order > 0:
        positions = sdk.positions_get()
        if positions:
            for pos in positions:
                pv = pos._asdict()
                if int(pv.get("ticket", -1)) == order or int(pv.get("identifier", -1)) == order:
                    open_px = float(pv.get("price_open", 0.0) or 0.0)
                    if open_px > 0.0:
                        return (open_px, None)
    return (None, None)


def _deal_fill_price(
    sdk: Any,
    result: Any,
    *,
    attempts: int = _DEAL_HISTORY_RETRY_ATTEMPTS,
    retry_seconds: float = _DEAL_HISTORY_RETRY_SECONDS,
) -> float | None:
    """Resolve executed fill price from deal history (or open position fallback)."""
    fill_px, _ = _resolve_deal_fill(
        sdk,
        result,
        attempts=attempts,
        retry_seconds=retry_seconds,
    )
    return fill_px


def _deal_commission(sdk: Any, result: Any) -> float:
    matches = _order_deals(sdk, result)
    if matches is None:
        raise DemoRunnerError("MT5 deal history read returned None")
    if not matches:
        return 0.0
    return sum(abs(float(values.get("commission", 0.0))) for values in matches)


def _request_price(tick: Any, side: str) -> float:
    values = tick._asdict()
    return _finite(values["ask"] if side == "BUY" else values["bid"], "request_price")


def _execute_intent(
    intent: DemoIntent,
    *,
    policy_path: Path,
    sdk: Any,
    admission_validator: Callable[..., Any] = validate_admission,
    before_send: Callable[[], None] | None = None,
) -> dict[str, Any]:
    admission = DemoAdmission(
        engine_id=intent.engine_id,
        symbol=intent.symbol,
        side=intent.side,
        sl_price=intent.sl_price,
        risk_mult=intent.risk_mult,
        proposed_lots=intent.proposed_lots,
    )
    policy = load_policy(policy_path)
    if not _mt5_initialized(sdk):
        raise DemoIntentSkipped(
            "MT5 execution attach failed after admission",
            intent_id=intent.intent_id,
        )
    try:
        try:
            account, terminal, _, _ = _account_session_state(sdk)
        except _TransientSessionError as exc:
            raise DemoIntentSkipped(str(exc), intent_id=intent.intent_id) from exc
        if hashlib.sha256(
            str(account._asdict()["login"]).encode("ascii")
        ).hexdigest() != policy["account"]["expected_login_sha256"]:
            raise DemoRunnerError("MT5 account changed after admission")
        symbol_info = sdk.symbol_info(intent.symbol)
        tick = sdk.symbol_info_tick(intent.symbol)
        if symbol_info is None or tick is None:
            raise DemoIntentSkipped(
                "MT5 send-boundary quote/spec unavailable",
                intent_id=intent.intent_id,
            )
        request_price = _request_price(tick, intent.side)
        context: dict[str, Any] = {}

        def build_request(attached_sdk: Any) -> Mapping[str, Any]:
            try:
                account_after, _, _, _ = _account_session_state(attached_sdk)
            except _TransientSessionError as exc:
                raise DemoIntentSkipped(str(exc), intent_id=intent.intent_id) from exc
            if hashlib.sha256(
                str(account_after._asdict()["login"]).encode("ascii")
            ).hexdigest() != policy["account"]["expected_login_sha256"]:
                raise DemoRunnerError("MT5 account changed at broker send boundary")
            fresh_symbol = attached_sdk.symbol_info(intent.symbol)
            fresh_tick = attached_sdk.symbol_info_tick(intent.symbol)
            if fresh_symbol is None or fresh_tick is None:
                raise DemoIntentSkipped(
                    "MT5 send-boundary quote/spec unavailable",
                    intent_id=intent.intent_id,
                )
            fresh_price = _request_price(fresh_tick, intent.side)
            digits = fresh_symbol._asdict().get("digits")
            sl_price = (
                round(intent.sl_price, digits)
                if type(digits) is int and digits >= 0
                else intent.sl_price
            )
            context["symbol_info"] = fresh_symbol
            context["tick"] = fresh_tick
            context["request_price"] = fresh_price
            context["started_ns"] = time.perf_counter_ns()
            req = {
                "action": attached_sdk.TRADE_ACTION_DEAL,
                "symbol": intent.symbol,
                "volume": intent.proposed_lots,
                "type": attached_sdk.ORDER_TYPE_BUY
                if intent.side == "BUY"
                else attached_sdk.ORDER_TYPE_SELL,
                "price": fresh_price,
                "sl": sl_price,
                "tp": 0.0,
                "deviation": _deviation_points(intent.symbol),
                "magic": intent.magic,
                "comment": intent.intent_id[:31],
                "type_time": attached_sdk.ORDER_TIME_GTC,
                "type_filling": _filling_mode(attached_sdk, fresh_symbol),
            }
            context["request"] = req
            return req

        try:
            result = _send_broker_request(
                sdk,
                build_request,
                purpose="ENTRY",
                admission=admission,
                policy_path=policy_path,
                admission_validator=admission_validator,
                before_send=before_send,
            )
        except DemoIntentSkipped as exc:
            if exc.intent_id is None:
                raise DemoIntentSkipped(
                    str(exc),
                    intent_id=intent.intent_id,
                    sent=exc.sent,
                ) from exc
            raise
        latency_ms = (
            time.perf_counter_ns() - int(context["started_ns"])
        ) / 1_000_000.0
        request_price = _finite(context["request_price"], "request_price")
        sent_volume = _finite(context["request"]["volume"], "sent_volume")
        symbol_info = context["symbol_info"]
        tick = context["tick"]
        values = result._asdict()
        retcode = values.get("retcode")
        success = (
            retcode == sdk.TRADE_RETCODE_DONE
            or retcode == sdk.TRADE_RETCODE_DONE_PARTIAL
        )
        fill_price = _finite(values.get("price"), "fill_price") if success else math.nan
        spread = abs(
            _finite(tick._asdict()["ask"], "tick.ask")
            - _finite(tick._asdict()["bid"], "tick.bid")
        )
        spread_cost = 0.0
        slippage_cost = 0.0
        commission = 0.0
        tca_calc_errors: list[str] = []
        deal_ticket = int(values.get("deal", 0) or 0)
        if success:
            mid = (
                _finite(tick._asdict()["ask"], "tick.ask")
                + _finite(tick._asdict()["bid"], "tick.bid")
            ) / 2.0
            try:
                # Worse entry moves in the order's profit direction (BUY: higher, SELL: lower).
                spread_cost = max(
                    0.0,
                    _signed_pnl(
                        sdk,
                        intent.side,
                        intent.symbol,
                        sent_volume,
                        mid,
                        request_price,
                    ),
                )
            except Exception as exc:
                tca_calc_errors.append(f"spread:{type(exc).__name__}:{str(exc)[:256]}")
            # Query deal history after spread IPC so MT5 finishes committing async market-exec deals.
            if fill_price <= 0.0 or deal_ticket <= 0:
                try:
                    resolved_fill, resolved_deal = _resolve_deal_fill(
                        sdk,
                        result,
                        attempts=_DEAL_HISTORY_RETRY_ATTEMPTS if fill_price <= 0.0 else 1,
                    )
                    if fill_price <= 0.0 and resolved_fill is not None and resolved_fill > 0.0:
                        fill_price = _finite(resolved_fill, "deal_fill_price")
                    if deal_ticket <= 0 and resolved_deal is not None and resolved_deal > 0:
                        deal_ticket = resolved_deal
                except Exception as exc:
                    tca_calc_errors.append(
                        f"fill_price:{type(exc).__name__}:{str(exc)[:256]}"
                    )
            try:
                if fill_price <= 0.0:
                    tca_calc_errors.append("slippage:missing_fill_price")
                else:
                    slippage_cost = max(
                        0.0,
                        _signed_pnl(
                            sdk,
                            intent.side,
                            intent.symbol,
                            sent_volume,
                            request_price,
                            fill_price,
                        ),
                    )
            except Exception as exc:
                tca_calc_errors.append(f"slippage:{type(exc).__name__}:{str(exc)[:256]}")
            try:
                commission = _deal_commission(sdk, result)
            except Exception as exc:
                tca_calc_errors.append(f"commission:{type(exc).__name__}:{str(exc)[:256]}")
        modeled_1x = spread_cost + commission
        observed = modeled_1x + slippage_cost
        ratio = observed / max(modeled_1x, 1e-9)
        cost_band = (
            "UNKNOWN"
            if tca_calc_errors
            else ("1.5x" if abs(ratio - 1.5) < abs(ratio - 1.0) else "1.0x")
        )
        receipt = {
            "schema": "node2-t3-demo-tca-v1",
            "captured_utc": datetime.now(UTC).isoformat(),
            "intent": asdict(intent),
            "volume": sent_volume,
            "request_price": request_price,
            "fill_price": fill_price if success else None,
            "spread_points": spread
            / _finite(symbol_info._asdict()["point"], "symbol.point"),
            "latency_ms": latency_ms,
            "slippage_cost_usd": slippage_cost,
            "spread_cost_usd": spread_cost,
            "commission_usd": commission,
            "observed_friction_usd": observed,
            "modeled_friction_1x_usd": modeled_1x,
            "modeled_friction_1_5x_usd": modeled_1x * 1.5,
            "nearest_cost_band": cost_band,
            "tca_calc_errors": tca_calc_errors,
            "retcode": retcode,
            "retcode_comment": values.get("comment"),
            "order": values.get("order"),
            "deal": deal_ticket,
            "success": success,
            "holdout_rows_analysed": 0,
            "spend_vnd": 0,
        }
        _append_jsonl(
            _runtime_file(
                policy,
                policy["executor"]["tca_filename"],
                "Demo TCA receipt",
            ),
            receipt,
        )
        if not success:
            message = f"Broker rejected Demo order: {retcode} {values.get('comment')}"
            if retcode in _NON_FATAL_REJECT_RETCODES:
                raise DemoIntentSkipped(
                    message,
                    intent_id=intent.intent_id,
                    sent=True,
                )
            raise DemoRunnerError(message)
        return receipt
    finally:
        sdk.shutdown()


def _flatten_all(
    sdk: Any,
    *,
    policy_path: Path,
) -> dict[str, int]:
    policy = load_policy(policy_path)
    grace_seconds = policy["executor"]["reconnect_grace_seconds"]
    if not _mt5_initialized(
        sdk,
        timeout_ms=min(grace_seconds, _MAX_FLATTEN_INIT_TIMEOUT_SECONDS) * 1000,
    ):
        raise DemoRunnerError("MT5 kill-flat attach failed")
    sent = 0
    try:
        connect_deadline = time.monotonic() + grace_seconds
        while True:
            terminal = sdk.terminal_info()
            if (
                terminal is not None
                and terminal._asdict().get("connected") is True
            ):
                break
            if time.monotonic() >= connect_deadline:
                raise DemoRunnerError("MT5 kill-flat terminal is not connected")
            time.sleep(1)
        positions = sdk.positions_get()
        orders = sdk.orders_get()
        if positions is None or orders is None:
            raise DemoRunnerError("MT5 kill-flat state read failed")
        for position in positions:
            values = position._asdict()
            symbol = str(values["symbol"])
            symbol_info = sdk.symbol_info(symbol)
            filling_mode = sdk.ORDER_FILLING_IOC
            if symbol_info is not None:
                try:
                    filling_mode = _filling_mode(sdk, symbol_info)
                except DemoRunnerError:
                    filling_mode = sdk.ORDER_FILLING_IOC
            request = {
                "action": sdk.TRADE_ACTION_DEAL,
                "position": int(values["ticket"]),
                "symbol": symbol,
                "volume": float(values["volume"]),
                "type": sdk.ORDER_TYPE_SELL
                if int(values["type"]) == sdk.POSITION_TYPE_BUY
                else sdk.ORDER_TYPE_BUY,
                "price": 0.0,
                "deviation": _deviation_points(symbol),
                "magic": int(values["magic"]),
                "comment": "NODE2_KILL_FLAT",
                "type_time": sdk.ORDER_TIME_GTC,
                "type_filling": filling_mode,
            }
            result = _send_broker_request(
                sdk,
                lambda attached_sdk, value=request: value,
                purpose="KILL_FLAT",
                policy_path=policy_path,
            )
            if result._asdict().get("retcode") not in {
                sdk.TRADE_RETCODE_DONE,
                sdk.TRADE_RETCODE_DONE_PARTIAL,
            }:
                raise DemoRunnerError("Kill-flat position close rejected")
            sent += 1
        for order in orders:
            values = order._asdict()
            request = {
                "action": sdk.TRADE_ACTION_REMOVE,
                "order": int(values["ticket"]),
            }
            result = _send_broker_request(
                sdk,
                lambda attached_sdk, value=request: value,
                purpose="KILL_FLAT",
                policy_path=policy_path,
            )
            if result._asdict().get("retcode") != sdk.TRADE_RETCODE_DONE:
                raise DemoRunnerError("Kill-flat order cancel rejected")
            sent += 1
        deadline = time.monotonic() + int(
            policy["kill_flat"]["max_close_wait_seconds"]
        )
        while time.monotonic() < deadline:
            remaining_positions = sdk.positions_get()
            remaining_orders = sdk.orders_get()
            if remaining_positions is None or remaining_orders is None:
                raise DemoRunnerError("MT5 kill-flat confirmation read failed")
            if len(remaining_positions) == 0 and len(remaining_orders) == 0:
                break
            time.sleep(0.5)
        if len(remaining_positions) != 0 or len(remaining_orders) != 0:
            raise DemoRunnerError("Kill-flat positions/orders remain before MT5 stop")
    finally:
        sdk.shutdown()
    return {"requests_sent": sent}


def _terminal_processes() -> int:
    return len(_process_ids({"terminal64.exe"}))


def _graceful_close_terminal() -> None:
    if os.name != "nt":
        raise DemoRunnerError("Kill-flat terminal close requires Windows")
    pids = set(_process_ids({"terminal64.exe"}))
    if not pids:
        return
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    callback_type = ctypes.WINFUNCTYPE(
        ctypes.wintypes.BOOL,
        ctypes.wintypes.HWND,
        ctypes.wintypes.LPARAM,
    )
    user32.EnumWindows.argtypes = (
        callback_type,
        ctypes.wintypes.LPARAM,
    )
    user32.EnumWindows.restype = ctypes.wintypes.BOOL
    user32.GetWindowThreadProcessId.argtypes = (
        ctypes.wintypes.HWND,
        ctypes.POINTER(ctypes.wintypes.DWORD),
    )
    user32.GetWindowThreadProcessId.restype = ctypes.wintypes.DWORD
    user32.PostMessageW.argtypes = (
        ctypes.wintypes.HWND,
        ctypes.wintypes.UINT,
        ctypes.wintypes.WPARAM,
        ctypes.wintypes.LPARAM,
    )
    user32.PostMessageW.restype = ctypes.wintypes.BOOL
    failed: list[int] = []

    @callback_type
    def close_window(window: int, _parameter: int) -> bool:
        pid = ctypes.wintypes.DWORD()
        user32.GetWindowThreadProcessId(window, ctypes.byref(pid))
        if pid.value in pids and not user32.PostMessageW(window, 0x0010, 0, 0):
            failed.append(pid.value)
        return True

    if not user32.EnumWindows(close_window, 0) and not failed:
        raise DemoRunnerError("Kill-flat terminal window enumeration failed")
    if failed:
        raise DemoRunnerError("Kill-flat terminal close request failed")
    time.sleep(1.5)


def _process_ids(names: set[str]) -> list[int]:
    return _windows_process_ids(names)


def _force_stop_processes(names: set[str]) -> list[int]:
    if os.name != "nt":
        raise DemoRunnerError("Force cleanup requires Windows")
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    process_terminate = 0x0001
    kernel.OpenProcess.argtypes = (
        ctypes.wintypes.DWORD,
        ctypes.wintypes.BOOL,
        ctypes.wintypes.DWORD,
    )
    kernel.OpenProcess.restype = ctypes.wintypes.HANDLE
    kernel.TerminateProcess.argtypes = (
        ctypes.wintypes.HANDLE,
        ctypes.wintypes.UINT,
    )
    kernel.TerminateProcess.restype = ctypes.wintypes.BOOL
    kernel.CloseHandle.argtypes = (ctypes.wintypes.HANDLE,)
    stopped: list[int] = []
    for pid in _process_ids(names):
        handle = kernel.OpenProcess(process_terminate, False, pid)
        if not handle:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            if not kernel.TerminateProcess(handle, 1):
                raise ctypes.WinError(ctypes.get_last_error())
            stopped.append(pid)
        finally:
            kernel.CloseHandle(handle)
    return stopped


def _verify_kill_flat(
    sdk: Any,
    *,
    policy_path: Path,
    broker_flat_verified: bool = True,
) -> dict[str, Any]:
    if not broker_flat_verified:
        raise DemoRunnerError(
            "Broker flatness was not verified; preserve the terminal for recovery"
        )
    _graceful_close_terminal()
    deadline = time.monotonic() + 300
    while time.monotonic() < deadline and _terminal_processes() != 0:
        time.sleep(1)
    if _terminal_processes() != 0 or _metatester_processes() != 0:
        _force_stop_processes({"terminal64.exe", "metatester64.exe"})
        time.sleep(1)
    if _terminal_processes() != 0 or _metatester_processes() != 0:
        raise DemoRunnerError("Kill-flat process cleanup failed")
    return validate_kill_flat(
        halted=True,
        positions=0,
        orders=0,
        inflight=0,
        orphan_no_sl=0,
        terminal_trade_allowed=False,
        terminal_processes=0,
    )


def run_owner_executor(
    policy_path: Path = DEFAULT_POLICY_PATH,
    *,
    poll_seconds: float = 0.5,
    sdk: Any | None = None,
) -> dict[str, Any]:
    if poll_seconds <= 0 or poll_seconds > 1:
        raise DemoRunnerError("Executor poll interval must be <=1 second")
    decision = validate_arm(policy_path)
    if decision.get("decision") != "ARM_ALLOWED":
        raise DemoRunnerError("Demo contract did not return ARM_ALLOWED")
    policy = load_policy(policy_path)
    sdk = sdk or _sdk()
    deadline = datetime.fromisoformat(decision["lease_deadline_utc"]).astimezone(UTC)
    intent_path = _mt5_files_root(policy) / policy["executor"]["intent_filename"]
    cursor_path = _runtime_file(policy, _CURSOR_FILENAME, "Demo intent cursor")
    stop_path = _runtime_file(
        policy,
        _STOP_FILENAME,
        "Demo stop flag",
    )
    completed: dict[str, Any] = {
        "schema": "node2-t3-demo-run-completed-v1",
        "started_utc": decision["identity"]["captured_utc"],
        "deadline_utc": decision["lease_deadline_utc"],
        "entries_seen": 0,
        "entries_skipped": 0,
        "tca_receipts": 0,
        "order_send_count": 0,
        "holdout_rows_analysed": 0,
        "spend_vnd": 0,
    }
    producer_paths: tuple[Path, Path] | None = None
    try:
        # Archive prior CSV and cursor before generating a new producer key so old rows are never re-verified.
        _archive_existing_file(intent_path)
        _archive_existing_file(cursor_path)
        producer_paths = _initialize_producer_key(policy)
        while datetime.now(UTC) < deadline and not stop_path.exists():
            heartbeat = _prearm_with_reconnect(
                policy_path,
                sdk=sdk,
                poll_seconds=poll_seconds,
                deadline=deadline,
                completed=completed,
                stop_path=stop_path,
            )
            intents = _read_new_intents(intent_path, cursor_path, policy)
            for item, next_offset in intents:
                completed["entries_seen"] += 1
                if isinstance(item, DemoIntentSkipped):
                    if item.intent_id is not None:
                        _commit_cursor(
                            cursor_path,
                            intent_path,
                            next_offset,
                            item.intent_id,
                        )
                    _log_intent_skip(policy, item.intent_id, str(item))
                    completed["entries_skipped"] += 1
                    continue
                intent = item
                age_seconds = time.time() - intent.signal_utc_ts
                if not (
                    -_INTENT_FUTURE_TOLERANCE_SECONDS
                    <= age_seconds
                    <= _INTENT_MAX_AGE_SECONDS
                ):
                    _commit_cursor(
                        cursor_path,
                        intent_path,
                        next_offset,
                        intent.intent_id,
                    )
                    _log_intent_skip(
                        policy,
                        intent.intent_id,
                        f"Stale or future intent age {age_seconds:.1f}s",
                    )
                    completed["entries_skipped"] += 1
                    continue
                cursor_committed = [False]

                def commit_once(
                    value: int = next_offset,
                    iid: str = intent.intent_id,
                    flag: list[bool] = cursor_committed,
                ) -> None:
                    if not flag[0]:
                        _commit_cursor(cursor_path, intent_path, value, iid)
                        flag[0] = True

                try:
                    _execute_intent(
                        intent,
                        policy_path=policy_path,
                        sdk=sdk,
                        before_send=commit_once,
                    )
                except DemoIntentSkipped as exc:
                    commit_once()
                    if exc.sent:
                        completed["tca_receipts"] += 1
                        completed["order_send_count"] += 1
                    _log_intent_skip(
                        policy,
                        exc.intent_id or intent.intent_id,
                        str(exc),
                        sent=exc.sent,
                    )
                    completed["entries_skipped"] += 1
                    continue
                completed["tca_receipts"] += 1
                completed["order_send_count"] += 1
            _atomic_json(
                _runtime_file(
                    policy,
                    policy["executor"]["heartbeat_filename"],
                    "Demo heartbeat",
                ),
                {
                    **heartbeat,
                    "schema": "node2-t3-demo-run-heartbeat-v1",
                    "mode": "ARMED_PAIRED_RUN",
                    "deadline_utc": decision["lease_deadline_utc"],
                    "armed": True,
                    "order_send_count": completed["order_send_count"],
                },
            )
            time.sleep(poll_seconds)
    finally:
        cleanup_errors: list[str] = []
        flatten: dict[str, int] | None = None
        kill: dict[str, Any] | None = None
        if producer_paths is not None:
            for producer_path in producer_paths:
                try:
                    producer_path.unlink(missing_ok=True)
                except BaseException as exc:
                    cleanup_errors.append(
                        f"producer_key_cleanup:{type(exc).__name__}:{exc}"
                    )
        stop_path.write_text("FLATTEN_ALL\n", encoding="utf-8")
        broker_flat_verified = False
        try:
            flatten = _flatten_all(sdk, policy_path=policy_path)
            broker_flat_verified = True
        except BaseException as exc:
            cleanup_errors.append(f"flatten:{type(exc).__name__}:{exc}")
        try:
            kill = _verify_kill_flat(
                sdk,
                policy_path=policy_path,
                broker_flat_verified=broker_flat_verified,
            )
        except BaseException as exc:
            cleanup_errors.append(f"kill_flat:{type(exc).__name__}:{exc}")
            if broker_flat_verified:
                try:
                    _force_stop_processes({"terminal64.exe", "metatester64.exe"})
                except BaseException as force_exc:
                    cleanup_errors.append(
                        f"force_stop:{type(force_exc).__name__}:{force_exc}"
                    )
        completed.update(
            {
                "completed_utc": datetime.now(UTC).isoformat(),
                "kill_flat": kill,
                "flatten": flatten,
            }
        )
        _atomic_json(
            _runtime_file(
                policy,
                policy["executor"]["heartbeat_filename"],
                "Demo heartbeat",
            ),
            {
                "schema": "node2-t3-demo-run-completed-v1",
                "mode": (
                    "KILL_FLAT_COMPLETE"
                    if not cleanup_errors
                    else "KILL_FLAT_INCOMPLETE"
                ),
                "armed": False,
                "passed": not cleanup_errors,
                "terminal_processes": _terminal_processes(),
                "cleanup_errors": cleanup_errors,
                **completed,
            },
        )
        try:
            release_executor_lock(policy_path)
        finally:
            if cleanup_errors:
                raise DemoRunnerError(
                    "Node2 Demo cleanup failed: " + "; ".join(cleanup_errors)
                )
    return completed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Node2 T3 Demo paired runner")
    parser.add_argument(
        "--policy",
        type=Path,
        default=DEFAULT_POLICY_PATH,
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--prearm-once", action="store_true")
    mode.add_argument("--prearm-watch", action="store_true")
    mode.add_argument("--run", action="store_true")
    parser.add_argument("--interval", type=float, default=1.0)
    args = parser.parse_args(argv)
    if args.prearm_once:
        print(json.dumps(prearm_once(args.policy), sort_keys=True))
        return 0
    if args.prearm_watch:
        prearm_loop(args.policy, interval_seconds=args.interval)
        return 0
    result = run_owner_executor(args.policy)
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
