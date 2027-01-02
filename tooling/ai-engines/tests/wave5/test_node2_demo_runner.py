import hashlib
import json
import os
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from ops_cloud import build_node2_demo_bundle, node2_demo_runner
from ops_cloud.node2_demo_execution import (
    DemoAccountSnapshot,
    DemoAdmissionRejected,
    DemoExecutionContractError,
    load_policy,
)
from ops_cloud.node2_demo_runner import (
    DemoIntentSkipped,
    DemoRunnerError,
    _commit_cursor,
    _execute_intent,
    _read_new_intents,
    _send_broker_request,
    _verify_kill_flat,
    parse_intent,
    prearm_once,
)

POLICY_PATH = (
    Path(__file__).resolve().parents[2]
    / "configs/demo_execution/node2_t3_demo_10k_v1.json"
)
LOGIN = 12345678


class NamedTuple:
    def __init__(self, **values):
        self.values = values
        for key, value in values.items():
            setattr(self, key, value)

    def _asdict(self):
        return dict(self.values)


class FakeSdk:
    TRADE_ACTION_DEAL = 1
    ORDER_TYPE_BUY = 0
    ORDER_TYPE_SELL = 1
    ORDER_TIME_GTC = 0
    ORDER_FILLING_IOC = 1
    ORDER_FILLING_RETURN = 2
    ORDER_FILLING_FOK = 0
    TRADE_RETCODE_DONE = 10009
    TRADE_RETCODE_DONE_PARTIAL = 10010

    def __init__(
        self,
        *,
        trade_mode=0,
        login=LOGIN,
        terminal_trade_allowed=False,
    ):
        self.trade_mode = trade_mode
        self.login = login
        self.terminal_trade_allowed = terminal_trade_allowed
        self.sent = []

    def initialize(self, **_kwargs):
        return True

    def shutdown(self):
        return True

    def account_info(self):
        return NamedTuple(
            login=self.login,
            server="FTMO-Demo",
            trade_mode=self.trade_mode,
            currency="USD",
            leverage=100,
            balance=10000.0,
            equity=10000.0,
            margin_free=10000.0,
        )

    def terminal_info(self):
        return NamedTuple(
            connected=True,
            trade_allowed=self.terminal_trade_allowed,
        )

    def positions_get(self):
        return ()

    def orders_get(self):
        return ()

    def symbol_info(self, symbol):
        return NamedTuple(
            filling_mode=2,
            point=0.001,
            volume_min=0.01,
            volume_step=0.01,
            volume_max=50.0,
        )

    def symbol_info_tick(self, symbol):
        return NamedTuple(
            bid=149.999,
            ask=150.001,
            time_msc=int(__import__("time").time() * 1000),
        )

    def order_send(self, request):
        self.sent.append(dict(request))
        return NamedTuple(
            retcode=self.TRADE_RETCODE_DONE,
            comment="DONE",
            price=request["price"] if "price" in request else 0.0,
            order=len(self.sent),
            deal=len(self.sent),
        )

    def order_calc_profit(self, *args):
        return 100.0 if len(args) == 5 else -1.0

    def history_deals_get(self, *args):
        return ()


class TransientSdk(FakeSdk):
    def __init__(
        self,
        *,
        failed_attaches=0,
        failed_position_reads=0,
        login=LOGIN,
    ):
        super().__init__(login=login, terminal_trade_allowed=True)
        self.failed_attaches = failed_attaches
        self.failed_position_reads = failed_position_reads
        self.initialize_attempts = 0
        self.position_reads = 0
        self.initialize_timeouts_ms = []

    def initialize(self, **_kwargs):
        self.initialize_attempts += 1
        self.initialize_timeouts_ms.append(_kwargs.get("timeout"))
        return self.initialize_attempts > self.failed_attaches

    def positions_get(self):
        self.position_reads += 1
        if self.position_reads <= self.failed_position_reads:
            return None
        return ()

    def last_error(self):
        return (1001, "simulated transient disconnect")


def policy_copy(tmp_path):
    policy = json.loads(POLICY_PATH.read_text(encoding="utf-8"))
    policy["executor"]["runtime_root"] = str(tmp_path / "runtime")
    policy["executor"]["mt5_files_root"] = str(tmp_path / "mt5-files")
    policy["executor"]["reconnect_grace_seconds"] = 5
    policy["account"]["expected_login_sha256"] = hashlib.sha256(
        str(LOGIN).encode("ascii")
    ).hexdigest()
    policy_path = tmp_path / "policy.json"
    policy_path.write_text(json.dumps(policy, indent=2), encoding="utf-8")
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    (tmp_path / "mt5-files").mkdir()
    for name in ("bridge_source_filename", "preset_filename"):
        source = POLICY_PATH.parent / policy["executor"][name]
        (runtime / policy["executor"][name]).write_bytes(source.read_bytes())
    (runtime / policy["executor"]["binary_filename"]).write_bytes(
        b"prearm-demo-binary"
    )
    (runtime / policy["executor"]["producer_key_filename"]).write_bytes(
        b"a" * 64
    )
    return policy_path, policy


def test_process_counts_use_native_exact_snapshot(monkeypatch):
    calls = []

    def snapshot(names):
        calls.append(names)
        if names == {"terminal64.exe"}:
            return [77]
        if names == {"metatester64.exe"}:
            return []
        raise AssertionError(f"unexpected process names: {names}")

    monkeypatch.setattr(node2_demo_runner, "_windows_process_ids", snapshot)
    assert node2_demo_runner._terminal_processes() == 1
    assert calls == [{"terminal64.exe"}]


def valid_row(policy):
    return {
        "utc_ts": "1797247200",
        "account_login": str(LOGIN),
        "intent_id": "intent-E1-000001",
        "engine_id": "E1_USDJPY_TOKYO",
        "magic": "20261120",
        "symbol": "USDJPY",
        "side": "BUY",
        "sl_price": "149.5",
        "base_risk_pct": "0.16",
        "risk_mult": "4.5",
        "proposed_lots": "0.20",
        "signal_price": "150.0",
        "allowed_risk_pct": "0.72",
        "tick_lag_ms": "10",
        "contract_sku": policy["strategy"]["contract_sku"],
        "producer_auth": "0" * 64,
    }


def sign_row(row, key=b"a" * 64):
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
    return {
        **row,
        "producer_auth": hashlib.sha256(
            key + b"|" + payload.encode("utf-8")
        ).hexdigest(),
    }


