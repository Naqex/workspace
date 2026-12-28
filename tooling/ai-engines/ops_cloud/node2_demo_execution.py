"""Fail-closed contract for the single Node2 T3 Demo execution lane.

The module may collect read-only MT5 state from the already logged-in terminal.
It never logs in, imports orders, sends an order, or enables Algo Trading.
"""

from __future__ import annotations

import base64
import ctypes
import hashlib
import importlib
import json
import math
import os
import re
import stat
import struct
import subprocess
from ctypes import wintypes
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path, PureWindowsPath
from typing import Any, Mapping

from quant_core.native_paths import PathGuard, read_bounded

DEFAULT_POLICY_PATH = (
    Path(__file__).resolve().parents[1]
    / "configs"
    / "demo_execution"
    / "node2_t3_demo_10k_v1.json"
)
DEMO_TRADE_MODE = 0
_SHA256_LEN = 64
_MAX_POLICY_BYTES = 64 * 1024
_MAX_RECEIPT_BYTES = 128 * 1024
_MAX_BINARY_BYTES = 128 * 1024 * 1024
_MAX_SIGNATURE_BYTES = 32 * 1024
_MAX_KEY_BYTES = 16 * 1024
_MAX_SNAPSHOT_AGE_SECONDS = 5
_MAX_RECONNECT_GRACE_SECONDS = 300
_SERVER_TIME_FUTURE_TOLERANCE_MS = 2000
# While armed, the run halts once balance or equity loses 5% of the 10K capital.
_RUN_LOSS_FLOOR_FRACTION = 0.95
_LOCK_HANDLES: dict[str, tuple[Any, int | None, Path, int | None, Path]] = {}

T3_ENGINE_SYMBOLS = {
    "E1_USDJPY_TOKYO": "USDJPY",
    "E2_USDJPY_EXP80": "USDJPY",
    "E3_GBPUSD_VH": "GBPUSD",
    "E4_US100_SESS40": "US100.cash",
    "E5_US100_RS1130": "US100.cash",
    "E6_EURJPY_VOLCOMP": "EURJPY",
    "E7_USDJPY_NY10ET": "USDJPY",
}
T3_ENGINE_CLUSTER_CAPS = {
    "E1_USDJPY_TOKYO": 2.5,
    "E2_USDJPY_EXP80": 2.5,
    "E3_GBPUSD_VH": 2.75,
    "E4_US100_SESS40": 2.25,
    "E5_US100_RS1130": 2.25,
    "E6_EURJPY_VOLCOMP": 2.5,
    "E7_USDJPY_NY10ET": 2.5,
}
T3_ENGINE_BASE_RISK_PCT = {
    "E1_USDJPY_TOKYO": 0.16,
    "E2_USDJPY_EXP80": 0.59,
    "E3_GBPUSD_VH": 0.75,
    "E4_US100_SESS40": 0.50,
    "E5_US100_RS1130": 0.50,
    "E6_EURJPY_VOLCOMP": 0.50,
    "E7_USDJPY_NY10ET": 0.50,
}
T3_ENGINE_MIN_LOSS_VALUE_PER_PRICE_USD = {
    "E1_USDJPY_TOKYO": 100.0,
    "E2_USDJPY_EXP80": 100.0,
    "E3_GBPUSD_VH": 50_000.0,
    "E4_US100_SESS40": 0.5,
    "E5_US100_RS1130": 0.5,
    "E6_EURJPY_VOLCOMP": 100.0,
    "E7_USDJPY_NY10ET": 100.0,
}
T3_ENGINE_MIN_MARGIN_PER_LOT_USD = {
    "E1_USDJPY_TOKYO": 500.0,
    "E2_USDJPY_EXP80": 500.0,
    "E3_GBPUSD_VH": 500.0,
    "E4_US100_SESS40": 100.0,
    "E5_US100_RS1130": 100.0,
    "E6_EURJPY_VOLCOMP": 500.0,
    "E7_USDJPY_NY10ET": 500.0,
}
REPO_ROOT = Path(__file__).resolve().parents[3]


class DemoExecutionContractError(ValueError):
    """Raised whenever a Demo execution precondition is incomplete or invalid."""


class DemoAdmissionRejected(DemoExecutionContractError):
    """Only this intent is refused; no order was sent and the run may continue."""


def _server_utc_offset_hours(at_utc: datetime) -> int:
    """FTMO server time is UTC+3 during US daylight saving and UTC+2 otherwise."""
    start = datetime(at_utc.year, 3, 8, 7, tzinfo=UTC)
    start += timedelta(days=(6 - start.weekday()) % 7)
    end = datetime(at_utc.year, 11, 1, 6, tzinfo=UTC)
    end += timedelta(days=(6 - end.weekday()) % 7)
    return 3 if start <= at_utc < end else 2


class _DemoPolicyRepositoryUnavailable(RuntimeError):
    pass


def _mql_round(value: float) -> float:
    return math.floor(value + 0.5) if value >= 0.0 else math.ceil(value - 0.5)


def _volume_digits(step: float) -> int:
    digits = 0
    scaled = step
    while digits < 8 and abs(scaled - _mql_round(scaled)) > 1e-7:
        scaled *= 10.0
        digits += 1
    return digits


def round_volume_down_to_step(
    raw_lots: float,
    volume_step: float,
    volume_min: float,
    volume_max: float,
) -> float:
    if raw_lots <= 0.0 or volume_step <= 0.0 or not math.isfinite(raw_lots):
        return 0.0
    digits = _volume_digits(volume_step)
    scale = 10.0**digits
    lots = (
        _mql_round(
            math.floor((raw_lots + 1e-9) / volume_step)
            * volume_step
            * scale
        )
        / scale
    )
    if lots < volume_min:
        return 0.0
    return _mql_round(min(lots, volume_max) * scale) / scale


def directional_factor_keys(symbol: str, side: str) -> frozenset[str]:
    buy = side == "BUY"
    sell = side == "SELL"
    if not buy and not sell:
        raise DemoExecutionContractError("Factor side must be BUY or SELL")
    if symbol == "USDJPY":
        return frozenset({"USD_LONG", "JPY_SHORT"} if buy else {"USD_SHORT", "JPY_LONG"})
    if symbol in {"EURJPY", "GBPJPY", "AUDJPY", "CADJPY", "CHFJPY"}:
        return frozenset({"JPY_SHORT"} if buy else {"JPY_LONG"})
    if symbol in {"EURUSD", "GBPUSD", "AUDUSD"}:
        return frozenset({"USD_SHORT"} if buy else {"USD_LONG"})
    if symbol == "USDCAD":
        return frozenset({"USD_LONG"} if buy else {"USD_SHORT"})
    if symbol in {"US100.cash", "US500.cash"}:
        return frozenset({"INDEX_LONG"} if buy else {"INDEX_SHORT"})
    return frozenset()


def _finite(value: Any, name: str) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(float(value))
    ):
        raise DemoExecutionContractError(f"{name} must be finite numeric")
    return float(value)


def _sha256(value: Any, name: str) -> str:
    if not isinstance(value, str) or len(value) != _SHA256_LEN:
        raise DemoExecutionContractError(f"{name} must be a 64-hex SHA-256")
    try:
        bytes.fromhex(value)
    except ValueError as exc:
        raise DemoExecutionContractError(f"{name} must be a 64-hex SHA-256") from exc
    return value.lower()


def _git_oid(value: Any, name: str) -> str:
    if not isinstance(value, str) or len(value) not in (40, 64):
        raise DemoExecutionContractError(f"{name} must be a 40/64-hex Git object ID")
    try:
        bytes.fromhex(value)
    except ValueError as exc:
        raise DemoExecutionContractError(f"{name} must be a 40/64-hex Git object ID") from exc
    return value.lower()


def _utc(value: Any, name: str) -> datetime:
    if not isinstance(value, str):
        raise DemoExecutionContractError(f"{name} must be an ISO-8601 timestamp")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise DemoExecutionContractError(f"{name} must be an ISO-8601 timestamp") from exc
    if parsed.tzinfo is None:
        raise DemoExecutionContractError(f"{name} must be timezone-aware")
    return parsed.astimezone(UTC)


def _read_regular(path: Path, limit: int, *, name: str) -> bytes:
    try:
        raw = read_bounded(path, limit, guard=PathGuard())
    except (OSError, ValueError) as exc:
        raise DemoExecutionContractError(f"{name} is not a safe bounded regular file") from exc
    if not raw:
        raise DemoExecutionContractError(f"{name} must not be empty")
    return raw


def _safe_filename(value: Any, name: str) -> str:
    if (
        not isinstance(value, str)
        or not value
        or Path(value).name != value
        or "/" in value
        or "\\" in value
        or value in {".", ".."}
    ):
        raise DemoExecutionContractError(f"{name} must be a single safe filename")
    return value


def _runtime_root(policy: Mapping[str, Any]) -> Path:
    raw = policy["executor"].get("runtime_root")
    if not isinstance(raw, str) or not raw:
        raise DemoExecutionContractError("Policy executor runtime_root is required")
    windows = PureWindowsPath(raw)
    if os.name == "nt":
        root = Path(raw)
        if not root.is_absolute():
            raise DemoExecutionContractError("Node2 runtime root must be absolute")
        return root
    if windows.is_absolute():
        raise DemoExecutionContractError("Windows Node2 runtime root cannot be used on this host")
    root = Path(raw)
    if not root.is_absolute():
        raise DemoExecutionContractError("Node2 runtime root must be absolute")
    return root


def _mt5_files_root(policy: Mapping[str, Any]) -> Path:
    raw = policy["executor"].get("mt5_files_root")
    if not isinstance(raw, str):
        raise DemoExecutionContractError("Policy MT5 files root is required")
    root = Path(raw)
    if not root.is_absolute():
        raise DemoExecutionContractError("Node2 MT5 files root must be absolute")
    return root