def test_prearm_heartbeat_is_readonly_and_pin_bound(
    tmp_path,
    monkeypatch,
):
    policy_path, policy = policy_copy(tmp_path)
    monkeypatch.setattr(
        "ops_cloud.node2_demo_runner._metatester_processes",
        lambda: 0,
    )
    sdk = FakeSdk()
    receipt = prearm_once(policy_path, sdk=sdk)
    assert receipt["mode"] == "PREARM_READ_ONLY"
    assert receipt["armed"] is False
    assert receipt["order_send_count"] == 0
    assert receipt["pins"]["preset_sha256"] == policy["strategy"]["preset_sha256"]
    assert sdk.sent == []


def test_prearm_retries_transient_attach_before_intent_intake(
    tmp_path,
    monkeypatch,
):
    policy_path, _ = policy_copy(tmp_path)
    sdk = TransientSdk(failed_attaches=6)
    completed = {
        "entries_seen": 0,
        "order_send_count": 0,
    }
    monkeypatch.setattr(
        "ops_cloud.node2_demo_runner._metatester_processes",
        lambda: 0,
    )
    monkeypatch.setattr(
        "ops_cloud.node2_demo_runner.time.sleep",
        lambda _: None,
    )
    heartbeat = node2_demo_runner._prearm_with_reconnect(
        policy_path,
        sdk=sdk,
        poll_seconds=0.5,
        deadline=datetime.now(UTC) + timedelta(seconds=30),
        completed=completed,
    )

    assert sdk.initialize_attempts == 7
    assert all(
        0 < timeout_ms <= 5000
        for timeout_ms in sdk.initialize_timeouts_ms
    )
    assert sdk.sent == []
    assert completed["entries_seen"] == 0
    assert completed["order_send_count"] == 0
    assert heartbeat["passed"] is True
    assert heartbeat["reconnect_diagnostics"] == {
        "attempts": 7,
        "failures": 6,
        "elapsed_ms": heartbeat["reconnect_diagnostics"]["elapsed_ms"],
        "grace_ms": 5000,
        "recovered": True,
        "last_error_type": None,
        "last_error": None,
        "sdk_last_error": None,
        "retryable": False,
        "will_retry": False,
    }
    retained = node2_demo_runner._prearm_with_reconnect(
        policy_path,
        sdk=TransientSdk(),
        poll_seconds=0.5,
        deadline=datetime.now(UTC) + timedelta(seconds=30),
        completed=completed,
    )
    assert retained["reconnect_diagnostics"] == (
        heartbeat["reconnect_diagnostics"]
    )


def test_prearm_reconnect_timeout_fails_closed_without_order(
    tmp_path,
    monkeypatch,
):
    policy_path, policy = policy_copy(tmp_path)
    sdk = TransientSdk(failed_attaches=100)
    completed = {
        "entries_seen": 0,
        "order_send_count": 0,
    }
    now = [0.0]
    monkeypatch.setattr(
        "ops_cloud.node2_demo_runner._metatester_processes",
        lambda: 0,
    )
    monkeypatch.setattr(
        "ops_cloud.node2_demo_runner.time.monotonic",
        lambda: now[0],
    )
    monkeypatch.setattr(
        "ops_cloud.node2_demo_runner.time.sleep",
        lambda seconds: now.__setitem__(0, now[0] + seconds),
    )

    with pytest.raises(DemoRunnerError, match="grace expired before another attach"):
        node2_demo_runner._prearm_with_reconnect(
            policy_path,
            sdk=sdk,
            poll_seconds=0.5,
            deadline=datetime.now(UTC) + timedelta(seconds=30),
            completed=completed,
        )

    assert sdk.initialize_attempts == 10
    assert sdk.initialize_timeouts_ms == list(range(5000, 0, -500))
    assert sdk.sent == []
    assert completed["order_send_count"] == 0
    diagnostics = completed["reconnect_diagnostics"]
    assert diagnostics["failures"] == 10
    assert diagnostics["elapsed_ms"] == 5000
    assert diagnostics["sdk_last_error"] == {
        "code": 1001,
        "message": "simulated transient disconnect",
    }
    heartbeat = json.loads(
        (
            Path(policy["executor"]["runtime_root"])
            / policy["executor"]["heartbeat_filename"]
        ).read_text(encoding="utf-8")
    )
    assert heartbeat["mode"] == "ARMED_PAIRED_RECONNECT_BLOCKED"
    assert heartbeat["order_intake_blocked"] is True


def test_prearm_retries_unknown_position_state_without_coercing_flat(
    tmp_path,
    monkeypatch,
):
    policy_path, _ = policy_copy(tmp_path)
    sdk = TransientSdk(failed_position_reads=1)
    completed = {
        "entries_seen": 0,
        "order_send_count": 0,
    }
    monkeypatch.setattr(
        "ops_cloud.node2_demo_runner._metatester_processes",
        lambda: 0,
    )
    monkeypatch.setattr(
        "ops_cloud.node2_demo_runner.time.sleep",
        lambda _: None,
    )

    heartbeat = node2_demo_runner._prearm_with_reconnect(
        policy_path,
        sdk=sdk,
        poll_seconds=0.5,
        deadline=datetime.now(UTC) + timedelta(seconds=30),
        completed=completed,
    )

    assert sdk.position_reads == 2
    assert sdk.sent == []
    assert heartbeat["reconnect_diagnostics"]["failures"] == 1
    assert heartbeat["reconnect_diagnostics"]["recovered"] is True


def test_prearm_nontransport_identity_failure_is_not_retried(
    tmp_path,
    monkeypatch,
):
    policy_path, _ = policy_copy(tmp_path)
    sdk = TransientSdk(login=LOGIN + 1)
    completed = {
        "entries_seen": 0,
        "order_send_count": 0,
    }
    sleeps = []
    monkeypatch.setattr(
        "ops_cloud.node2_demo_runner._metatester_processes",
        lambda: 0,
    )
    monkeypatch.setattr(
        "ops_cloud.node2_demo_runner.time.sleep",
        sleeps.append,
    )

    with pytest.raises(DemoRunnerError, match="login hash mismatch"):
        node2_demo_runner._prearm_with_reconnect(
            policy_path,
            sdk=sdk,
            poll_seconds=0.5,
            deadline=datetime.now(UTC) + timedelta(seconds=30),
            completed=completed,
        )

    assert sdk.initialize_attempts == 1
    assert sleeps == []
    assert completed["reconnect_diagnostics"]["retryable"] is False
    assert sdk.sent == []


def test_prearm_reconnect_never_extends_authorization_deadline(
    tmp_path,
    monkeypatch,
):
    policy_path, _ = policy_copy(tmp_path)
    sdk = TransientSdk(failed_attaches=100)
    completed = {
        "entries_seen": 0,
        "order_send_count": 0,
    }
    sleeps = []
    monkeypatch.setattr(
        "ops_cloud.node2_demo_runner.time.sleep",
        sleeps.append,
    )

    with pytest.raises(
        DemoRunnerError,
        match="authorization deadline expired before attach",
    ):
        node2_demo_runner._prearm_with_reconnect(
            policy_path,
            sdk=sdk,
            poll_seconds=0.5,
            deadline=datetime.now(UTC),
            completed=completed,
        )

    assert sdk.initialize_attempts == 0
    assert sleeps == []
    assert completed["reconnect_diagnostics"]["will_retry"] is False
    assert sdk.sent == []


def test_prearm_reconnect_rejects_late_success_after_grace(
    tmp_path,
    monkeypatch,
):
    policy_path, policy = policy_copy(tmp_path)
    sdk = TransientSdk(failed_attaches=1)
    completed = {
        "entries_seen": 0,
        "order_send_count": 0,
    }
    clock = iter((0.0, 0.0, 0.5, 0.5, 5.001))
    monkeypatch.setattr(
        "ops_cloud.node2_demo_runner.time.monotonic",
        lambda: next(clock),
    )
    monkeypatch.setattr(
        "ops_cloud.node2_demo_runner.time.sleep",
        lambda _: None,
    )

    with pytest.raises(DemoRunnerError, match="after grace limit"):
        node2_demo_runner._prearm_with_reconnect(
            policy_path,
            sdk=sdk,
            poll_seconds=0.5,
            deadline=datetime.now(UTC) + timedelta(seconds=30),
            completed=completed,
        )

    assert sdk.initialize_attempts == 2
    assert sdk.sent == []
    diagnostics = completed["reconnect_diagnostics"]
    assert diagnostics["elapsed_ms"] == 5001
    assert diagnostics["recovered"] is False
    heartbeat = json.loads(
        (
            Path(policy["executor"]["runtime_root"])
            / policy["executor"]["heartbeat_filename"]
        ).read_text(encoding="utf-8")
    )
    assert heartbeat["mode"] == "ARMED_PAIRED_RECONNECT_BLOCKED"
    assert heartbeat["order_intake_blocked"] is True


def test_prearm_reconnect_rejects_late_success_after_deadline(
    tmp_path,
):
    policy_path, _ = policy_copy(tmp_path)
    sdk = TransientSdk()
    completed = {
        "entries_seen": 0,
        "order_send_count": 0,
    }

    with pytest.raises(DemoRunnerError, match="authorization deadline"):
        node2_demo_runner._prearm_with_reconnect(
            policy_path,
            sdk=sdk,
            poll_seconds=0.5,
            deadline=datetime.now(UTC),
            completed=completed,
        )

    assert sdk.initialize_attempts == 0
    assert sdk.sent == []
    assert completed["reconnect_diagnostics"]["recovered"] is False


def test_run_owner_executor_does_not_read_intents_during_reconnect(
    tmp_path,
    monkeypatch,
):
    policy_path, policy = policy_copy(tmp_path)
    sdk = TransientSdk(failed_attaches=2)
    read_calls = []
    stop_path = (
        Path(policy["executor"]["runtime_root"])
        / node2_demo_runner._STOP_FILENAME
    )
    monkeypatch.setattr(
        "ops_cloud.node2_demo_runner._metatester_processes",
        lambda: 0,
    )
    monkeypatch.setattr(
        "ops_cloud.node2_demo_runner.time.sleep",
        lambda _: None,
    )
    monkeypatch.setattr(
        "ops_cloud.node2_demo_runner.validate_arm",
        lambda _: {
            "decision": "ARM_ALLOWED",
            "lease_deadline_utc": (
                datetime.now(UTC) + timedelta(seconds=30)
            ).isoformat(),
            "identity": {"captured_utc": datetime.now(UTC).isoformat()},
        },
    )
    monkeypatch.setattr(
        "ops_cloud.node2_demo_runner._initialize_producer_key",
        lambda _: None,
    )

    def read_intents(*_):
        read_calls.append(sdk.initialize_attempts)
        stop_path.write_text("STOP\n", encoding="utf-8")
        return ()

    monkeypatch.setattr(
        "ops_cloud.node2_demo_runner._read_new_intents",
        read_intents,
    )
    monkeypatch.setattr(
        "ops_cloud.node2_demo_runner._flatten_all",
        lambda *args, **kwargs: {"requests_sent": 0},
    )
    monkeypatch.setattr(
        "ops_cloud.node2_demo_runner._verify_kill_flat",
        lambda *args, **kwargs: {"halted": True},
    )
    monkeypatch.setattr(
        "ops_cloud.node2_demo_runner._terminal_processes",
        lambda: 0,
    )
    monkeypatch.setattr(
        "ops_cloud.node2_demo_runner.release_executor_lock",
        lambda _: None,
    )

    completed = node2_demo_runner.run_owner_executor(
        policy_path,
        poll_seconds=0.5,
        sdk=sdk,
    )

    assert read_calls == [3]
    assert completed["reconnect_diagnostics"]["recovered"] is True
    assert completed["entries_seen"] == 0
    assert completed["order_send_count"] == 0
    assert sdk.sent == []


def test_run_owner_executor_preserves_terminal_when_flatten_attach_fails(
    tmp_path,
    monkeypatch,
):
    policy_path, policy = policy_copy(tmp_path)
    stop_path = (
        Path(policy["executor"]["runtime_root"])
        / node2_demo_runner._STOP_FILENAME
    )
    cleanup_calls = []
    monkeypatch.setattr(
        "ops_cloud.node2_demo_runner.validate_arm",
        lambda _: {
            "decision": "ARM_ALLOWED",
            "lease_deadline_utc": (
                datetime.now(UTC) + timedelta(seconds=30)
            ).isoformat(),
            "identity": {"captured_utc": datetime.now(UTC).isoformat()},
        },
    )
    monkeypatch.setattr(
        "ops_cloud.node2_demo_runner._initialize_producer_key",
        lambda _: None,
    )
    monkeypatch.setattr(
        "ops_cloud.node2_demo_runner._prearm_with_reconnect",
        lambda *args, **kwargs: {},
    )

    def read_intents(*_args, **_kwargs):
        stop_path.write_text("STOP\n", encoding="utf-8")
        return ()

    monkeypatch.setattr(
        "ops_cloud.node2_demo_runner._read_new_intents",
        read_intents,
    )
    monkeypatch.setattr(
        "ops_cloud.node2_demo_runner.time.sleep",
        lambda _: None,
    )
    monkeypatch.setattr(
        "ops_cloud.node2_demo_runner._flatten_all",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            DemoRunnerError("MT5 kill-flat attach failed")
        ),
    )
    monkeypatch.setattr(
        "ops_cloud.node2_demo_runner._graceful_close_terminal",
        lambda: cleanup_calls.append("close"),
    )
    monkeypatch.setattr(
        "ops_cloud.node2_demo_runner._force_stop_processes",
        lambda names: cleanup_calls.append("force"),
    )
    monkeypatch.setattr(
        "ops_cloud.node2_demo_runner._terminal_processes",
        lambda: 1,
    )
    monkeypatch.setattr(
        "ops_cloud.node2_demo_runner.release_executor_lock",
        lambda _: None,
    )

    with pytest.raises(DemoRunnerError, match="cleanup failed"):
        node2_demo_runner.run_owner_executor(
            policy_path,
            poll_seconds=0.5,
            sdk=FakeSdk(),
        )

    heartbeat = json.loads(
        (
            Path(policy["executor"]["runtime_root"])
            / policy["executor"]["heartbeat_filename"]
        ).read_text(encoding="utf-8")
    )
    assert cleanup_calls == []
    assert heartbeat["mode"] == "KILL_FLAT_INCOMPLETE"
    assert heartbeat["order_send_count"] == 0
    assert heartbeat["terminal_processes"] == 1