def _runtime_file(policy: Mapping[str, Any], filename: Any, name: str) -> Path:
    return _runtime_root(policy) / _safe_filename(filename, name)


def _load_policy_bytes(path: Path) -> tuple[dict[str, Any], bytes]:
    raw = _read_regular(path, _MAX_POLICY_BYTES, name="Demo policy")
    try:
        policy = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise DemoExecutionContractError("Demo policy is not valid JSON") from exc
    if not isinstance(policy, dict):
        raise DemoExecutionContractError("Demo policy must be an object")
    required = {
        "schema",
        "contract_id",
        "account",
        "strategy",
        "executor",
        "approval",
        "kill_flat",
        "authority",
    }
    if set(policy) != required:
        raise DemoExecutionContractError("Demo policy keys drifted")
    if policy["schema"] != "naqex-node2-demo-execution-contract-v1":
        raise DemoExecutionContractError("Unknown Demo execution contract schema")
    account = policy["account"]
    if (
        account.get("trade_mode") != DEMO_TRADE_MODE
        or type(account.get("trade_mode")) is not int
        or account.get("currency") != "USD"
        or account.get("leverage") != 100
        or type(account.get("leverage")) is not int
        or account.get("capital_usd") != 10000.0
        or account.get("identity_source") != "signed_private_runtime_only"
    ):
        raise DemoExecutionContractError("Demo account contract must be USD 10K 1:100")
    arm_min_frac = account.get("arm_capital_min_fraction")
    if arm_min_frac is not None:
        if (
            isinstance(arm_min_frac, bool)
            or not isinstance(arm_min_frac, (int, float))
            or not math.isfinite(arm_min_frac)
            or not (_RUN_LOSS_FLOOR_FRACTION <= float(arm_min_frac) <= 1.0)
            or policy["authority"].get("allow_real_account") is not False
        ):
            raise DemoExecutionContractError(
                "arm_capital_min_fraction must be within [0.95, 1.0] for Demo-only policies"
            )
    account["expected_login_sha256"] = _sha256(
        account.get("expected_login_sha256"),
        "account.expected_login_sha256",
    )
    strategy = policy["strategy"]
    if (
        strategy.get("contract_sku") != "NODE2_T3_DEMO_PAIRED_10K_P1_BOUND24H"
        or strategy.get("dry_run") is not False
        or strategy.get("guard_dry_run") is not False
        or strategy.get("shadow_compare") is not False
        or strategy.get("runner_bridge") is not True
        or strategy.get("server_sl_required") is not True
    ):
        raise DemoExecutionContractError("Only pinned Node2 T3 Demo P1 bridge is permitted")
    strategy["signal_source_sha256"] = _sha256(
        strategy.get("signal_source_sha256"),
        "strategy.signal_source_sha256",
    )
    strategy["source_sha256"] = _sha256(
        strategy.get("source_sha256"), "strategy.source_sha256"
    )
    strategy["research_preset_sha256"] = _sha256(
        strategy.get("research_preset_sha256"),
        "strategy.research_preset_sha256",
    )
    strategy["research_reference_sha256"] = _sha256(
        strategy.get("research_reference_sha256"),
        "strategy.research_reference_sha256",
    )
    strategy["preset_sha256"] = _sha256(
        strategy.get("preset_sha256"), "strategy.preset_sha256"
    )
    executor = policy["executor"]
    max_run_seconds = executor.get("max_run_seconds")
    if (
        type(executor.get("count")) is not int
        or executor["count"] != 1
        or type(max_run_seconds) is not int
        or not 0 < max_run_seconds <= 604800
        or executor.get("lock_schema") != "node2-demo-executor-lock-v2"
        or not isinstance(executor.get("mutex_name"), str)
        or not executor["mutex_name"].startswith("Global\\Naqex-Node2-T3-Demo-")
        or type(executor.get("snapshot_max_age_seconds")) is not int
        or not 0 < executor["snapshot_max_age_seconds"] <= 5
        or type(executor.get("reconnect_grace_seconds")) is not int
        or not 0 < executor["reconnect_grace_seconds"] <= _MAX_RECONNECT_GRACE_SECONDS
    ):
        raise DemoExecutionContractError("Executor must be singular, process-locked, and bounded")
    for key in (
        "lock_filename",
        "authorization_filename",
        "authorization_signature_filename",
        "bridge_source_filename",
        "preset_filename",
        "policy_receipt_filename",
        "ci_receipt_filename",
        "binary_manifest_filename",
        "binary_filename",
        "intent_filename",
        "producer_key_filename",
        "heartbeat_filename",
        "tca_filename",
    ):
        _safe_filename(executor.get(key), f"executor.{key}")
    _runtime_root(policy)
    _mt5_files_root(policy)
    approval = policy["approval"]
    public_key = approval.get("public_key_openssh")
    if (
        approval.get("signature_algorithm") != "ssh-ed25519"
        or approval.get("signature_namespace") != "naqex-node2-demo-authorization-v1"
        or approval.get("signer_identity") != "naqex-node2-demo-owner"
        or type(approval.get("max_age_seconds")) is not int
        or not 0 < approval["max_age_seconds"] <= 604800
        or not isinstance(public_key, str)
        or len(public_key.encode("utf-8")) > _MAX_KEY_BYTES
    ):
        raise DemoExecutionContractError("Owner approval signing policy drifted")
    key_parts = public_key.split()
    if len(key_parts) < 2 or key_parts[0] != "ssh-ed25519":
        raise DemoExecutionContractError("Pinned owner public key is not Ed25519 OpenSSH")
    try:
        if len(base64.b64decode(key_parts[1], validate=True)) < 32:
            raise ValueError
    except ValueError as exc:
        raise DemoExecutionContractError("Pinned owner public key is malformed") from exc
    kill = policy["kill_flat"]
    if (
        kill.get("required") is not True
        or kill.get("terminal_stop_after_flat") is not True
        or type(kill.get("max_close_wait_seconds")) is not int
        or not 0 < kill["max_close_wait_seconds"] <= 300
    ):
        raise DemoExecutionContractError("Kill-flat contract drifted")
    authority = policy["authority"]
    if (
        authority.get("allow_real_account") is not False
        or authority.get("holdout_rows_allowed") != 0
        or type(authority["holdout_rows_allowed"]) is not int
        or authority.get("spend_vnd_allowed") != 0
        or type(authority["spend_vnd_allowed"]) is not int
        or authority.get("requires_merged_policy_commit") is not True
        or authority.get("requires_green_ci") is not True
        or authority.get("requires_owner_authorization") is not True
        or not authority.get("merged_base_ref")
    ):
        raise DemoExecutionContractError("Authority invariants drifted")
    return policy, raw


def load_policy(path: Path = DEFAULT_POLICY_PATH) -> dict[str, Any]:
    return _load_policy_bytes(path)[0]


def _canonical_json(value: Mapping[str, Any]) -> bytes:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("utf-8")


@dataclass(frozen=True)
class DemoAccountSnapshot:
    actual_login: int
    actual_server: str
    trade_mode: int
    currency: str
    leverage: int
    balance_usd: float
    equity_usd: float
    terminal_connected: bool
    terminal_trade_allowed: bool
    positions: int
    orders: int
    captured_utc: str
    metatester_processes: int

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "DemoAccountSnapshot":
        if set(value) != set(cls.__dataclass_fields__):
            raise DemoExecutionContractError("Demo account snapshot keys drifted")
        return cls(**dict(value))


@dataclass(frozen=True)
class CiEvidence:
    head_oid: str
    status: str
    checks: tuple[tuple[str, str], ...]
    captured_utc: str

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "CiEvidence":
        if set(value) != set(cls.__dataclass_fields__):
            raise DemoExecutionContractError("CI receipt keys drifted")
        checks = value["checks"]
        if (
            not isinstance(checks, list)
            or any(not isinstance(row, list) or len(row) != 2 for row in checks)
        ):
            raise DemoExecutionContractError("CI checks must be name/status pairs")
        return cls(
            head_oid=value["head_oid"],
            status=value["status"],
            checks=tuple((row[0], row[1]) for row in checks),
            captured_utc=value["captured_utc"],
        )


@dataclass(frozen=True)
class OwnerDemoAuthorization:
    schema: str
    contract_id: str
    expected_login: int
    expected_server: str
    policy_sha256: str
    policy_commit_sha256: str
    policy_receipt_sha256: str
    source_sha256: str
    preset_sha256: str
    binary_sha256: str
    binary_manifest_sha256: str
    ci_receipt_sha256: str
    owner_authorization_ref: str
    issued_utc: str
    expires_utc: str
    holdout_rows_analysed: int
    spend_vnd: int

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "OwnerDemoAuthorization":
        if set(value) != set(cls.__dataclass_fields__):
            raise DemoExecutionContractError("Owner authorization keys drifted")
        return cls(**dict(value))


@dataclass(frozen=True)
class BrokerAdmissionSnapshot:
    captured_utc: str
    actual_login: int
    actual_server: str
    balance_usd: float
    free_margin_usd: float
    raw_loss_per_lot_usd: float
    margin_per_lot_usd: float
    volume_min: float
    volume_step: float
    volume_max: float
    current_symbol_risk_pct: float
    total_open_risk_pct: float
    same_direction_cluster_risk_pct: float
    execution_entry_price: float


@dataclass(frozen=True)
class DemoAdmission:
    engine_id: str
    symbol: str
    side: str
    sl_price: float
    risk_mult: float
    proposed_lots: float