def test_prearm_rejects_stale_snapshot_and_live_account(
    tmp_path,
    monkeypatch,
):
    policy_path, _ = policy_copy(tmp_path)
    monkeypatch.setattr(
        "ops_cloud.node2_demo_runner._metatester_processes",
        lambda: 0,
    )
    with pytest.raises(
        (DemoRunnerError, DemoExecutionContractError),
        match="Demo",
    ):
        prearm_once(policy_path, sdk=FakeSdk(trade_mode=2))

    stale = DemoAccountSnapshot.from_mapping(
        {
            "actual_login": LOGIN,
            "actual_server": "FTMO-Demo",
            "trade_mode": 0,
            "currency": "USD",
            "leverage": 100,
            "balance_usd": 10000.0,
            "equity_usd": 10000.0,
            "terminal_connected": True,
            "terminal_trade_allowed": False,
            "positions": 0,
            "orders": 0,
            "captured_utc": "2000-01-01T00:00:00+00:00",
            "metatester_processes": 0,
        }
    )
    monkeypatch.setattr(
        "ops_cloud.node2_demo_runner._collect_runtime_snapshot",
        lambda *args, **kwargs: stale,
    )
    with pytest.raises(DemoRunnerError, match="5s"):
        prearm_once(policy_path, sdk=FakeSdk())


def test_prearm_rejects_research_only_preset_hash(tmp_path):
    policy_path, policy = policy_copy(tmp_path)
    preset = (
        Path(policy["executor"]["runtime_root"])
        / policy["executor"]["preset_filename"]
    )
    replacement = (
        POLICY_PATH.parent
        / "T3_BALANCED_EV_P1_RESEARCH_REFERENCE.set"
    )
    preset.write_bytes(replacement.read_bytes())
    with pytest.raises(
        (DemoRunnerError, DemoExecutionContractError),
        match="hash|RESEARCH_ONLY",
    ):
        prearm_once(policy_path, sdk=FakeSdk())


def test_intent_rejects_live_login_contract_magic_and_stale_tick(tmp_path):
    _, policy = policy_copy(tmp_path)
    good = valid_row(policy)
    assert parse_intent(good, policy=policy).symbol == "USDJPY"
    for changed in (
        {"account_login": "1"},
        {"contract_sku": "OFFLINE_RESEARCH_T3_BALANCED_EV_P1"},
        {"magic": "1"},
        {"side": "HOLD"},
        {"tick_lag_ms": "5001"},
        {"sl_price": "0"},
    ):
        value = dict(good)
        value.update(changed)
        with pytest.raises(DemoRunnerError):
            parse_intent(value, policy=policy)


def test_order_send_is_blocked_when_admission_validator_fails(tmp_path):
    policy_path, policy = policy_copy(tmp_path)
    sdk = FakeSdk(terminal_trade_allowed=True)
    admission = SimpleNamespace()
    validator_calls = []

    def reject(admission_value, *, policy_path):
        validator_calls.append(admission_value)
        raise DemoExecutionContractError("admission rejected")

    with pytest.raises(DemoExecutionContractError, match="admission rejected"):
        _send_broker_request(
            sdk,
            lambda value: {"action": value.TRADE_ACTION_DEAL},
            purpose="ENTRY",
            admission=admission,
            policy_path=policy_path,
            admission_validator=reject,
        )
    assert validator_calls
    assert sdk.sent == []


def test_execute_intent_validates_immediately_before_order_send(
    tmp_path,
    monkeypatch,
):
    policy_path, policy = policy_copy(tmp_path)
    sdk = FakeSdk(terminal_trade_allowed=True)
    intent = parse_intent(valid_row(policy), policy=policy)
    events = []

    def admit(admission, *, policy_path):
        events.append("admit")

    original = sdk.order_send

    def send(request):
        events.append("send")
        return original(request)

    sdk.order_send = send
    monkeypatch.setattr(
        "ops_cloud.node2_demo_runner._deal_commission",
        lambda *args, **kwargs: 0.0,
    )
    receipt = _execute_intent(
        intent,
        policy_path=policy_path,
        sdk=sdk,
        admission_validator=admit,
        before_send=lambda: events.append("cursor"),
    )
    assert events == ["cursor", "admit", "send"]
    assert sdk.sent[0]["sl"] == intent.sl_price
    assert receipt["success"] is True


def test_kill_flat_rejects_orphan_terminal_or_metatester(
    tmp_path,
    monkeypatch,
):
    policy_path, _ = policy_copy(tmp_path)
    monkeypatch.setattr(
        "ops_cloud.node2_demo_runner._graceful_close_terminal",
        lambda: None,
    )
    monkeypatch.setattr(
        "ops_cloud.node2_demo_runner._force_stop_processes",
        lambda names: [],
    )
    monkeypatch.setattr(
        "ops_cloud.node2_demo_runner._terminal_processes",
        lambda: 1,
    )
    monkeypatch.setattr(
        "ops_cloud.node2_demo_runner.time.sleep",
        lambda _: None,
    )
    clocks = iter((0.0, 301.0))
    monkeypatch.setattr(
        "ops_cloud.node2_demo_runner.time.monotonic",
        lambda: next(clocks),
    )
    with pytest.raises(DemoRunnerError, match="cleanup failed"):
        _verify_kill_flat(FakeSdk(), policy_path=policy_path)

    monkeypatch.setattr(
        "ops_cloud.node2_demo_runner._terminal_processes",
        lambda: 0,
    )
    monkeypatch.setattr(
        "ops_cloud.node2_demo_runner._metatester_processes",
        lambda: 1,
    )
    clocks = iter((0.0, 0.0))
    monkeypatch.setattr(
        "ops_cloud.node2_demo_runner.time.monotonic",
        lambda: next(clocks),
    )
    with pytest.raises(DemoRunnerError, match="cleanup failed"):
        _verify_kill_flat(FakeSdk(), policy_path=policy_path)


def test_kill_flat_preserves_terminal_when_broker_flatness_is_unknown(
    tmp_path,
    monkeypatch,
):
    policy_path, _ = policy_copy(tmp_path)
    close_calls = []
    monkeypatch.setattr(
        "ops_cloud.node2_demo_runner._graceful_close_terminal",
        lambda: close_calls.append("close"),
    )

    with pytest.raises(DemoRunnerError, match="preserve the terminal"):
        _verify_kill_flat(
            FakeSdk(),
            policy_path=policy_path,
            broker_flat_verified=False,
        )

    assert close_calls == []


def test_demo_bundle_is_deterministic_and_changes_only_execution_modes():
    bridge = build_node2_demo_bundle.build_source().encode("utf-8")
    preset = build_node2_demo_bundle.build_preset().encode("utf-8")
    assert hashlib.sha256(bridge).hexdigest() == load_policy()["strategy"]["source_sha256"]
    assert hashlib.sha256(preset).hexdigest() == load_policy()["strategy"]["preset_sha256"]
    base = (
        POLICY_PATH.parent
        / "T3_BALANCED_EV_P1_RESEARCH_REFERENCE.set"
    ).read_text(encoding="utf-8")
    generated = preset.decode("utf-8")
    expected_changes = {
        "InpGuardDryRunLogOnly",
        "InpDryRunLogOnly",
        "InpShadowCompareMode",
        "InpContractSku",
        "InpAllowManualHaltFile",
        "InpManualHaltFile",
        "InpNode2DemoRunnerBridge",
    }
    allowed_comment_change = next(
        line for line in base.splitlines() if line.startswith(";")
    )
    base_values = dict(
        line.split("=", 1)
        for line in base.splitlines()
        if line and not line.startswith(";")
    )
    demo_values = dict(
        line.split("=", 1)
        for line in generated.splitlines()
        if line and not line.startswith(";")
    )
    actual_changes = {
        key
        for key in set(base_values) | set(demo_values)
        if base_values.get(key) != demo_values.get(key)
    }
    assert actual_changes == expected_changes
    assert allowed_comment_change not in generated
    source = bridge.decode("utf-8")
    marker = (
        "if(InpNode2DemoRunnerBridge)\n"
        "   {\n"
        "      WriteNode2DemoIntentV103"
    )
    assert marker in source
    assert source.count("g_trade.Buy(") == 1
    assert source.count("g_trade.Sell(") == 1


def test_intent_cursor_rejects_replay_and_rewritten_prefix(tmp_path):
    _, policy = policy_copy(tmp_path)
    intent_path = tmp_path / "intents.csv"
    cursor_path = tmp_path / "cursor.json"
    row = valid_row(policy)
    row = sign_row(row)
    header = ",".join(row)
    intent_path.write_text(
        header + "\n" + ",".join(row[name] for name in row) + "\n",
        encoding="utf-8",
    )
    rows = _read_new_intents(intent_path, cursor_path, policy)
    assert len(rows) == 1
    _commit_cursor(cursor_path, intent_path, rows[0][1], rows[0][0].intent_id)
    assert _read_new_intents(intent_path, cursor_path, policy) == []
    with intent_path.open("a", encoding="utf-8") as stream:
        stream.write(",".join(row[name] for name in row) + "\n")
    with pytest.raises(DemoRunnerError, match="replay"):
        _read_new_intents(intent_path, cursor_path, policy)
    intent_path.write_text("replaced-completely\n", encoding="utf-8")
    with pytest.raises(DemoRunnerError, match="offset|prefix"):
        _read_new_intents(intent_path, cursor_path, policy)


def test_intent_csv_rejects_forged_producer_authentication(tmp_path):
    _, policy = policy_copy(tmp_path)
    intent_path = tmp_path / "intents.csv"
    cursor_path = tmp_path / "cursor.json"
    row = valid_row(policy)
    header = ",".join(row)
    intent_path.write_text(
        header
        + "\n"
        + ",".join(row[name] for name in row)
        + "\n",
        encoding="utf-8",
    )
    with pytest.raises(DemoRunnerError, match="producer authentication failed"):
        _read_new_intents(intent_path, cursor_path, policy)


def test_read_new_intents_skips_high_tick_lag_and_detects_replay(tmp_path):
    _, policy = policy_copy(tmp_path)
    intent_path = tmp_path / "intents.csv"
    cursor_path = tmp_path / "cursor.json"
    row = sign_row({**valid_row(policy), "tick_lag_ms": "5001"})
    header = ",".join(row)
    intent_path.write_text(
        header + "\n" + ",".join(row[name] for name in row) + "\n",
        encoding="utf-8",
    )
    rows = _read_new_intents(intent_path, cursor_path, policy)
    assert len(rows) == 1
    assert isinstance(rows[0][0], DemoIntentSkipped)
    assert rows[0][0].intent_id == row["intent_id"]
    _commit_cursor(cursor_path, intent_path, rows[0][1], rows[0][0].intent_id)
    with intent_path.open("a", encoding="utf-8") as stream:
        stream.write(",".join(row[name] for name in row) + "\n")
    with pytest.raises(DemoRunnerError, match="replay"):
        _read_new_intents(intent_path, cursor_path, policy)


def test_send_broker_request_caps_volume_and_skips_admission_rejection(tmp_path):
    policy_path, _ = policy_copy(tmp_path)
    sdk = FakeSdk(terminal_trade_allowed=True)
    admission = SimpleNamespace()
    req = {"action": sdk.TRADE_ACTION_DEAL, "volume": 0.20, "price": 150.0}
    _send_broker_request(
        sdk,
        lambda _s: req,
        purpose="ENTRY",
        admission=admission,
        policy_path=policy_path,
        admission_validator=lambda *_a, **_k: 0.15,
    )
    assert sdk.sent[0]["volume"] == pytest.approx(0.15)
    assert req["volume"] == pytest.approx(0.15)

    def reject_intent(*_a, **_k):
        raise DemoAdmissionRejected("No policy risk headroom remains")

    with pytest.raises(DemoIntentSkipped, match="headroom"):
        _send_broker_request(
            sdk,
            lambda _s: {"action": sdk.TRADE_ACTION_DEAL, "volume": 0.20},
            purpose="ENTRY",
            admission=admission,
            policy_path=policy_path,
            admission_validator=reject_intent,
        )
    assert len(sdk.sent) == 1