def _verify_authorization_signature(
    policy: Mapping[str, Any],
    authorization_raw: bytes,
    signature_raw: bytes,
) -> None:
    approval = policy["approval"]
    public_key = approval["public_key_openssh"].strip()
    if len(signature_raw) > _MAX_SIGNATURE_BYTES:
        raise DemoExecutionContractError("Owner authorization signature is too large")
    public_blob = _openssh_public_blob(public_key)
    signature_blob = _decode_ssh_signature_armor(signature_raw)
    offset = 0
    if signature_blob[offset : offset + 6] != b"SSHSIG":
        raise DemoExecutionContractError("Owner authorization signature magic is invalid")
    offset += 6
    version, offset = _ssh_uint32(signature_blob, offset)
    embedded_public, offset = _ssh_string(signature_blob, offset)
    namespace, offset = _ssh_string(signature_blob, offset)
    reserved, offset = _ssh_string(signature_blob, offset)
    hash_algorithm, offset = _ssh_string(signature_blob, offset)
    signature, offset = _ssh_string(signature_blob, offset)
    if (
        offset != len(signature_blob)
        or version != 1
        or embedded_public != public_blob
        or namespace != approval["signature_namespace"].encode("ascii")
        or reserved != b""
        or hash_algorithm != b"sha512"
    ):
        raise DemoExecutionContractError("Owner authorization SSHSIG envelope drifted")
    signature_algorithm, signature_offset = _ssh_string(signature, 0)
    signature_bytes, signature_offset = _ssh_string(signature, signature_offset)
    if (
        signature_offset != len(signature)
        or signature_algorithm != b"ssh-ed25519"
        or len(signature_bytes) != 64
    ):
        raise DemoExecutionContractError("Owner authorization is not Ed25519 SSHSIG")
    signed_hash = hashlib.sha512(authorization_raw).digest()
    signed_payload = (
        b"SSHSIG"
        + _ssh_encode(namespace)
        + _ssh_encode(reserved)
        + _ssh_encode(hash_algorithm)
        + _ssh_encode(signed_hash)
    )
    public_key_bytes = _openssh_ed25519_key(public_blob)
    if not _ed25519_verify(
        public_key_bytes,
        signature_bytes,
        signed_payload,
    ):
        raise DemoExecutionContractError("Owner authorization signature verification failed")


def _ssh_encode(value: bytes) -> bytes:
    return struct.pack(">I", len(value)) + value


def _ssh_uint32(value: bytes, offset: int) -> tuple[int, int]:
    if len(value) < offset + 4:
        raise DemoExecutionContractError("Owner authorization SSHSIG is truncated")
    return struct.unpack(">I", value[offset : offset + 4])[0], offset + 4


def _ssh_string(value: bytes, offset: int) -> tuple[bytes, int]:
    length, offset = _ssh_uint32(value, offset)
    if length > len(value) - offset:
        raise DemoExecutionContractError("Owner authorization SSHSIG is truncated")
    return value[offset : offset + length], offset + length


def _decode_ssh_signature_armor(raw: bytes) -> bytes:
    try:
        text = raw.decode("ascii")
    except UnicodeDecodeError as exc:
        raise DemoExecutionContractError("Owner authorization signature is not ASCII armor") from exc
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if (
        len(lines) < 3
        or lines[0] != "-----BEGIN SSH SIGNATURE-----"
        or lines[-1] != "-----END SSH SIGNATURE-----"
    ):
        raise DemoExecutionContractError("Owner authorization signature armor is invalid")
    try:
        return base64.b64decode("".join(lines[1:-1]), validate=True)
    except ValueError as exc:
        raise DemoExecutionContractError("Owner authorization signature base64 is invalid") from exc


def _openssh_public_blob(public_key: str) -> bytes:
    parts = public_key.split()
    if len(parts) < 2 or parts[0] != "ssh-ed25519":
        raise DemoExecutionContractError("Pinned owner public key is invalid")
    try:
        blob = base64.b64decode(parts[1], validate=True)
    except ValueError as exc:
        raise DemoExecutionContractError("Pinned owner public key is invalid") from exc
    _openssh_ed25519_key(blob)
    return blob


def _openssh_ed25519_key(blob: bytes) -> bytes:
    algorithm, offset = _ssh_string(blob, 0)
    key, offset = _ssh_string(blob, offset)
    if algorithm != b"ssh-ed25519" or len(key) != 32 or offset != len(blob):
        raise DemoExecutionContractError("Pinned owner public key is not Ed25519")
    return key