def test_execute_intent_distinguishes_non_fatal_and_fatal_retcodes(
    tmp_path,
    monkeypatch,
):
    policy_path, policy = policy_copy(tmp_path)
    intent = parse_intent(valid_row(policy), policy=policy)
    monkeypatch.setattr(
        "ops_cloud.node2_demo_runner._deal_commission",
        lambda *_a, **_k: 0.0,
    )

    class RejectSdk(FakeSdk):
        def __init__(self, retcode):
            super().__init__(terminal_trade_allowed=True)
            self.retcode = retcode

        def order_send(self, request):
            self.sent.append(dict(request))
            return NamedTuple(
                retcode=self.retcode,
                comment="REJECT",
                price=0.0,
                order=1,
                deal=0,
            )

    with pytest.raises(DemoIntentSkipped) as exc_info:
        _execute_intent(
            intent,
            policy_path=policy_path,
            sdk=RejectSdk(10018),
            admission_validator=lambda *_a, **_k: 0.12,
        )
    assert exc_info.value.sent is True
    tca_path = (
        Path(policy["executor"]["runtime_root"])
        / policy["executor"]["tca_filename"]
    )
    tca = json.loads(tca_path.read_text(encoding="utf-8").splitlines()[-1])
    assert tca["volume"] == pytest.approx(0.12)
    assert tca["retcode"] == 10018

    with pytest.raises(DemoRunnerError) as fatal_info:
        _execute_intent(
            intent,
            policy_path=policy_path,
            sdk=RejectSdk(10012),
            admission_validator=lambda *_a, **_k: 0.12,
        )
    assert not isinstance(fatal_info.value, DemoIntentSkipped)


def test_run_owner_executor_reads_mt5_files_archives_old_and_handles_skips(
    tmp_path,
    monkeypatch,
):
    policy_path, policy = policy_copy(tmp_path)
    runtime_root = Path(policy["executor"]["runtime_root"])
    mt5_root = Path(policy["executor"]["mt5_files_root"])
    stop_path = runtime_root / node2_demo_runner._STOP_FILENAME
    mt5_intent_path = mt5_root / policy["executor"]["intent_filename"]
    cursor_path = runtime_root / node2_demo_runner._CURSOR_FILENAME
    old_csv = b"old-header\nstale-signed-row\n"
    mt5_intent_path.write_bytes(old_csv)
    cursor_path.write_text('{"offset":1}', encoding="utf-8")

    # Remove pre-seeded key so _initialize_producer_key runs cleanly.
    runtime_key = runtime_root / policy["executor"]["producer_key_filename"]
    runtime_key.unlink()

    sdk = FakeSdk(terminal_trade_allowed=True)
    monkeypatch.setattr(
        "ops_cloud.node2_demo_runner._metatester_processes",
        lambda: 0,
    )
    monkeypatch.setattr(
        "ops_cloud.node2_demo_runner.validate_arm",
        lambda _: {
            "decision": "ARM_ALLOWED",
            "lease_deadline_utc": (
                datetime.now(UTC) + timedelta(seconds=30)
            ).isoformat(),
            "identity": {"captured_utc": datetime.now(UTC).isoformat()},
        },
    )
    monkeypatch.setattr(
        "ops_cloud.node2_demo_runner._flatten_all",
        lambda *_a, **_k: {"requests_sent": 0},
    )
    monkeypatch.setattr(
        "ops_cloud.node2_demo_runner._verify_kill_flat",
        lambda *_a, **_k: {"halted": True},
    )
    monkeypatch.setattr(
        "ops_cloud.node2_demo_runner._terminal_processes",
        lambda: 0,
    )
    monkeypatch.setattr(
        "ops_cloud.node2_demo_runner.release_executor_lock",
        lambda _: None,
    )
    orig_execute = node2_demo_runner._execute_intent

    def fake_validator(adm, **_k):
        if adm.proposed_lots == 0.19:
            raise DemoAdmissionRejected("no headroom")
        return 0.15

    monkeypatch.setattr(
        "ops_cloud.node2_demo_runner._execute_intent",
        lambda intent, **kwargs: orig_execute(
            intent,
            admission_validator=fake_validator,
            **kwargs,
        ),
    )
    monkeypatch.setattr(
        "ops_cloud.node2_demo_runner._deal_commission",
        lambda *_a, **_k: 0.0,
    )

    seeded = [False]

    def fake_sleep(_seconds):
        if not seeded[0]:
            key = runtime_key.read_bytes()
            now_ts = int(time.time())
            rows = [
                sign_row(
                    {
                        **valid_row(policy),
                        "utc_ts": str(now_ts - 600),
                        "intent_id": "intent-STALE-01",
                    },
                    key,
                ),
                sign_row(
                    {
                        **valid_row(policy),
                        "utc_ts": str(now_ts),
                        "intent_id": "intent-REJ-0002",
                        "proposed_lots": "0.19",
                    },
                    key,
                ),
                sign_row(
                    {
                        **valid_row(policy),
                        "utc_ts": str(now_ts),
                        "intent_id": "intent-OK-00003",
                        "proposed_lots": "0.20",
                    },
                    key,
                ),
            ]
            header = ",".join(rows[0])
            mt5_intent_path.write_text(
                header
                + "\n"
                + "\n".join(",".join(r[n] for n in r) for r in rows)
                + "\n",
                encoding="utf-8",
            )
            seeded[0] = True
            return
        stop_path.write_text("STOP\n", encoding="utf-8")

    monkeypatch.setattr("ops_cloud.node2_demo_runner.time.sleep", fake_sleep)

    completed = node2_demo_runner.run_owner_executor(
        policy_path,
        poll_seconds=0.5,
        sdk=sdk,
    )

    archived_csvs = list(mt5_root.glob("*.archived-*.csv"))
    assert len(archived_csvs) == 1
    assert archived_csvs[0].read_bytes() == old_csv
    assert list(runtime_root.glob("*.archived-*.json"))
    assert completed["entries_seen"] == 3
    assert completed["entries_skipped"] == 2
    assert completed["tca_receipts"] == 1
    assert completed["order_send_count"] == 1
    assert len(sdk.sent) == 1
    assert sdk.sent[0]["volume"] == pytest.approx(0.15)
    skips = (
        (runtime_root / node2_demo_runner._SKIPS_FILENAME)
        .read_text(encoding="utf-8")
        .splitlines()
    )
    assert len(skips) == 2


def test_prearm_reconnect_recovers_45s_outage_with_180s_grace(
    tmp_path,
    monkeypatch,
):
    policy_path, policy = policy_copy(tmp_path)
    policy["executor"]["reconnect_grace_seconds"] = 180
    policy_path.write_text(json.dumps(policy, indent=2), encoding="utf-8")
    sdk = TransientSdk(failed_attaches=90)
    completed = {"entries_seen": 0, "order_send_count": 0}
    now = [0.0]
    monkeypatch.setattr(
        "ops_cloud.node2_demo_runner._metatester_processes",
        lambda: 0,
    )
    monkeypatch.setattr(
        "ops_cloud.node2_demo_runner.time.monotonic",
        lambda: now[0],
    )
    monkeypatch.setattr(
        "ops_cloud.node2_demo_runner.time.sleep",
        lambda seconds: now.__setitem__(0, now[0] + seconds),
    )
    heartbeat = node2_demo_runner._prearm_with_reconnect(
        policy_path,
        sdk=sdk,
        poll_seconds=0.5,
        deadline=datetime.now(UTC) + timedelta(seconds=300),
        completed=completed,
    )
    assert heartbeat["passed"] is True
    assert sdk.initialize_attempts == 91
    assert max(sdk.initialize_timeouts_ms) <= 10_000
    assert heartbeat["reconnect_diagnostics"]["recovered"] is True
    assert heartbeat["reconnect_diagnostics"]["elapsed_ms"] == 45_000


def test_flatten_all_rejects_disconnected_terminal(tmp_path, monkeypatch):
    policy_path, _ = policy_copy(tmp_path)

    class DisconnectedSdk(FakeSdk):
        def terminal_info(self):
            return NamedTuple(connected=False, trade_allowed=True)

    now = [0.0]
    monkeypatch.setattr(
        "ops_cloud.node2_demo_runner.time.monotonic",
        lambda: now[0],
    )
    monkeypatch.setattr(
        "ops_cloud.node2_demo_runner.time.sleep",
        lambda seconds: now.__setitem__(0, now[0] + seconds),
    )
    with pytest.raises(DemoRunnerError, match="not connected"):
        node2_demo_runner._flatten_all(
            DisconnectedSdk(),
            policy_path=policy_path,
        )


def test_prearm_in_run_allows_drift_within_loss_floor(tmp_path, monkeypatch):
    policy_path, _ = policy_copy(tmp_path)
    monkeypatch.setattr(
        "ops_cloud.node2_demo_runner._metatester_processes",
        lambda: 0,
    )

    class DriftedSdk(FakeSdk):
        def __init__(self, balance, equity):
            super().__init__(terminal_trade_allowed=True)
            self.balance = balance
            self.equity = equity

        def account_info(self):
            return NamedTuple(
                login=self.login,
                server="FTMO-Demo",
                trade_mode=self.trade_mode,
                currency="USD",
                leverage=100,
                balance=self.balance,
                equity=self.equity,
                margin_free=self.equity,
            )

    heartbeat = prearm_once(
        policy_path,
        sdk=DriftedSdk(9985.0, 9980.0),
        arm=True,
        require_flat=False,
    )
    assert heartbeat["passed"] is True
    with pytest.raises(DemoExecutionContractError, match="loss floor"):
        prearm_once(
            policy_path,
            sdk=DriftedSdk(9600.0, 9490.0),
            arm=True,
            require_flat=False,
        )


def test_deal_commission_widens_window_for_server_timezone(monkeypatch):
    captured = {}

    class SpySdk:
        def history_deals_get(self, start, end):
            captured["span"] = end - start
            return (NamedTuple(order=42, commission=-0.35),)

    fee = node2_demo_runner._deal_commission(SpySdk(), SimpleNamespace(order=42))
    assert fee == pytest.approx(0.35)
    assert captured["span"] >= timedelta(days=2)


def test_signed_pnl_returns_zero_for_identical_prices_without_calling_mt5():
    class FailIfCalledSdk:
        ORDER_TYPE_BUY = 0
        ORDER_TYPE_SELL = 1

        def order_calc_profit(self, *_args):
            raise AssertionError("order_calc_profit must not be called for zero gap")

    assert (
        node2_demo_runner._signed_pnl(
            FailIfCalledSdk(),
            "BUY",
            "USDJPY",
            0.77,
            161.856,
            161.856,
        )
        == 0.0
    )


def test_execute_intent_does_not_abort_when_post_fill_tca_calc_fails(
    tmp_path,
    monkeypatch,
):
    policy_path, policy = policy_copy(tmp_path)
    intent = parse_intent(valid_row(policy), policy=policy)

    class NullCalcSdk(FakeSdk):
        def order_calc_profit(self, *_args):
            return None

        def last_error(self):
            return (-2, "simulated calc failure")

    monkeypatch.setattr(
        "ops_cloud.node2_demo_runner._deal_commission",
        lambda *_a, **_k: (_ for _ in ()).throw(DemoRunnerError("deals unavailable")),
    )
    receipt = _execute_intent(
        intent,
        policy_path=policy_path,
        sdk=NullCalcSdk(terminal_trade_allowed=True),
        admission_validator=lambda *_a, **_k: 0.15,
    )
    assert receipt["success"] is True
    assert receipt["nearest_cost_band"] == "UNKNOWN"
    assert len(receipt["tca_calc_errors"]) == 2  # spread + commission; slippage short-circuits at 0.0
    assert any(err.startswith("spread:") for err in receipt["tca_calc_errors"])
    assert any(err.startswith("commission:") for err in receipt["tca_calc_errors"])
    assert "simulated calc failure" in receipt["tca_calc_errors"][0]


def test_deviation_points_distinguishes_fx_from_indices():
    assert node2_demo_runner._deviation_points("USDJPY") == 35
    assert node2_demo_runner._deviation_points("GBPUSD") == 35
    assert node2_demo_runner._deviation_points("EURJPY") == 35
    assert node2_demo_runner._deviation_points("US100.cash") == 450
    assert node2_demo_runner._deviation_points("XAUUSD") == 80


def test_execute_intent_rounds_sl_to_symbol_digits(tmp_path):
    policy_path, policy = policy_copy(tmp_path)
    row = valid_row(policy)
    row["sl_price"] = "149.50045678"
    intent = parse_intent(row, policy=policy)

    class DigitsSdk(FakeSdk):
        def symbol_info(self, symbol):
            info = super().symbol_info(symbol)._asdict()
            info["digits"] = 3
            return NamedTuple(**info)

    sdk = DigitsSdk(terminal_trade_allowed=True)
    receipt = _execute_intent(
        intent,
        policy_path=policy_path,
        sdk=sdk,
        admission_validator=lambda *_a, **_k: 0.15,
    )
    assert receipt["success"] is True
    assert sdk.sent[0]["sl"] == 149.5
    assert sdk.sent[0]["deviation"] == 35