_ED25519_P = 2**255 - 19
_ED25519_D = (-121665 * pow(121666, _ED25519_P - 2, _ED25519_P)) % _ED25519_P
_ED25519_L = 2**252 + 27742317777372353535851937790883648493
_ED25519_I = pow(2, (_ED25519_P - 1) // 4, _ED25519_P)


def _ed25519_recover_x(y: int, sign: int) -> int:
    x2 = (y * y - 1) * pow(
        _ED25519_D * y * y + 1,
        _ED25519_P - 2,
        _ED25519_P,
    ) % _ED25519_P
    x = pow(x2, (_ED25519_P + 3) // 8, _ED25519_P)
    if x * x % _ED25519_P != x2:
        x = x * _ED25519_I % _ED25519_P
    if x * x % _ED25519_P != x2 or (x & 1) != sign:
        x = _ED25519_P - x
    if x * x % _ED25519_P != x2:
        raise DemoExecutionContractError("Ed25519 point is not valid")
    return x


def _ed25519_decode_point(value: bytes) -> tuple[int, int]:
    if len(value) != 32:
        raise DemoExecutionContractError("Ed25519 point is truncated")
    integer = int.from_bytes(value, "little")
    sign = integer >> 255
    y = integer & ((1 << 255) - 1)
    if y >= _ED25519_P:
        raise DemoExecutionContractError("Ed25519 point is non-canonical")
    return _ed25519_recover_x(y, sign), y


def _ed25519_add(
    first: tuple[int, int],
    second: tuple[int, int],
) -> tuple[int, int]:
    x1, y1 = first
    x2, y2 = second
    product = _ED25519_D * x1 * x2 * y1 * y2 % _ED25519_P
    x3 = (x1 * y2 + y1 * x2) * pow(1 + product, _ED25519_P - 2, _ED25519_P)
    y3 = (y1 * y2 + x1 * x2) * pow(1 - product, _ED25519_P - 2, _ED25519_P)
    return x3 % _ED25519_P, y3 % _ED25519_P


def _ed25519_scalar_mult(
    point: tuple[int, int],
    scalar: int,
) -> tuple[int, int]:
    result = (0, 1)
    addend = point
    while scalar:
        if scalar & 1:
            result = _ed25519_add(result, addend)
        addend = _ed25519_add(addend, addend)
        scalar >>= 1
    return result


def _ed25519_verify(public_key: bytes, signature: bytes, message: bytes) -> bool:
    try:
        public_point = _ed25519_decode_point(public_key)
        r_point = _ed25519_decode_point(signature[:32])
    except DemoExecutionContractError:
        return False
    scalar = int.from_bytes(signature[32:], "little")
    if scalar >= _ED25519_L:
        return False
    challenge = int.from_bytes(
        hashlib.sha512(signature[:32] + public_key + message).digest(),
        "little",
    ) % _ED25519_L
    base_y = 4 * pow(5, _ED25519_P - 2, _ED25519_P) % _ED25519_P
    base = (_ed25519_recover_x(base_y, 0), base_y)
    left = _ed25519_scalar_mult(base, scalar)
    right = _ed25519_add(
        r_point,
        _ed25519_scalar_mult(public_point, challenge),
    )
    return left == right


def _read_runtime_bytes(
    policy: Mapping[str, Any],
    filename: Any,
    *,
    limit: int,
    name: str,
) -> bytes:
    path = _runtime_file(policy, filename, name)
    return _read_regular(path, limit, name=name)


def _parse_set_file(raw: bytes) -> dict[str, str]:
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise DemoExecutionContractError("Demo preset is not UTF-8") from exc
    values: dict[str, str] = {}
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith(";"):
            continue
        if "=" not in stripped:
            raise DemoExecutionContractError("Demo preset contains a malformed line")
        key, value = stripped.split("=", 1)
        if not key or key in values:
            raise DemoExecutionContractError("Demo preset keys are invalid or duplicated")
        values[key] = value
    return values


def validate_demo_preset(
    policy: Mapping[str, Any],
    preset_raw: bytes,
) -> None:
    strategy = policy["strategy"]
    digest = hashlib.sha256(preset_raw).hexdigest()
    if digest != strategy["preset_sha256"]:
        raise DemoExecutionContractError("Demo execution preset hash mismatch")
    if digest == strategy["research_preset_sha256"]:
        raise DemoExecutionContractError("RESEARCH_ONLY preset cannot arm Demo execution")
    values = _parse_set_file(preset_raw)
    required = {
        "InpGuardDryRunLogOnly": "false",
        "InpDryRunLogOnly": "false",
        "InpShadowCompareMode": "false",
        "InpNode2DemoRunnerBridge": "true",
        "InpContractSku": strategy["contract_sku"],
        "InpInitialBalanceUSD": "10000",
        "InpBasePhaseMult": "4.5",
        "InpMaxTotalOpenRiskPct": "3.0",
        "InpHardTotalOpenCeilingPct": "3.0",
        "InpMaxSymbolRiskPct": "2.25",
        "InpMaxUsdClusterPct": "2.75",
        "InpMaxJpyClusterPct": "2.5",
        "InpMaxIdxClusterPct": "2.25",
        "InpAllowManualHaltFile": "true",
        "InpManualHaltFile": "NODE2_T3_DEMO_STOP.flag",
    }
    if any(values.get(key) != expected for key, expected in required.items()):
        raise DemoExecutionContractError("Demo execution preset flags or risk pins drifted")
    if "RESEARCH_ONLY" in preset_raw.decode("utf-8", errors="ignore"):
        raise DemoExecutionContractError("Demo execution preset still carries RESEARCH_ONLY marker")


def _verify_policy_commit(
    policy_path: Path,
    commit_oid: str,
    *,
    base_ref: str,
    expected_policy_bytes: bytes,
) -> str:
    commit_oid = _git_oid(commit_oid, "policy_commit_sha256")
    try:
        relative = policy_path.resolve().relative_to(REPO_ROOT).as_posix()
    except ValueError as exc:
        raise _DemoPolicyRepositoryUnavailable from exc
    if not (REPO_ROOT / ".git").exists():
        raise _DemoPolicyRepositoryUnavailable
    try:
        subprocess.run(
            ["git", "merge-base", "--is-ancestor", commit_oid, base_ref],
            cwd=REPO_ROOT,
            check=True,
            capture_output=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        committed = subprocess.run(
            ["git", "show", f"{commit_oid}:{relative}"],
            cwd=REPO_ROOT,
            check=True,
            capture_output=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).stdout
    except FileNotFoundError as exc:
        raise _DemoPolicyRepositoryUnavailable from exc
    if committed != expected_policy_bytes:
        raise DemoExecutionContractError("Merged policy bytes differ from the arm request")
    return commit_oid


def validate_ci_evidence(
    ci: CiEvidence,
    *,
    expected_head_oid: str,
    max_age_seconds: int,
) -> None:
    if _git_oid(ci.head_oid, "ci.head_oid") != _git_oid(
        expected_head_oid, "expected_head_oid"
    ):
        raise DemoExecutionContractError("CI evidence is not for the policy commit")
    if ci.status != "PASS":
        raise DemoExecutionContractError("CI receipt is not PASS")
    required = {"Workspace contracts", "Workspace secret scan", "Trader UI registry"}
    checks = dict(ci.checks)
    if (
        len(ci.checks) != len(required)
        or set(checks) != required
        or any(checks[name] != "PASS" for name in required)
    ):
        raise DemoExecutionContractError("Required CI checks are not all PASS")
    captured = _utc(ci.captured_utc, "CI receipt timestamp")
    age = datetime.now(UTC) - captured
    if age < timedelta(0) or age > timedelta(seconds=max_age_seconds):
        raise DemoExecutionContractError("CI receipt is stale or future-dated")


def _validate_owner_authorization(
    authorization: OwnerDemoAuthorization,
    *,
    policy: Mapping[str, Any],
    policy_sha256: str,
    ci_sha256: str,
    source_sha256: str,
    preset_sha256: str,
) -> str:
    if authorization.schema != "node2-t3-demo-owner-authorization-v1":
        raise DemoExecutionContractError("Unknown owner authorization schema")
    if authorization.contract_id != policy["contract_id"]:
        raise DemoExecutionContractError("Owner authorization is for another contract")
    if type(authorization.expected_login) is not int or authorization.expected_login <= 0:
        raise DemoExecutionContractError("Owner authorization login is invalid")
    login_hash = hashlib.sha256(
        str(authorization.expected_login).encode("ascii")
    ).hexdigest()
    if login_hash != policy["account"]["expected_login_sha256"]:
        raise DemoExecutionContractError("Owner authorization login is outside the exact Demo binding")
    if (
        not isinstance(authorization.expected_server, str)
        or authorization.expected_server != "FTMO-Demo"
    ):
        raise DemoExecutionContractError("Owner authorization must bind FTMO-Demo")
    if _sha256(authorization.policy_sha256, "authorization.policy_sha256") != policy_sha256:
        raise DemoExecutionContractError("Owner authorization policy hash mismatch")
    commit_oid = _git_oid(
        authorization.policy_commit_sha256,
        "authorization.policy_commit_sha256",
    )
    if _sha256(
        authorization.policy_receipt_sha256,
        "authorization.policy_receipt_sha256",
    ) != authorization.policy_receipt_sha256:
        raise DemoExecutionContractError("Owner authorization policy receipt hash is malformed")
    if _sha256(authorization.source_sha256, "authorization.source_sha256") != source_sha256:
        raise DemoExecutionContractError("Owner authorization T3 source mismatch")
    if _sha256(authorization.preset_sha256, "authorization.preset_sha256") != preset_sha256:
        raise DemoExecutionContractError("Owner authorization T3 preset mismatch")
    if authorization.binary_sha256 != _sha256(
        authorization.binary_sha256, "authorization.binary_sha256"
    ):
        raise DemoExecutionContractError("Owner authorization binary hash is malformed")
    _sha256(
        authorization.binary_manifest_sha256,
        "authorization.binary_manifest_sha256",
    )
    if (
        _sha256(authorization.ci_receipt_sha256, "authorization.ci_receipt_sha256")
        != ci_sha256
    ):
        raise DemoExecutionContractError("Owner authorization CI receipt hash mismatch")
    if not isinstance(authorization.owner_authorization_ref, str) or not authorization.owner_authorization_ref.strip():
        raise DemoExecutionContractError("Owner authorization reference is required")
    if (
        type(authorization.holdout_rows_analysed) is not int
        or authorization.holdout_rows_analysed != 0
        or type(authorization.spend_vnd) is not int
        or authorization.spend_vnd != 0
    ):
        raise DemoExecutionContractError("Owner authorization violates Holdout/spend bounds")
    issued = _utc(authorization.issued_utc, "authorization.issued_utc")
    expires = _utc(authorization.expires_utc, "authorization.expires_utc")
    now = datetime.now(UTC)
    duration = expires - issued
    if (
        issued > now
        or expires <= now
        or duration <= timedelta(0)
        or duration > timedelta(seconds=policy["approval"]["max_age_seconds"])
    ):
        raise DemoExecutionContractError("Owner authorization is expired, future-dated, or over 24h")
    return commit_oid


def _validate_policy_merge_receipt(
    raw: bytes,
    *,
    policy: Mapping[str, Any],
    authorization: OwnerDemoAuthorization,
    policy_sha256: str,
) -> None:
    if hashlib.sha256(raw).hexdigest() != authorization.policy_receipt_sha256:
        raise DemoExecutionContractError("Merged policy receipt hash mismatch")
    try:
        receipt = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise DemoExecutionContractError("Merged policy receipt is invalid JSON") from exc
    required = {
        "schema",
        "policy_commit_sha256",
        "base_ref",
        "merged_into_base",
        "policy_sha256",
        "policy_path",
        "verified_utc",
    }
    if (
        not isinstance(receipt, dict)
        or set(receipt) != required
        or receipt.get("schema") != "node2-t3-demo-policy-merge-receipt-v1"
        or receipt.get("policy_commit_sha256") != authorization.policy_commit_sha256
        or receipt.get("base_ref") != policy["authority"]["merged_base_ref"]
        or receipt.get("merged_into_base") is not True
        or receipt.get("policy_sha256") != policy_sha256
        or receipt.get("policy_path")
        != "tooling/ai-engines/configs/demo_execution/node2_t3_demo_10k_v1.json"
    ):
        raise DemoExecutionContractError("Merged policy receipt does not bind the arm")
    verified = _utc(receipt.get("verified_utc"), "policy_receipt.verified_utc")
    age = datetime.now(UTC) - verified
    if age < timedelta(0) or age > timedelta(
        seconds=policy["approval"]["max_age_seconds"]
    ):
        raise DemoExecutionContractError("Merged policy receipt is stale or future-dated")


def _validate_binary_approval(
    policy: Mapping[str, Any],
    authorization: OwnerDemoAuthorization,
    *,
    manifest_raw: bytes,
    binary_raw: bytes,
) -> None:
    manifest_sha = hashlib.sha256(manifest_raw).hexdigest()
    if manifest_sha != authorization.binary_manifest_sha256:
        raise DemoExecutionContractError("Binary approval manifest hash mismatch")
    try:
        manifest = json.loads(manifest_raw)
    except json.JSONDecodeError as exc:
        raise DemoExecutionContractError("Binary approval manifest is invalid JSON") from exc
    required = {
        "schema",
        "approved",
        "source_sha256",
        "preset_sha256",
        "binary_sha256",
        "holdout_rows_analysed",
        "spend_vnd",
    }
    if (
        not isinstance(manifest, dict)
        or set(manifest) != required
        or manifest.get("schema") != "node2-t3-demo-binary-approval-v1"
        or manifest.get("approved") is not True
        or manifest.get("source_sha256") != policy["strategy"]["source_sha256"]
        or manifest.get("preset_sha256") != policy["strategy"]["preset_sha256"]
        or manifest.get("binary_sha256") != authorization.binary_sha256
        or manifest.get("holdout_rows_analysed") != 0
        or type(manifest.get("holdout_rows_analysed")) is not int
        or manifest.get("spend_vnd") != 0
        or type(manifest.get("spend_vnd")) is not int
    ):
        raise DemoExecutionContractError("Binary approval manifest does not bind the arm")
    if hashlib.sha256(binary_raw).hexdigest() != authorization.binary_sha256:
        raise DemoExecutionContractError("Approved binary bytes do not match")


def _process_start_filetime(pid: int) -> int:
    if os.name != "nt":
        raise DemoExecutionContractError("Node2 execution requires Windows")
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    open_process = kernel.OpenProcess
    open_process.argtypes = (
        ctypes.wintypes.DWORD,
        ctypes.wintypes.BOOL,
        ctypes.wintypes.DWORD,
    )
    open_process.restype = ctypes.wintypes.HANDLE
    handle = open_process(0x1000, False, pid)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    creation = ctypes.wintypes.FILETIME()
    exit_time = ctypes.wintypes.FILETIME()
    kernel_time = ctypes.wintypes.FILETIME()
    user_time = ctypes.wintypes.FILETIME()
    try:
        get_times = kernel.GetProcessTimes
        get_times.argtypes = (
            ctypes.wintypes.HANDLE,
            ctypes.POINTER(ctypes.wintypes.FILETIME),
            ctypes.POINTER(ctypes.wintypes.FILETIME),
            ctypes.POINTER(ctypes.wintypes.FILETIME),
            ctypes.POINTER(ctypes.wintypes.FILETIME),
        )
        get_times.restype = ctypes.wintypes.BOOL
        if not get_times(
            handle,
            ctypes.byref(creation),
            ctypes.byref(exit_time),
            ctypes.byref(kernel_time),
            ctypes.byref(user_time),
        ):
            raise ctypes.WinError(ctypes.get_last_error())
        return (creation.dwHighDateTime << 32) | creation.dwLowDateTime
    finally:
        kernel.CloseHandle(handle)


def _acquire_os_mutex(name: str) -> Any:
    if os.name != "nt":
        raise DemoExecutionContractError("Node2 named mutex is only supported on Windows")
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create_mutex = kernel.CreateMutexW
    create_mutex.argtypes = (
        ctypes.c_void_p,
        ctypes.wintypes.BOOL,
        ctypes.wintypes.LPCWSTR,
    )
    create_mutex.restype = ctypes.wintypes.HANDLE
    handle = create_mutex(None, True, name)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    error = ctypes.get_last_error()
    if error == 183:
        kernel.CloseHandle(handle)
        raise DemoExecutionContractError("A Node2 Demo executor mutex already exists")
    return handle


def _release_os_mutex(handle: Any) -> None:
    if os.name != "nt":
        return
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.ReleaseMutex(handle)
    kernel.CloseHandle(handle)


def _lock_path(policy: Mapping[str, Any]) -> Path:
    return _runtime_file(policy, policy["executor"]["lock_filename"], "executor lock")


def _acquire_executor_lock(
    policy: Mapping[str, Any],
    authorization: OwnerDemoAuthorization,
    *,
    authorization_sha256: str,
    approved_binary_descriptor: int,
    approved_binary_path: Path,
) -> Path:
    mutex_name = policy["executor"]["mutex_name"]
    if mutex_name in _LOCK_HANDLES:
        raise DemoExecutionContractError("A Node2 Demo executor mutex is already held")
    handle = _acquire_os_mutex(mutex_name)
    lock_path = _lock_path(policy)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        PathGuard().admit(lock_path.parent)
    except (OSError, ValueError) as exc:
        _release_os_mutex(handle)
        raise DemoExecutionContractError("Executor runtime root is unsafe") from exc
    payload = _canonical_json(
        {
            "executor_id": f"node2-t3-{authorization.expected_login}",
            "expected_login": authorization.expected_login,
            "mutex_name": mutex_name,
            "pid": os.getpid(),
            "policy_commit_sha256": authorization.policy_commit_sha256,
            "policy_sha256": authorization.policy_sha256,
            "process_start_filetime": _process_start_filetime(os.getpid()),
            "schema": "node2-demo-executor-lock-v2",
            "binary_sha256": authorization.binary_sha256,
            "authorization_sha256": authorization_sha256,
            "lease_started_utc": datetime.now(UTC).isoformat(),
            "lease_deadline_utc": authorization.expires_utc,
        }
    )
    descriptor: int | None = None
    try:
        descriptor = _create_exclusive_lock_handle(lock_path)
        os.write(descriptor, payload)
        os.fsync(descriptor)
    except FileExistsError as exc:
        _release_os_mutex(handle)
        raise DemoExecutionContractError("A Node2 Demo executor lock already exists") from exc
    except BaseException:
        if descriptor is not None:
            os.close(descriptor)
        lock_path.unlink(missing_ok=True)
        _release_os_mutex(handle)
        raise
    _LOCK_HANDLES[mutex_name] = (
        handle,
        descriptor,
        lock_path,
        approved_binary_descriptor,
        approved_binary_path,
    )
    return lock_path


def release_executor_lock(policy_path: Path = DEFAULT_POLICY_PATH) -> None:
    policy, _ = _load_policy_bytes(policy_path)
    mutex_name = policy["executor"]["mutex_name"]
    held = _LOCK_HANDLES.get(mutex_name)
    lock_path = _lock_path(policy)
    if held is None or held[2] != lock_path:
        raise DemoExecutionContractError("Executor lock ownership is not held by this process")
    payload_raw = _read_held_lock(held, lock_path)
    try:
        payload = json.loads(payload_raw)
    except json.JSONDecodeError as exc:
        raise DemoExecutionContractError("Executor lease is malformed") from exc
    if (
        payload.get("pid") != os.getpid()
        or payload.get("process_start_filetime") != _process_start_filetime(os.getpid())
    ):
        raise DemoExecutionContractError("Executor lock ownership mismatch")
    handle, descriptor, _, binary_descriptor, _ = _LOCK_HANDLES.pop(mutex_name)
    if descriptor is not None:
        os.close(descriptor)
    lock_path.unlink()
    if binary_descriptor is not None:
        os.close(binary_descriptor)
    _release_os_mutex(handle)


def _create_exclusive_lock_handle(path: Path) -> int:
    if os.name != "nt":
        return os.open(path, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)
    import msvcrt
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = (
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    )
    create.restype = wintypes.HANDLE
    generic_read = 0x80000000
    generic_write = 0x40000000
    handle = create(
        str(path),
        generic_read | generic_write,
        0,
        None,
        1,
        0x00000080,
        None,
    )
    if handle == ctypes.c_void_p(-1).value:
        error = ctypes.get_last_error()
        if error in {80, 183}:
            raise FileExistsError(path)
        raise ctypes.WinError(error)
    try:
        return msvcrt.open_osfhandle(
            handle,
            os.O_RDWR | getattr(os, "O_BINARY", 0),
        )
    except BaseException:
        kernel.CloseHandle(handle)
        raise


def _read_held_lock(
    held: tuple[Any, int | None, Path, int | None, Path],
    lock_path: Path,
) -> bytes:
    descriptor = held[1]
    if descriptor is None:
        raise DemoExecutionContractError("Executor lease descriptor is not held")
    os.lseek(descriptor, 0, os.SEEK_SET)
    raw = os.read(descriptor, _MAX_RECEIPT_BYTES + 1)
    descriptor_stat = os.fstat(descriptor)
    try:
        path_stat = lock_path.stat(follow_symlinks=False)
    except OSError as exc:
        raise DemoExecutionContractError("Executor lease path was replaced or removed") from exc
    if (
        len(raw) > _MAX_RECEIPT_BYTES
        or descriptor_stat.st_size != len(raw)
        or descriptor_stat.st_ino != path_stat.st_ino
        or descriptor_stat.st_size != path_stat.st_size
    ):
        raise DemoExecutionContractError("Executor lease handle/path binding drifted")
    return raw


def _validate_executor_lease(
    policy: Mapping[str, Any],
    authorization: OwnerDemoAuthorization,
    *,
    authorization_sha256: str,
) -> None:
    mutex_name = policy["executor"]["mutex_name"]
    held = _LOCK_HANDLES.get(mutex_name)
    lock_path = _lock_path(policy)
    if held is None or held[2] != lock_path:
        raise DemoExecutionContractError("Admission requires the process-owned executor lease")
    try:
        lease = json.loads(_read_held_lock(held, lock_path))
    except json.JSONDecodeError as exc:
        raise DemoExecutionContractError("Executor lease is malformed") from exc
    required = {
        "authorization_sha256",
        "binary_sha256",
        "executor_id",
        "expected_login",
        "lease_deadline_utc",
        "lease_started_utc",
        "mutex_name",
        "pid",
        "policy_commit_sha256",
        "policy_sha256",
        "process_start_filetime",
        "schema",
    }
    now = datetime.now(UTC)
    started = _utc(lease.get("lease_started_utc"), "lease_started_utc")
    deadline = _utc(lease.get("lease_deadline_utc"), "lease_deadline_utc")
    if (
        set(lease) != required
        or lease.get("schema") != "node2-demo-executor-lock-v2"
        or lease.get("mutex_name") != mutex_name
        or lease.get("pid") != os.getpid()
        or type(lease.get("process_start_filetime")) is not int
        or lease["process_start_filetime"] != _process_start_filetime(os.getpid())
        or lease.get("expected_login") != authorization.expected_login
        or lease.get("executor_id") != f"node2-t3-{authorization.expected_login}"
        or lease.get("policy_sha256") != authorization.policy_sha256
        or lease.get("policy_commit_sha256") != authorization.policy_commit_sha256
        or lease.get("binary_sha256") != authorization.binary_sha256
        or lease.get("authorization_sha256") != authorization_sha256
        or started > now
        or deadline <= now
        or deadline - started > timedelta(seconds=policy["executor"]["max_run_seconds"])
    ):
        raise DemoExecutionContractError("Executor lease is expired or not bound to this arm")


def _validate_staged_binary(
    policy: Mapping[str, Any],
    authorization: OwnerDemoAuthorization,
) -> None:
    mutex_name = policy["executor"]["mutex_name"]
    held = _LOCK_HANDLES.get(mutex_name)
    approved = _runtime_root(policy) / "approved" / f"{authorization.binary_sha256}.ex5"
    if held is None or held[4] != approved or held[3] is None:
        raise DemoExecutionContractError("Approved binary handle is not held by executor")
    descriptor = held[3]
    os.lseek(descriptor, 0, os.SEEK_SET)
    raw = os.read(descriptor, _MAX_BINARY_BYTES + 1)
    descriptor_stat = os.fstat(descriptor)
    try:
        path_stat = approved.stat(follow_symlinks=False)
    except OSError as exc:
        raise DemoExecutionContractError("Approved binary path was replaced") from exc
    if (
        len(raw) > _MAX_BINARY_BYTES
        or descriptor_stat.st_size != len(raw)
        or descriptor_stat.st_ino != path_stat.st_ino
        or descriptor_stat.st_size != path_stat.st_size
        or hashlib.sha256(raw).hexdigest() != authorization.binary_sha256
    ):
        raise DemoExecutionContractError("Staged approved binary changed after arm")


class _PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", wintypes.LONG),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


def _windows_process_rows() -> tuple[tuple[int, str], ...]:
    if os.name != "nt":
        raise DemoExecutionContractError("Node2 process inventory requires Windows")
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    snapshot = kernel.CreateToolhelp32Snapshot
    snapshot.argtypes = (
        wintypes.DWORD,
        wintypes.DWORD,
    )
    snapshot.restype = wintypes.HANDLE
    first = kernel.Process32FirstW
    first.argtypes = (
        wintypes.HANDLE,
        ctypes.POINTER(_PROCESSENTRY32W),
    )
    first.restype = wintypes.BOOL
    next_process = kernel.Process32NextW
    next_process.argtypes = (
        wintypes.HANDLE,
        ctypes.POINTER(_PROCESSENTRY32W),
    )
    next_process.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel.CloseHandle.restype = wintypes.BOOL
    handle = snapshot(0x00000002, 0)
    if handle == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    rows: list[tuple[int, str]] = []
    entry = _PROCESSENTRY32W()
    entry.dwSize = ctypes.sizeof(entry)
    try:
        if not first(handle, ctypes.byref(entry)):
            raise ctypes.WinError(ctypes.get_last_error())
        while True:
            rows.append((int(entry.th32ProcessID), str(entry.szExeFile)))
            if next_process(handle, ctypes.byref(entry)):
                continue
            error = ctypes.get_last_error()
            if error != 18:
                raise ctypes.WinError(error)
            break
    finally:
        kernel.CloseHandle(handle)
    return tuple(rows)


def _windows_process_ids(names: set[str]) -> list[int]:
    if (
        not names
        or any(
            not isinstance(name, str)
            or not name
            or "\\" in name
            or "/" in name
            or Path(name).name != name
            for name in names
        )
    ):
        raise DemoExecutionContractError("Windows process names are invalid")
    expected = {name.casefold() for name in names}
    result: list[int] = []
    rows = _windows_process_rows()
    if not isinstance(rows, tuple):
        raise DemoExecutionContractError("Windows process inventory was invalid")
    for row in rows:
        if (
            not isinstance(row, tuple)
            or len(row) != 2
            or type(row[0]) is not int
            or row[0] < 0
            or not isinstance(row[1], str)
        ):
            raise DemoExecutionContractError("Windows process inventory row was invalid")
        if row[0] > 0 and row[1].casefold() in expected:
            result.append(row[0])
    if len(result) != len(set(result)):
        raise DemoExecutionContractError("Windows process inventory contained duplicate PIDs")
    return sorted(result)


def _metatester_processes() -> int:
    return len(_windows_process_ids({"metatester64.exe"}))


def _collect_mt5_arm_snapshot(
    *,
    expected_login: int,
    expected_server: str,
) -> DemoAccountSnapshot:
    sdk = importlib.import_module("MetaTrader5")
    if sdk.initialize() is not True:
        raise DemoExecutionContractError("MT5 read-only attach failed")
    try:
        account = sdk.account_info()
        terminal = sdk.terminal_info()
        positions = sdk.positions_get()
        orders = sdk.orders_get()
        if account is None or terminal is None or positions is None or orders is None:
            raise DemoExecutionContractError("MT5 account/flat state read failed")
        values = account._asdict()
        terminal_values = terminal._asdict()
        connected = terminal_values.get("connected")
        trade_allowed = terminal_values.get("trade_allowed")
        if type(connected) is not bool or type(trade_allowed) is not bool:
            raise DemoExecutionContractError("MT5 terminal boolean state was invalid")
        return DemoAccountSnapshot(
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
    finally:
        if sdk.shutdown() is not True:
            raise DemoExecutionContractError("MT5 read-only detach failed")


def validate_identity(
    identity: DemoAccountSnapshot,
    *,
    expected_login: int,
    expected_server: str,
    policy: Mapping[str, Any],
    arm: bool = True,
    require_exact_capital: bool = True,
) -> None:
    account = policy["account"]
    if (
        type(identity.actual_login) is not int
        or identity.actual_login != expected_login
        or identity.actual_server != expected_server
        or type(identity.trade_mode) is not int
        or identity.trade_mode != DEMO_TRADE_MODE
        or identity.currency != account["currency"]
        or type(identity.leverage) is not int
        or identity.leverage != account["leverage"]
    ):
        raise DemoExecutionContractError("Demo account identity binding failed")
    if type(identity.terminal_connected) is not bool or not identity.terminal_connected:
        raise DemoExecutionContractError("Terminal connectivity is not verified true")
    if type(identity.terminal_trade_allowed) is not bool:
        raise DemoExecutionContractError("terminal_trade_allowed must be boolean")
    if arm and not identity.terminal_trade_allowed:
        raise DemoExecutionContractError("Algo/terminal trade permission is not enabled")
    if not arm and identity.terminal_trade_allowed:
        raise DemoExecutionContractError("Prearm health must keep Algo disabled")
    counts = (
        identity.positions,
        identity.orders,
        identity.metatester_processes,
    )
    if any(type(value) is not int or value != 0 for value in counts):
        raise DemoExecutionContractError("MT5 pre-arm state is not flat and MetaTester-free")
    balance = _finite(identity.balance_usd, "balance_usd")
    equity = _finite(identity.equity_usd, "equity_usd")
    capital = float(account["capital_usd"])
    if require_exact_capital:
        min_frac = float(account.get("arm_capital_min_fraction", 1.0))
        if min_frac >= 1.0:
            if abs(balance - capital) > 0.01 or abs(equity - capital) > 0.01:
                raise DemoExecutionContractError("Demo 10K capital identity failed")
        else:
            if (
                policy["authority"].get("allow_real_account") is not False
                or identity.trade_mode != DEMO_TRADE_MODE
            ):
                raise DemoExecutionContractError("Relaxed arm capital is Demo-only")
            if (
                min(balance, equity) < capital * min_frac
                or max(balance, equity) > capital * (2.0 - min_frac)
                or abs(balance - equity) > 0.01
            ):
                raise DemoExecutionContractError(
                    "Demo 10K capital identity outside allowed arm band"
                )
    elif min(balance, equity) < capital * _RUN_LOSS_FLOOR_FRACTION:
        raise DemoExecutionContractError("Demo run loss floor breached")
    captured = _utc(identity.captured_utc, "captured_utc")
    age = datetime.now(UTC) - captured
    if age < timedelta(0) or age > timedelta(
        seconds=policy["executor"]["snapshot_max_age_seconds"]
    ):
        raise DemoExecutionContractError("Account snapshot is stale or future-dated")


def _stage_binary(
    policy: Mapping[str, Any],
    binary_sha256: str,
    binary_raw: bytes,
) -> tuple[Path, int]:
    root = _runtime_root(policy)
    approved = root / "approved"
    approved.mkdir(parents=True, exist_ok=True)
    try:
        PathGuard().admit(approved)
    except (OSError, ValueError) as exc:
        raise DemoExecutionContractError("Approved binary staging root is unsafe") from exc
    destination = approved / f"{binary_sha256}.ex5"
    descriptor = _open_approved_binary_handle(destination, create=not destination.exists())
    try:
        os.lseek(descriptor, 0, os.SEEK_SET)
        if destination.exists() and destination.stat().st_size:
            existing = os.read(descriptor, _MAX_BINARY_BYTES + 1)
            if hashlib.sha256(existing).hexdigest() != binary_sha256:
                raise DemoExecutionContractError("Existing approved binary bytes differ")
        else:
            offset = 0
            while offset < len(binary_raw):
                offset += os.write(descriptor, binary_raw[offset:])
            os.fsync(descriptor)
            os.chmod(destination, stat.S_IREAD)
    except BaseException:
        os.close(descriptor)
        raise
    return destination, descriptor


def _open_approved_binary_handle(path: Path, *, create: bool) -> int:
    if os.name != "nt":
        flags = os.O_RDWR if create else os.O_RDONLY
        flags |= os.O_CREAT | os.O_EXCL if create else 0
        return os.open(path, flags, 0o400)
    import msvcrt
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create_file = kernel.CreateFileW
    create_file.argtypes = (
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    )
    create_file.restype = wintypes.HANDLE
    generic_read = 0x80000000
    generic_write = 0x40000000
    share_read = 0x00000001
    handle = create_file(
        str(path),
        generic_read | generic_write if create else generic_read,
        share_read,
        None,
        1 if create else 3,
        0x00000080,
        None,
    )
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return msvcrt.open_osfhandle(
            handle,
            os.O_RDWR | getattr(os, "O_BINARY", 0)
            if create
            else os.O_RDONLY | getattr(os, "O_BINARY", 0),
        )
    except BaseException:
        kernel.CloseHandle(handle)
        raise


def validate_arm(policy_path: Path = DEFAULT_POLICY_PATH) -> dict[str, Any]:
    policy, policy_raw = _load_policy_bytes(policy_path)
    executor = policy["executor"]
    if executor["mutex_name"] in _LOCK_HANDLES:
        raise DemoExecutionContractError("A Node2 Demo executor mutex is already held")
    runtime = _runtime_root(policy)
    runtime.mkdir(parents=True, exist_ok=True)
    try:
        PathGuard().admit(runtime)
    except (OSError, ValueError) as exc:
        raise DemoExecutionContractError("Node2 runtime root is unsafe") from exc
    authorization_raw = _read_runtime_bytes(
        policy,
        executor["authorization_filename"],
        limit=_MAX_RECEIPT_BYTES,
        name="Owner authorization",
    )
    signature_raw = _read_runtime_bytes(
        policy,
        executor["authorization_signature_filename"],
        limit=_MAX_SIGNATURE_BYTES,
        name="Owner authorization signature",
    )
    _verify_authorization_signature(policy, authorization_raw, signature_raw)
    try:
        authorization = OwnerDemoAuthorization.from_mapping(
            json.loads(authorization_raw)
        )
    except json.JSONDecodeError as exc:
        raise DemoExecutionContractError("Owner authorization is invalid JSON") from exc
    ci_raw = _read_runtime_bytes(
        policy,
        executor["ci_receipt_filename"],
        limit=_MAX_RECEIPT_BYTES,
        name="CI receipt",
    )
    ci_sha256 = hashlib.sha256(ci_raw).hexdigest()
    policy_receipt_raw = _read_runtime_bytes(
        policy,
        executor["policy_receipt_filename"],
        limit=_MAX_RECEIPT_BYTES,
        name="Merged policy receipt",
    )
    try:
        ci = CiEvidence.from_mapping(json.loads(ci_raw))
    except json.JSONDecodeError as exc:
        raise DemoExecutionContractError("CI receipt is invalid JSON") from exc
    policy_sha256 = hashlib.sha256(policy_raw).hexdigest()
    commit_oid = _validate_owner_authorization(
        authorization,
        policy=policy,
        policy_sha256=policy_sha256,
        ci_sha256=ci_sha256,
        source_sha256=policy["strategy"]["source_sha256"],
        preset_sha256=policy["strategy"]["preset_sha256"],
    )
    _validate_policy_merge_receipt(
        policy_receipt_raw,
        policy=policy,
        authorization=authorization,
        policy_sha256=policy_sha256,
    )
    try:
        _verify_policy_commit(
            policy_path,
            commit_oid,
            base_ref=policy["authority"]["merged_base_ref"],
            expected_policy_bytes=policy_raw,
        )
    except _DemoPolicyRepositoryUnavailable:
        pass
    validate_ci_evidence(
        ci,
        expected_head_oid=commit_oid,
        max_age_seconds=policy["approval"]["max_age_seconds"],
    )
    manifest_raw = _read_runtime_bytes(
        policy,
        executor["binary_manifest_filename"],
        limit=_MAX_RECEIPT_BYTES,
        name="Binary approval manifest",
    )
    binary_raw = _read_runtime_bytes(
        policy,
        executor["binary_filename"],
        limit=_MAX_BINARY_BYTES,
        name="Approved T3 binary",
    )
    _validate_binary_approval(
        policy,
        authorization,
        manifest_raw=manifest_raw,
        binary_raw=binary_raw,
    )
    preset_raw = _read_runtime_bytes(
        policy,
        executor["preset_filename"],
        limit=_MAX_RECEIPT_BYTES,
        name="Demo execution preset",
    )
    validate_demo_preset(policy, preset_raw)
    approved_binary, approved_binary_descriptor = _stage_binary(
        policy,
        authorization.binary_sha256,
        binary_raw,
    )
    try:
        lock_path = _acquire_executor_lock(
            policy,
            authorization,
            authorization_sha256=hashlib.sha256(authorization_raw).hexdigest(),
            approved_binary_descriptor=approved_binary_descriptor,
            approved_binary_path=approved_binary,
        )
    except BaseException:
        os.close(approved_binary_descriptor)
        raise
    try:
        _validate_executor_lease(
            policy,
            authorization,
            authorization_sha256=hashlib.sha256(authorization_raw).hexdigest(),
        )
        _validate_staged_binary(policy, authorization)
        identity = _collect_mt5_arm_snapshot(
            expected_login=authorization.expected_login,
            expected_server=authorization.expected_server,
        )
        validate_identity(
            identity,
            expected_login=authorization.expected_login,
            expected_server=authorization.expected_server,
            policy=policy,
        )
    except BaseException:
        release_executor_lock(policy_path)
        raise
    return {
        "schema": "node2-t3-demo-arm-decision-v1",
        "decision": "ARM_ALLOWED",
        "policy_sha256": policy_sha256,
        "policy_commit_sha256": commit_oid,
        "owner_authorization_ref": authorization.owner_authorization_ref,
        "binary_sha256": authorization.binary_sha256,
        "approved_binary_path": str(approved_binary),
        "max_run_seconds": policy["executor"]["max_run_seconds"],
        "max_close_wait_seconds": policy["kill_flat"]["max_close_wait_seconds"],
        "executor_lock": str(lock_path),
        "identity": asdict(identity),
        "lease_deadline_utc": authorization.expires_utc,
        "order_send_count": 0,
        "holdout_rows_analysed": 0,
        "spend_vnd": 0,
    }


def _collect_mt5_admission_snapshot(
    admission: DemoAdmission,
    *,
    expected_login: int,
    expected_server: str,
) -> BrokerAdmissionSnapshot:
    sdk = importlib.import_module("MetaTrader5")
    if sdk.initialize() is not True:
        raise DemoAdmissionRejected("MT5 admission attach failed")
    try:
        account = sdk.account_info()
        terminal = sdk.terminal_info()
        positions = sdk.positions_get()
        if account is None or terminal is None or positions is None:
            raise DemoAdmissionRejected("MT5 admission state read failed")
        account_values = account._asdict()
        terminal_values = terminal._asdict()
        if (
            account_values.get("login") != expected_login
            or account_values.get("server") != expected_server
            or type(account_values.get("trade_mode")) is not int
            or account_values["trade_mode"] != DEMO_TRADE_MODE
            or account_values.get("currency") != "USD"
        ):
            raise DemoExecutionContractError("MT5 admission account identity drifted")
        if (
            terminal_values.get("connected") is not True
            or terminal_values.get("trade_allowed") is not True
        ):
            raise DemoAdmissionRejected("MT5 admission terminal state unavailable")
        symbol_info = sdk.symbol_info(admission.symbol)
        tick = sdk.symbol_info_tick(admission.symbol)
        if symbol_info is None or tick is None:
            raise DemoAdmissionRejected("MT5 symbol contract/tick read failed")
        tick_values = tick._asdict()
        now = datetime.now(UTC)
        tick_time_ms = tick_values.get("time_msc")
        if type(tick_time_ms) is not int:
            raise DemoAdmissionRejected("MT5 symbol tick time is invalid")
        # MT5 tick times are broker server time, not UTC.
        age_ms = int(now.timestamp() * 1000) - (
            tick_time_ms - _server_utc_offset_hours(now) * 3_600_000
        )
        if not (
            -_SERVER_TIME_FUTURE_TOLERANCE_MS
            <= age_ms
            <= _MAX_SNAPSHOT_AGE_SECONDS * 1000
        ):
            raise DemoAdmissionRejected("MT5 symbol tick is stale or future-dated")
        info = symbol_info._asdict()
        order_type = 0 if admission.side == "BUY" else 1
        execution_entry = _finite(
            tick_values.get("ask" if admission.side == "BUY" else "bid"),
            "authoritative execution entry",
        )
        raw_loss = sdk.order_calc_profit(
            order_type,
            admission.symbol,
            1.0,
            execution_entry,
            admission.sl_price,
        )
        margin = sdk.order_calc_margin(
            order_type,
            admission.symbol,
            1.0,
            execution_entry,
        )
        if raw_loss is None or margin is None:
            raise DemoAdmissionRejected("MT5 authoritative loss/margin calculation failed")
        symbol_risk = 0.0
        total_risk = 0.0
        candidate_factors = directional_factor_keys(
            admission.symbol,
            admission.side,
        )
        cluster_risk_by_factor = {factor: 0.0 for factor in candidate_factors}
        for position in positions:
            item = position._asdict()
            sl = item.get("sl")
            if not isinstance(sl, (int, float)) or isinstance(sl, bool) or sl <= 0:
                raise DemoExecutionContractError("Open position without authoritative SL")
            price_open = _finite(item.get("price_open"), "position_price_open")
            if abs(price_open - float(sl)) <= 1e-12:
                # Breakeven SL has zero open risk; MT5 order_calc_profit may return None for zero gap.
                position_loss = 0.0
            else:
                position_loss = sdk.order_calc_profit(
                    item.get("type"),
                    item.get("symbol"),
                    item.get("volume"),
                    price_open,
                    sl,
                )
            if position_loss is None:
                raise DemoAdmissionRejected("MT5 open-position risk calculation failed")
            risk_usd = abs(_finite(position_loss, "position_loss_usd"))
            total_risk += risk_usd
            if item.get("symbol") == admission.symbol:
                symbol_risk += risk_usd
            position_side = (
                "BUY"
                if item.get("type") == 0
                else "SELL"
                if item.get("type") == 1
                else None
            )
            if position_side is not None:
                for factor in directional_factor_keys(
                    str(item.get("symbol")),
                    position_side,
                ).intersection(candidate_factors):
                    cluster_risk_by_factor[factor] += risk_usd
        balance = _finite(account_values.get("balance"), "MT5 balance")
        if balance <= 0:
            raise DemoExecutionContractError("MT5 balance is invalid")
        return BrokerAdmissionSnapshot(
            captured_utc=datetime.now(UTC).isoformat(),
            actual_login=account_values.get("login"),
            actual_server=account_values.get("server"),
            balance_usd=balance,
            free_margin_usd=_finite(account_values.get("margin_free"), "MT5 free margin"),
            raw_loss_per_lot_usd=abs(_finite(raw_loss, "raw_loss_per_lot_usd")),
            margin_per_lot_usd=_finite(margin, "margin_per_lot_usd"),
            volume_min=_finite(info.get("volume_min"), "volume_min"),
            volume_step=_finite(info.get("volume_step"), "volume_step"),
            volume_max=_finite(info.get("volume_max"), "volume_max"),
            current_symbol_risk_pct=symbol_risk / balance * 100.0,
            total_open_risk_pct=total_risk / balance * 100.0,
            same_direction_cluster_risk_pct=(
                max(cluster_risk_by_factor.values(), default=0.0)
                / balance
                * 100.0
            ),
            execution_entry_price=execution_entry,
        )
    finally:
        if sdk.shutdown() is not True:
            raise DemoExecutionContractError("MT5 admission detach failed")


def _load_current_authorization(
    policy: Mapping[str, Any],
) -> tuple[OwnerDemoAuthorization, str]:
    authorization_raw = _read_runtime_bytes(
        policy,
        policy["executor"]["authorization_filename"],
        limit=_MAX_RECEIPT_BYTES,
        name="Owner authorization",
    )
    signature_raw = _read_runtime_bytes(
        policy,
        policy["executor"]["authorization_signature_filename"],
        limit=_MAX_SIGNATURE_BYTES,
        name="Owner authorization signature",
    )
    _verify_authorization_signature(policy, authorization_raw, signature_raw)
    try:
        authorization = OwnerDemoAuthorization.from_mapping(
            json.loads(authorization_raw)
        )
    except json.JSONDecodeError as exc:
        raise DemoExecutionContractError("Owner authorization is invalid JSON") from exc
    return authorization, hashlib.sha256(authorization_raw).hexdigest()


def validate_admission(
    admission: DemoAdmission,
    *,
    policy_path: Path = DEFAULT_POLICY_PATH,
) -> float:
    """Admit one intent and return the volume to send (never above policy lots)."""
    policy, policy_raw = _load_policy_bytes(policy_path)
    authorization, authorization_sha256 = _load_current_authorization(policy)
    policy_hash = hashlib.sha256(policy_raw).hexdigest()
    ci_raw = _read_runtime_bytes(
        policy,
        policy["executor"]["ci_receipt_filename"],
        limit=_MAX_RECEIPT_BYTES,
        name="CI receipt",
    )
    try:
        ci = CiEvidence.from_mapping(json.loads(ci_raw))
    except json.JSONDecodeError as exc:
        raise DemoExecutionContractError("CI receipt is invalid JSON") from exc
    policy_receipt_raw = _read_runtime_bytes(
        policy,
        policy["executor"]["policy_receipt_filename"],
        limit=_MAX_RECEIPT_BYTES,
        name="Merged policy receipt",
    )
    commit_oid = _validate_owner_authorization(
        authorization,
        policy=policy,
        policy_sha256=policy_hash,
        ci_sha256=hashlib.sha256(ci_raw).hexdigest(),
        source_sha256=policy["strategy"]["source_sha256"],
        preset_sha256=policy["strategy"]["preset_sha256"],
    )
    validate_ci_evidence(
        ci,
        expected_head_oid=commit_oid,
        max_age_seconds=policy["approval"]["max_age_seconds"],
    )
    _validate_policy_merge_receipt(
        policy_receipt_raw,
        policy=policy,
        authorization=authorization,
        policy_sha256=policy_hash,
    )
    _validate_executor_lease(
        policy,
        authorization,
        authorization_sha256=authorization_sha256,
    )
    _validate_staged_binary(policy, authorization)
    now = datetime.now(UTC)
    deadline = _utc(authorization.expires_utc, "authorization.expires_utc")
    if deadline <= now:
        raise DemoExecutionContractError("Demo arm authorization has expired")
    if T3_ENGINE_SYMBOLS.get(admission.engine_id) != admission.symbol:
        raise DemoExecutionContractError("Admission engine/symbol is outside pinned T3 Core7")
    if admission.side not in {"BUY", "SELL"}:
        raise DemoExecutionContractError("Admission side must be BUY or SELL")
    sl = _finite(admission.sl_price, "sl_price")
    risk_mult = _finite(admission.risk_mult, "risk_mult")
    lots = _finite(admission.proposed_lots, "proposed_lots")
    if (
        sl <= 0
    ):
        raise DemoExecutionContractError("Every Demo order requires a directional server SL")
    if risk_mult <= 0 or risk_mult > 4.5 + 1e-9:
        raise DemoExecutionContractError("T3 P1 risk multiplier drifted")
    broker = _collect_mt5_admission_snapshot(
        admission,
        expected_login=authorization.expected_login,
        expected_server=authorization.expected_server,
    )
    captured = _utc(broker.captured_utc, "broker admission captured_utc")
    age = datetime.now(UTC) - captured
    if age < timedelta(0) or age > timedelta(
        seconds=policy["executor"]["snapshot_max_age_seconds"]
    ):
        raise DemoAdmissionRejected("Broker admission snapshot is stale or future-dated")
    if broker.actual_login != authorization.expected_login or broker.actual_server != authorization.expected_server:
        raise DemoExecutionContractError("Broker admission identity drifted")
    entry = _finite(
        broker.execution_entry_price,
        "broker execution_entry_price",
    )
    if (
        entry <= 0
        or (admission.side == "BUY" and sl >= entry)
        or (admission.side == "SELL" and sl <= entry)
    ):
        raise DemoAdmissionRejected(
            "Every Demo order requires a directional server SL at the broker entry"
        )
    balance = _finite(broker.balance_usd, "broker balance")
    if balance < float(policy["account"]["capital_usd"]) * _RUN_LOSS_FLOOR_FRACTION:
        raise DemoExecutionContractError("Broker admission balance breached the loss floor")
    raw_loss = _finite(broker.raw_loss_per_lot_usd, "raw_loss_per_lot_usd")
    margin_per_lot = _finite(broker.margin_per_lot_usd, "margin_per_lot_usd")
    free_margin = _finite(broker.free_margin_usd, "free_margin_usd")
    step = _finite(broker.volume_step, "volume_step")
    minimum = _finite(broker.volume_min, "volume_min")
    maximum = _finite(broker.volume_max, "volume_max")
    if (
        raw_loss <= 0
        or margin_per_lot <= 0
        or free_margin <= 0
        or step <= 0
        or minimum <= 0
        or maximum < minimum
    ):
        raise DemoAdmissionRejected("Authoritative sizing inputs invalid")
    loss_value_per_price = raw_loss / abs(entry - sl)
    if (
        loss_value_per_price
        < T3_ENGINE_MIN_LOSS_VALUE_PER_PRICE_USD[admission.engine_id]
        or margin_per_lot
        < T3_ENGINE_MIN_MARGIN_PER_LOT_USD[admission.engine_id]
    ):
        raise DemoAdmissionRejected(
            "Authoritative MT5 contract value is below the pinned Core7 floor"
        )
    current_symbol_risk = _finite(
        broker.current_symbol_risk_pct,
        "current_symbol_risk_pct",
    )
    total_open_risk = _finite(broker.total_open_risk_pct, "total_open_risk_pct")
    cluster_risk = _finite(
        broker.same_direction_cluster_risk_pct,
        "same_direction_cluster_risk_pct",
    )
    if min(current_symbol_risk, total_open_risk, cluster_risk) < 0:
        raise DemoExecutionContractError("Broker risk state cannot be negative")
    expected_symbol_headroom = max(0.0, 2.25 - current_symbol_risk)
    expected_factor_headroom = min(
        max(0.0, 3.0 - total_open_risk),
        max(
            0.0,
            T3_ENGINE_CLUSTER_CAPS[admission.engine_id] - cluster_risk,
        ),
    )
    allowed = min(
        T3_ENGINE_BASE_RISK_PCT[admission.engine_id] * risk_mult,
        expected_symbol_headroom,
        expected_factor_headroom,
    )
    if allowed <= 0:
        raise DemoAdmissionRejected("No policy risk headroom remains")
    expected = round_volume_down_to_step(
        balance * (allowed / 100.0) * 0.95 / raw_loss,
        step,
        minimum,
        maximum,
    )
    if margin_per_lot * expected > free_margin * 0.85 + 1e-9:
        expected = round_volume_down_to_step(
            free_margin * 0.85 / margin_per_lot,
            step,
            minimum,
            maximum,
        )
    # The EA sizes on its signal price; cap to policy lots instead of rejecting drift.
    volume = round_volume_down_to_step(min(lots, expected), step, minimum, maximum)
    if volume <= 0:
        raise DemoAdmissionRejected(
            f"No tradable volume: proposed {lots}, authoritative policy lots {expected}"
        )
    actual_risk_pct = raw_loss * volume / balance * 100.0
    if (
        actual_risk_pct > expected_symbol_headroom + 1e-6
        or actual_risk_pct > expected_factor_headroom + 1e-6
        or margin_per_lot * volume > free_margin * 0.85 + 1e-9
    ):
        raise DemoAdmissionRejected("Admission exceeds authoritative risk/margin limits")
    _validate_staged_binary(policy, authorization)
    return volume


def validate_kill_flat(
    *,
    halted: bool,
    positions: int,
    orders: int,
    inflight: int,
    orphan_no_sl: int,
    terminal_trade_allowed: bool,
    terminal_processes: int,
) -> dict[str, Any]:
    values = (positions, orders, inflight, orphan_no_sl, terminal_processes)
    if any(type(value) is not int or value < 0 for value in values):
        raise DemoExecutionContractError("Kill-flat counters must be nonnegative integers")
    if halted is not True or terminal_trade_allowed is not False:
        raise DemoExecutionContractError("Kill-flat halt/Algo postcondition failed")
    if any(value != 0 for value in values):
        raise DemoExecutionContractError("Kill-flat postcondition failed")
    return {
        "schema": "node2-t3-demo-kill-flat-v1",
        "passed": True,
        "positions": 0,
        "orders": 0,
        "inflight": 0,
        "orphan_no_sl": 0,
        "terminal_trade_allowed": False,
        "terminal_processes": 0,
    }