def test_flatten_all_uses_symbol_filling_mode_and_deviation(tmp_path):
    policy_path, _ = policy_copy(tmp_path)

    class FokPositionSdk(FakeSdk):
        POSITION_TYPE_BUY = 0

        def __init__(self):
            super().__init__(terminal_trade_allowed=True)
            self._calls = 0

        def positions_get(self):
            self._calls += 1
            if self._calls <= 2:
                return (
                    NamedTuple(
                        ticket=77,
                        symbol="US100.cash",
                        volume=0.1,
                        type=0,
                        magic=101,
                    ),
                )
            return ()

        def symbol_info(self, symbol):
            info = super().symbol_info(symbol)._asdict()
            info["filling_mode"] = 1  # FOK only
            return NamedTuple(**info)

    sdk = FokPositionSdk()
    out = node2_demo_runner._flatten_all(sdk, policy_path=policy_path)
    assert out["requests_sent"] == 1
    assert sdk.sent[0]["type_filling"] == sdk.ORDER_FILLING_FOK
    assert sdk.sent[0]["deviation"] == 450


def test_execute_intent_recovers_fill_price_and_computes_positive_spread_and_slippage(
    tmp_path,
):
    policy_path, policy = policy_copy(tmp_path)
    intent = parse_intent(valid_row(policy), policy=policy)

    class MarketExecSdk(FakeSdk):
        def symbol_info_tick(self, _symbol):
            return NamedTuple(bid=149.990, ask=150.000, time_msc=1)

        def order_send(self, request):
            self.sent.append(request)
            return NamedTuple(
                retcode=self.TRADE_RETCODE_DONE,
                comment="Request executed",
                order=77,
                deal=0,
                price=0.0,
            )

        def history_deals_get(self, _start, _end):
            return (NamedTuple(order=77, price=150.004, volume=0.15, commission=-0.38),)

        def order_calc_profit(self, order_type, _sym, vol, first, last):
            assert first > 0.0 and last > 0.0
            sign = 1.0 if order_type == self.ORDER_TYPE_BUY else -1.0
            return sign * (last - first) * vol * 1000.0

    receipt = _execute_intent(
        intent,
        policy_path=policy_path,
        sdk=MarketExecSdk(terminal_trade_allowed=True),
        admission_validator=lambda *_a, **_k: 0.15,
    )
    assert receipt["success"] is True
    assert receipt["fill_price"] == pytest.approx(150.004)
    assert receipt["spread_cost_usd"] == pytest.approx(0.75)  # mid 149.995 -> ask 150.000
    assert receipt["slippage_cost_usd"] == pytest.approx(0.60)  # ask 150.000 -> fill 150.004
    assert receipt["commission_usd"] == pytest.approx(0.38)
    assert receipt["observed_friction_usd"] == pytest.approx(1.73)
    assert receipt["tca_calc_errors"] == []
    assert receipt["nearest_cost_band"] == "1.5x"


def test_execute_intent_retries_delayed_deal_history_for_fill_price(
    tmp_path,
    monkeypatch,
):
    policy_path, policy = policy_copy(tmp_path)
    intent = parse_intent(valid_row(policy), policy=policy)
    calls = {"history": 0}
    monkeypatch.setattr("ops_cloud.node2_demo_runner.time.sleep", lambda _s: None)

    class DelayedDealSdk(FakeSdk):
        def symbol_info_tick(self, _symbol):
            return NamedTuple(bid=162.729, ask=162.732, time_msc=1)

        def order_send(self, request):
            self.sent.append(request)
            return NamedTuple(
                retcode=self.TRADE_RETCODE_DONE,
                comment="Request executed",
                order=611606419,
                deal=0,
                price=0.0,
            )

        def history_deals_get(self, _start, _end):
            calls["history"] += 1
            if calls["history"] < 3:
                return ()
            return (
                NamedTuple(
                    ticket=585111222,
                    order=611606419,
                    price=162.735,
                    volume=0.63,
                    commission=-1.58,
                ),
            )

        def order_calc_profit(self, order_type, _sym, vol, first, last):
            sign = 1.0 if order_type == self.ORDER_TYPE_BUY else -1.0
            return sign * (last - first) * vol * 1000.0

    receipt = _execute_intent(
        intent,
        policy_path=policy_path,
        sdk=DelayedDealSdk(terminal_trade_allowed=True),
        admission_validator=lambda *_a, **_k: 0.63,
    )
    assert calls["history"] >= 3
    assert receipt["fill_price"] == pytest.approx(162.735)
    assert receipt["deal"] == 585111222
    assert receipt["commission_usd"] == pytest.approx(1.58)
    assert receipt["slippage_cost_usd"] > 0.0
    assert receipt["tca_calc_errors"] == []


def test_execute_intent_falls_back_to_open_position_after_3s_history_lag(
    tmp_path,
    monkeypatch,
):
    policy_path, policy = policy_copy(tmp_path)
    intent = parse_intent(valid_row(policy), policy=policy)
    calls = {"history": 0, "sleeps": 0}
    monkeypatch.setattr(
        "ops_cloud.node2_demo_runner.time.sleep",
        lambda _s: calls.__setitem__("sleeps", calls["sleeps"] + 1),
    )

    class PositionFallbackSdk(FakeSdk):
        def symbol_info_tick(self, _symbol):
            return NamedTuple(bid=162.729, ask=162.732, time_msc=1)

        def order_send(self, request):
            self.sent.append(request)
            return NamedTuple(
                retcode=self.TRADE_RETCODE_DONE,
                comment="Request executed",
                order=611606419,
                deal=0,
                price=0.0,
            )

        def history_deals_get(self, _start, _end):
            calls["history"] += 1
            return ()

        def positions_get(self):
            return (NamedTuple(ticket=611606419, identifier=611606419, price_open=162.735),)

        def order_calc_profit(self, order_type, _sym, vol, first, last):
            sign = 1.0 if order_type == self.ORDER_TYPE_BUY else -1.0
            return sign * (last - first) * vol * 1000.0

    receipt = _execute_intent(
        intent,
        policy_path=policy_path,
        sdk=PositionFallbackSdk(terminal_trade_allowed=True),
        admission_validator=lambda *_a, **_k: 0.63,
    )
    assert calls["history"] >= 21
    assert calls["sleeps"] == 20
    assert receipt["fill_price"] == pytest.approx(162.735)
    assert receipt["slippage_cost_usd"] > 0.0
    assert receipt["tca_calc_errors"] == []
