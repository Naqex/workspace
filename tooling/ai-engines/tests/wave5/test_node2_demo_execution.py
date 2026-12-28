import hashlib
import json
import math
import subprocess
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import ops_cloud.node2_demo_execution as node2_demo_execution
import pytest
from ops_cloud.node2_demo_execution import (
    BrokerAdmissionSnapshot,
    DemoAccountSnapshot,
    DemoAdmission,
    DemoAdmissionRejected,
    DemoExecutionContractError,
    OwnerDemoAuthorization,
    _metatester_processes,
    _server_utc_offset_hours,
    _windows_process_ids,
    directional_factor_keys,
    release_executor_lock,
    validate_admission,
    validate_arm,
    validate_identity,
    validate_kill_flat,
)

POLICY_PATH = (
    Path(__file__).resolve().parents[2]
    / "configs/demo_execution/node2_t3_demo_10k_v1.json"
)
COMMIT_OID = "b" * 40
EXPECTED_LOGIN = 12345678
EXPECTED_SERVER = "FTMO-Demo"


def test_policy_binds_owner_approved_replacement_demo_login():
    policy = json.loads(POLICY_PATH.read_text(encoding="utf-8"))
    approved = hashlib.sha256(b"1515625902").hexdigest()
    retired = hashlib.sha256(b"1515526658").hexdigest()
    assert policy["account"]["expected_login_sha256"] == approved
    assert policy["account"]["expected_login_sha256"] != retired


@pytest.mark.parametrize(
    "grace_seconds",
    [0, -1, 301, True, 5.5, None, float("nan"), float("inf")],
)
def test_policy_rejects_unbounded_or_poisoned_reconnect_grace(
    tmp_path,
    grace_seconds,
):
    policy = json.loads(POLICY_PATH.read_text(encoding="utf-8"))
    policy["executor"]["runtime_root"] = str(tmp_path / "runtime")
    policy["executor"]["mt5_files_root"] = str(tmp_path / "mt5-files")
    policy["executor"]["reconnect_grace_seconds"] = grace_seconds
    policy_path = tmp_path / "policy.json"
    policy_path.write_text(json.dumps(policy), encoding="utf-8")

    with pytest.raises(
        node2_demo_execution.DemoExecutionContractError,
        match="Executor",
    ):
        node2_demo_execution.load_policy(policy_path)


def test_windows_process_ids_require_complete_exact_inventory(monkeypatch):
    rows = (
        (101, "terminal64.exe"),
        (202, "MetaTester64.EXE"),
        (303, "terminal64.exe.backup"),
    )
    monkeypatch.setattr(
        node2_demo_execution,
        "_windows_process_rows",
        lambda: rows,
    )
    assert _windows_process_ids(
        {"terminal64.exe", "metatester64.exe"}
    ) == [101, 202]
    assert _metatester_processes() == 1
    with pytest.raises(DemoExecutionContractError, match="process names"):
        _windows_process_ids({"../terminal64.exe"})

    monkeypatch.setattr(
        node2_demo_execution,
        "_windows_process_rows",
        lambda: ((101, "terminal64.exe"), (101, "terminal64.exe")),
    )
    with pytest.raises(DemoExecutionContractError, match="duplicate PIDs"):
        _windows_process_ids({"terminal64.exe"})


def test_policy_commit_verification_degrades_only_without_repository(
    tmp_path,
    monkeypatch,
):
    repo = tmp_path / "repo"
    repo.mkdir()
    policy_path = repo / "policy.json"
    policy_path.write_bytes(b"{}")
    monkeypatch.setattr(node2_demo_execution, "REPO_ROOT", repo)
    with pytest.raises(node2_demo_execution._DemoPolicyRepositoryUnavailable):
        node2_demo_execution._verify_policy_commit(
            policy_path,
            COMMIT_OID,
            base_ref="origin/codex/total-offensive-4",
            expected_policy_bytes=b"{}",
        )

    (repo / ".git").mkdir()
    monkeypatch.setattr(
        node2_demo_execution.subprocess,
        "run",
        lambda *args, **kwargs: (_ for _ in ()).throw(FileNotFoundError("git")),
    )
    with pytest.raises(node2_demo_execution._DemoPolicyRepositoryUnavailable):
        node2_demo_execution._verify_policy_commit(
            policy_path,
            COMMIT_OID,
            base_ref="origin/codex/total-offensive-4",
            expected_policy_bytes=b"{}",
        )

    def fail_merge(*args, **kwargs):
        raise subprocess.CalledProcessError(1, args[0])

    monkeypatch.setattr(node2_demo_execution.subprocess, "run", fail_merge)
    with pytest.raises(subprocess.CalledProcessError):
        node2_demo_execution._verify_policy_commit(
            policy_path,
            COMMIT_OID,
            base_ref="origin/codex/total-offensive-4",
            expected_policy_bytes=b"{}",
        )

    calls = 0

    def fail_show(args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            return subprocess.CompletedProcess(args, 0, stdout=b"")
        raise subprocess.CalledProcessError(1, args)

    monkeypatch.setattr(node2_demo_execution.subprocess, "run", fail_show)
    with pytest.raises(subprocess.CalledProcessError):
        node2_demo_execution._verify_policy_commit(
            policy_path,
            COMMIT_OID,
            base_ref="origin/codex/total-offensive-4",
            expected_policy_bytes=b"{}",
        )

    responses = iter(
        (
            subprocess.CompletedProcess([], 0, stdout=b""),
            subprocess.CompletedProcess([], 0, stdout=b'{"drift":true}'),
        )
    )
    monkeypatch.setattr(
        node2_demo_execution.subprocess,
        "run",
        lambda *args, **kwargs: next(responses),
    )
    with pytest.raises(DemoExecutionContractError, match="differ"):
        node2_demo_execution._verify_policy_commit(
            policy_path,
            COMMIT_OID,
            base_ref="origin/codex/total-offensive-4",
            expected_policy_bytes=b"{}",
        )


@pytest.fixture(scope="module")
def owner_keypair(tmp_path_factory):
    root = tmp_path_factory.mktemp("demo-owner-keys")
    private = root / "owner_ed25519"
    subprocess.run(
        [
            "ssh-keygen.exe",
            "-q",
            "-t",
            "ed25519",
            "-N",
            "",
            "-C",
            "naqex-node2-demo-owner",
            "-f",
            str(private),
        ],
        check=True,
        capture_output=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return private, (Path(f"{private}.pub").read_text(encoding="utf-8").strip())


def canonical(value):
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("utf-8")


def policy_document(tmp_path, public_key):
    tmp_path.mkdir(parents=True, exist_ok=True)
    policy = json.loads(POLICY_PATH.read_text(encoding="utf-8"))
    policy["executor"]["runtime_root"] = str(tmp_path / "runtime")
    policy["account"]["expected_login_sha256"] = hashlib.sha256(
        str(EXPECTED_LOGIN).encode("ascii")
    ).hexdigest()
    policy["executor"]["mutex_name"] = (
        "Global\\Naqex-Node2-T3-Demo-"
        + hashlib.sha256(str(tmp_path).encode("utf-8")).hexdigest()[:16]
    )
    policy["approval"]["public_key_openssh"] = public_key
    policy_path = tmp_path / "node2_t3_demo_10k_v1.json"
    policy_path.write_text(json.dumps(policy, indent=2), encoding="utf-8")
    return policy_path, policy


def identity(**changes):
    value = {
        "actual_login": EXPECTED_LOGIN,
        "actual_server": EXPECTED_SERVER,
        "trade_mode": 0,
        "currency": "USD",
        "leverage": 100,
        "balance_usd": 10000.0,
        "equity_usd": 10000.0,
        "terminal_connected": True,
        "terminal_trade_allowed": True,
        "positions": 0,
        "orders": 0,
        "captured_utc": datetime.now(UTC).isoformat(),
        "metatester_processes": 0,
    }
    value.update(changes)
    return DemoAccountSnapshot.from_mapping(value)


def ci_value(**changes):
    value = {
        "schema": None,
        "head_oid": COMMIT_OID,
        "status": "PASS",
        "checks": [
            ["Workspace contracts", "PASS"],
            ["Workspace secret scan", "PASS"],
            ["Trader UI registry", "PASS"],
        ],
        "captured_utc": datetime.now(UTC).isoformat(),
    }
    value.pop("schema")
    value.update(changes)
    return value


def admission_snapshot(**changes):
    value = {
        "captured_utc": datetime.now(UTC).isoformat(),
        "actual_login": EXPECTED_LOGIN,
        "actual_server": EXPECTED_SERVER,
        "balance_usd": 10000.0,
        "free_margin_usd": 10000.0,
        "raw_loss_per_lot_usd": 333.0,
        "margin_per_lot_usd": 1000.0,
        "volume_min": 0.01,
        "volume_step": 0.01,
        "volume_max": 50.0,
        "current_symbol_risk_pct": 0.0,
        "total_open_risk_pct": 0.5,
        "same_direction_cluster_risk_pct": 0.0,
        "execution_entry_price": 150.0,
    }
    value.update(changes)
    return BrokerAdmissionSnapshot(**value)


def admission(**changes):
    value = {
        "engine_id": "E1_USDJPY_TOKYO",
        "symbol": "USDJPY",
        "side": "BUY",
        "sl_price": 149.5,
        "risk_mult": 4.5,
        "proposed_lots": 0.20,
    }
    value.update(changes)
    return DemoAdmission(**value)


def sign_authorization(private_key, authorization_path):
    signature_path = Path(f"{authorization_path}.sig")
    subprocess.run(
        [
            "ssh-keygen.exe",
            "-Y",
            "sign",
            "-f",
            str(private_key),
            "-n",
            "naqex-node2-demo-authorization-v1",
            str(authorization_path),
        ],
        check=True,
        capture_output=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return signature_path


def prepare_runtime(
    tmp_path,
    monkeypatch,
    owner_keypair,
    *,
    identity_changes=None,
    ci_changes=None,
    authorization_changes=None,
    signing_key=None,
):
    private, public = owner_keypair
    policy_path, policy = policy_document(tmp_path, public)
    root = Path(policy["executor"]["runtime_root"])
    root.mkdir(parents=True)
    preset_source = POLICY_PATH.parent / policy["executor"]["preset_filename"]
    (root / policy["executor"]["preset_filename"]).write_bytes(
        preset_source.read_bytes()
    )
    binary = root / policy["executor"]["binary_filename"]
    binary.write_bytes(b"approved-demo-binary")
    binary_sha = hashlib.sha256(binary.read_bytes()).hexdigest()
    manifest_value = {
        "schema": "node2-t3-demo-binary-approval-v1",
        "approved": True,
        "source_sha256": policy["strategy"]["source_sha256"],
        "preset_sha256": policy["strategy"]["preset_sha256"],
        "binary_sha256": binary_sha,
        "holdout_rows_analysed": 0,
        "spend_vnd": 0,
    }
    manifest = root / policy["executor"]["binary_manifest_filename"]
    manifest.write_bytes(canonical(manifest_value))
    manifest_sha = hashlib.sha256(manifest.read_bytes()).hexdigest()
    ci_path = root / policy["executor"]["ci_receipt_filename"]
    ci_path.write_bytes(canonical(ci_value(**(ci_changes or {}))))
    ci_sha = hashlib.sha256(ci_path.read_bytes()).hexdigest()
    policy_receipt = root / policy["executor"]["policy_receipt_filename"]
    policy_receipt.write_bytes(
        canonical(
            {
                "schema": "node2-t3-demo-policy-merge-receipt-v1",
                "policy_commit_sha256": COMMIT_OID,
                "base_ref": policy["authority"]["merged_base_ref"],
                "merged_into_base": True,
                "policy_sha256": hashlib.sha256(
                    policy_path.read_bytes()
                ).hexdigest(),
                "policy_path": (
                    "tooling/ai-engines/configs/demo_execution/"
                    "node2_t3_demo_10k_v1.json"
                ),
                "verified_utc": datetime.now(UTC).isoformat(),
            }
        )
    )
    policy_receipt_sha = hashlib.sha256(
        policy_receipt.read_bytes()
    ).hexdigest()
    issued = datetime.now(UTC) - timedelta(seconds=2)
    authorization_value = {
        "schema": "node2-t3-demo-owner-authorization-v1",
        "contract_id": policy["contract_id"],
        "expected_login": EXPECTED_LOGIN,
        "expected_server": EXPECTED_SERVER,
        "policy_sha256": hashlib.sha256(policy_path.read_bytes()).hexdigest(),
        "policy_commit_sha256": COMMIT_OID,
        "policy_receipt_sha256": policy_receipt_sha,
        "source_sha256": policy["strategy"]["source_sha256"],
        "preset_sha256": policy["strategy"]["preset_sha256"],
        "binary_sha256": binary_sha,
        "binary_manifest_sha256": manifest_sha,
        "ci_receipt_sha256": ci_sha,
        "owner_authorization_ref": "owner-contract-20261214",
        "issued_utc": issued.isoformat(),
        "expires_utc": (issued + timedelta(hours=24)).isoformat(),
        "holdout_rows_analysed": 0,
        "spend_vnd": 0,
    }
    authorization_value.update(authorization_changes or {})
    authorization_path = root / policy["executor"]["authorization_filename"]
    authorization_path.write_bytes(canonical(authorization_value))
    signed = sign_authorization(signing_key or private, authorization_path)
    expected_signature = (
        root / policy["executor"]["authorization_signature_filename"]
    )
    if signed != expected_signature:
        signed.replace(expected_signature)
    monkeypatch.setattr(
        "ops_cloud.node2_demo_execution._verify_policy_commit",
        lambda policy_path, commit_oid, **kwargs: commit_oid,
    )
    monkeypatch.setattr(
        "ops_cloud.node2_demo_execution._collect_mt5_arm_snapshot",
        lambda **kwargs: identity(**(identity_changes or {})),
    )
    return policy_path, policy, authorization_path, expected_signature


def arm_once(tmp_path, monkeypatch, owner_keypair, **kwargs):
    prepared = prepare_runtime(
        tmp_path,
        monkeypatch,
        owner_keypair,
        **kwargs,
    )
    return validate_arm(prepared[0]), prepared


def test_policy_rejects_poisoned_account_modes_and_unsafe_runtime(
    tmp_path,
    monkeypatch,
    owner_keypair,
):
    policy_path, policy, _, _ = prepare_runtime(
        tmp_path,
        monkeypatch,
        owner_keypair,
    )
    policy["account"]["trade_mode"] = 2
    policy_path.write_text(json.dumps(policy, indent=2), encoding="utf-8")
    with pytest.raises(DemoExecutionContractError):
        validate_arm(policy_path)

    policy["account"]["trade_mode"] = 0
    policy["executor"]["mutex_name"] = "../escape"
    policy_path.write_text(json.dumps(policy, indent=2), encoding="utf-8")
    with pytest.raises(DemoExecutionContractError):
        validate_arm(policy_path)


def test_arm_accepts_direct_fresh_demo_snapshot_and_releases(
    tmp_path,
    monkeypatch,
    owner_keypair,
):
    decision, prepared = arm_once(tmp_path, monkeypatch, owner_keypair)
    assert decision["decision"] == "ARM_ALLOWED"
    assert decision["identity"]["actual_login"] == EXPECTED_LOGIN
    assert decision["identity"]["trade_mode"] == 0
    assert Path(decision["executor_lock"]).is_file()
    assert Path(decision["approved_binary_path"]).is_file()
    release_executor_lock(prepared[0])
    assert not Path(decision["executor_lock"]).exists()


@pytest.mark.parametrize(
    "changes",
    (
        {"trade_mode": 2},
        {"actual_login": 87654321},
        {"actual_server": "FTMO-Real"},
        {"currency": "EUR"},
        {"leverage": 50},
        {"balance_usd": 9400.0},
        {"balance_usd": 10600.0},
        {"equity_usd": float("nan")},
        {"terminal_connected": "connected"},
        {"terminal_trade_allowed": False},
        {"positions": 1},
        {"orders": 1},
        {"metatester_processes": 1},
        {"captured_utc": "2000-01-01T00:00:00+00:00"},
    ),
)
def test_arm_rejects_poisoned_or_live_mt5_snapshot(
    tmp_path,
    monkeypatch,
    owner_keypair,
    changes,
):
    policy_path, _, _, _ = prepare_runtime(
        tmp_path,
        monkeypatch,
        owner_keypair,
        identity_changes=changes,
    )
    with pytest.raises(DemoExecutionContractError):
        validate_arm(policy_path)
    policy = json.loads(policy_path.read_text(encoding="utf-8"))
    assert not (
        Path(policy["executor"]["runtime_root"])
        / policy["executor"]["lock_filename"]
    ).exists()


def test_arm_rejects_forged_signature_and_wrong_key(
    tmp_path,
    monkeypatch,
    owner_keypair,
):
    policy_path, _, _, signature = prepare_runtime(
        tmp_path / "forged",
        monkeypatch,
        owner_keypair,
    )
    signature.write_bytes(b"not-a-signature")
    with pytest.raises(DemoExecutionContractError, match="signature"):
        validate_arm(policy_path)

    other = tmp_path / "wrong-key"
    subprocess.run(
        [
            "ssh-keygen.exe",
            "-q",
            "-t",
            "ed25519",
            "-N",
            "",
            "-C",
            "wrong-owner",
            "-f",
            str(other),
        ],
        check=True,
        capture_output=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    wrong_policy, _, _, _ = prepare_runtime(
        tmp_path / "wrong",
        monkeypatch,
        owner_keypair,
        signing_key=other,
    )
    with pytest.raises(DemoExecutionContractError, match="signature|SSHSIG"):
        validate_arm(wrong_policy)


def test_signed_authorization_rejects_stale_ci_and_expired_window(
    tmp_path,
    monkeypatch,
    owner_keypair,
):
    stale_ci, _, _, _ = prepare_runtime(
        tmp_path / "stale-ci",
        monkeypatch,
        owner_keypair,
        ci_changes={"captured_utc": "2000-01-01T00:00:00+00:00"},
    )
    with pytest.raises(DemoExecutionContractError, match="stale"):
        validate_arm(stale_ci)

    expired, _, _, _ = prepare_runtime(
        tmp_path / "expired",
        monkeypatch,
        owner_keypair,
        authorization_changes={
            "issued_utc": "2000-01-01T00:00:00+00:00",
            "expires_utc": "2000-01-02T00:00:00+00:00",
        },
    )
    with pytest.raises(DemoExecutionContractError, match="expired"):
        validate_arm(expired)


def test_arm_rejects_duplicate_mutex_and_unapproved_manifest(
    tmp_path,
    monkeypatch,
    owner_keypair,
):
    decision, prepared = arm_once(tmp_path, monkeypatch, owner_keypair)
    with pytest.raises(DemoExecutionContractError, match="mutex|lock"):
        validate_arm(prepared[0])
    release_executor_lock(prepared[0])
    assert decision["decision"] == "ARM_ALLOWED"

    policy_path, policy, _, _ = prepare_runtime(
        tmp_path / "manifest",
        monkeypatch,
        owner_keypair,
    )
    manifest = (
        Path(policy["executor"]["runtime_root"])
        / policy["executor"]["binary_manifest_filename"]
    )
    manifest.write_bytes(manifest.read_bytes() + b"\n")
    with pytest.raises(DemoExecutionContractError, match="manifest hash"):
        validate_arm(policy_path)


def test_authorization_rejects_real_owner_fields_and_holdout_spend(
    tmp_path,
    monkeypatch,
    owner_keypair,
):
    for index, changes in enumerate(
        (
            {"expected_server": "FTMO-Real"},
            {"holdout_rows_analysed": 1},
            {"spend_vnd": 1},
            {"expected_login": 1},
        )
    ):
        policy_path, _, _, _ = prepare_runtime(
            tmp_path / str(index),
            monkeypatch,
            owner_keypair,
            authorization_changes=changes,
        )
        with pytest.raises(DemoExecutionContractError):
            validate_arm(policy_path)


def test_admission_uses_fresh_broker_specs_and_exact_lots(
    tmp_path,
    monkeypatch,
    owner_keypair,
):
    _, prepared = arm_once(tmp_path, monkeypatch, owner_keypair)
    monkeypatch.setattr(
        "ops_cloud.node2_demo_execution._collect_mt5_admission_snapshot",
        lambda *args, **kwargs: admission_snapshot(),
    )
    assert validate_admission(admission(), policy_path=prepared[0]) == pytest.approx(0.20)
    # Proposed lots above policy lots are capped down instead of rejected.
    assert validate_admission(
        admission(proposed_lots=0.21),
        policy_path=prepared[0],
    ) == pytest.approx(0.20)
    assert validate_admission(
        admission(proposed_lots=0.15),
        policy_path=prepared[0],
    ) == pytest.approx(0.15)
    for changes in (
        {"sl_price": 150.0},
        {"side": "BUY", "sl_price": 150.5},
        {"proposed_lots": 0.005},
        {"risk_mult": 4.6},
        {"risk_mult": True},
        {"sl_price": float("inf")},
    ):
        with pytest.raises(DemoExecutionContractError):
            validate_admission(admission(**changes), policy_path=prepared[0])
    release_executor_lock(prepared[0])


def test_admission_rejects_faked_broker_sizing_or_stale_state(
    tmp_path,
    monkeypatch,
    owner_keypair,
):
    _, prepared = arm_once(tmp_path, monkeypatch, owner_keypair)
    for snapshot in (
        admission_snapshot(raw_loss_per_lot_usd=0.01),
        admission_snapshot(margin_per_lot_usd=0.01),
        admission_snapshot(balance_usd=9000.0),
        admission_snapshot(actual_login=1),
        admission_snapshot(actual_server="FTMO-Real"),
        admission_snapshot(
            captured_utc=(datetime.now(UTC) - timedelta(seconds=10)).isoformat()
        ),
        admission_snapshot(raw_loss_per_lot_usd=float("nan")),
        admission_snapshot(margin_per_lot_usd=float("inf")),
    ):
        monkeypatch.setattr(
            "ops_cloud.node2_demo_execution._collect_mt5_admission_snapshot",
            lambda *args, snap=snapshot, **kwargs: snap,
        )
        with pytest.raises(DemoExecutionContractError):
            validate_admission(admission(), policy_path=prepared[0])
    release_executor_lock(prepared[0])


def test_server_utc_offset_and_tick_freshness(monkeypatch):
    assert _server_utc_offset_hours(datetime(2026, 12, 23, 12, tzinfo=UTC)) == 2
    assert _server_utc_offset_hours(datetime(2026, 7, 15, 12, tzinfo=UTC)) == 3

    class Row:
        def __init__(self, **values):
            self.values = values

        def _asdict(self):
            return dict(self.values)

    def make_sdk(*, tick_age_seconds=1.0, login=EXPECTED_LOGIN, connected=True):
        now = datetime.now(UTC)
        offset_ms = _server_utc_offset_hours(now) * 3_600_000
        tick_msc = int(now.timestamp() * 1000) + offset_ms - int(tick_age_seconds * 1000)

        class Sdk:
            @staticmethod
            def initialize():
                return True

            @staticmethod
            def shutdown():
                return True

            @staticmethod
            def account_info():
                return Row(
                    login=login,
                    server=EXPECTED_SERVER,
                    trade_mode=0,
                    currency="USD",
                    balance=10000.0,
                    margin_free=10000.0,
                )

            @staticmethod
            def terminal_info():
                return Row(connected=connected, trade_allowed=True)

            @staticmethod
            def positions_get():
                return ()

            @staticmethod
            def symbol_info(_sym):
                return Row(volume_min=0.01, volume_step=0.01, volume_max=50.0)

            @staticmethod
            def symbol_info_tick(_sym):
                return Row(bid=149.99, ask=150.01, time_msc=tick_msc)

            @staticmethod
            def order_calc_profit(*_args):
                return -333.0

            @staticmethod
            def order_calc_margin(*_args):
                return 1000.0

        return Sdk()

    monkeypatch.setattr(
        node2_demo_execution.importlib,
        "import_module",
        lambda _name: make_sdk(tick_age_seconds=1.0),
    )
    snap = node2_demo_execution._collect_mt5_admission_snapshot(
        admission(),
        expected_login=EXPECTED_LOGIN,
        expected_server=EXPECTED_SERVER,
    )
    assert snap.execution_entry_price == pytest.approx(150.01)

    monkeypatch.setattr(
        node2_demo_execution.importlib,
        "import_module",
        lambda _name: make_sdk(tick_age_seconds=10.0),
    )
    with pytest.raises(DemoAdmissionRejected, match="stale"):
        node2_demo_execution._collect_mt5_admission_snapshot(
            admission(),
            expected_login=EXPECTED_LOGIN,
            expected_server=EXPECTED_SERVER,
        )

    monkeypatch.setattr(
        node2_demo_execution.importlib,
        "import_module",
        lambda _name: make_sdk(connected=False),
    )
    with pytest.raises(DemoAdmissionRejected, match="terminal state"):
        node2_demo_execution._collect_mt5_admission_snapshot(
            admission(),
            expected_login=EXPECTED_LOGIN,
            expected_server=EXPECTED_SERVER,
        )

    monkeypatch.setattr(
        node2_demo_execution.importlib,
        "import_module",
        lambda _name: make_sdk(login=EXPECTED_LOGIN + 1),
    )
    with pytest.raises(DemoExecutionContractError, match="identity drifted"):
        node2_demo_execution._collect_mt5_admission_snapshot(
            admission(),
            expected_login=EXPECTED_LOGIN,
            expected_server=EXPECTED_SERVER,
        )


def test_validate_identity_in_run_allows_drift_within_loss_floor(tmp_path):
    policy = json.loads(POLICY_PATH.read_text(encoding="utf-8"))
    policy["executor"]["runtime_root"] = str(tmp_path / "runtime")
    policy["executor"]["mt5_files_root"] = str(tmp_path / "mt5-files")
    # With policy Demo arm band (0.95), flat 9990.39 passes while <9500 and >10500 fail.
    validate_identity(
        identity(balance_usd=9990.39, equity_usd=9990.39),
        expected_login=EXPECTED_LOGIN,
        expected_server=EXPECTED_SERVER,
        policy=policy,
        arm=True,
        require_exact_capital=True,
    )
    with pytest.raises(DemoExecutionContractError, match="arm band"):
        validate_identity(
            identity(balance_usd=9499.0, equity_usd=9499.0),
            expected_login=EXPECTED_LOGIN,
            expected_server=EXPECTED_SERVER,
            policy=policy,
            arm=True,
            require_exact_capital=True,
        )
    # In-run drift allows floating equity within the 95% floor.
    validate_identity(
        identity(balance_usd=9980.0, equity_usd=9975.0),
        expected_login=EXPECTED_LOGIN,
        expected_server=EXPECTED_SERVER,
        policy=policy,
        arm=True,
        require_exact_capital=False,
    )
    with pytest.raises(DemoExecutionContractError, match="loss floor"):
        validate_identity(
            identity(balance_usd=9550.0, equity_usd=9499.0),
            expected_login=EXPECTED_LOGIN,
            expected_server=EXPECTED_SERVER,
            policy=policy,
            arm=True,
            require_exact_capital=False,
        )
    # Without arm_capital_min_fraction, exact 10K stays enforced.
    strict_policy = json.loads(json.dumps(policy))
    strict_policy["account"].pop("arm_capital_min_fraction", None)
    with pytest.raises(DemoExecutionContractError, match="capital identity"):
        validate_identity(
            identity(balance_usd=9980.0, equity_usd=9980.0),
            expected_login=EXPECTED_LOGIN,
            expected_server=EXPECTED_SERVER,
            policy=strict_policy,
            arm=True,
            require_exact_capital=True,
        )


def test_admission_rejects_expired_or_replaced_executor_lease(
    tmp_path,
    monkeypatch,
    owner_keypair,
):
    decision, prepared = arm_once(tmp_path, monkeypatch, owner_keypair)
    policy_path, policy, _, _ = prepared
    lock_path = Path(decision["executor_lock"])
    with pytest.raises(PermissionError):
        lock_path.write_bytes(b"replaced")
    actual_pid = __import__("os").getpid()
    with monkeypatch.context() as context:
        context.setattr("ops_cloud.node2_demo_execution.os.getpid", lambda: actual_pid + 1)
        with pytest.raises(DemoExecutionContractError, match="lease|ownership"):
            validate_admission(admission(), policy_path=policy_path)
    release_executor_lock(policy_path)


def test_admission_rejects_post_arm_binary_swap(
    tmp_path,
    monkeypatch,
    owner_keypair,
):
    decision, prepared = arm_once(tmp_path, monkeypatch, owner_keypair)
    approved = Path(decision["approved_binary_path"])
    approved.chmod(0o600)
    with pytest.raises(PermissionError):
        approved.write_bytes(b"swapped-demo-binary")
    monkeypatch.setattr(
        "ops_cloud.node2_demo_execution._collect_mt5_admission_snapshot",
        lambda *args, **kwargs: admission_snapshot(),
    )
    validate_admission(admission(), policy_path=prepared[0])
    release_executor_lock(prepared[0])


def test_admission_rechecks_signed_authorization_bytes(
    tmp_path,
    monkeypatch,
    owner_keypair,
):
    _, prepared = arm_once(tmp_path, monkeypatch, owner_keypair)
    policy_path, policy, authorization_path, _ = prepared
    authorization = json.loads(authorization_path.read_text(encoding="utf-8"))
    authorization["expected_server"] = "FTMO-Real"
    authorization_path.write_bytes(canonical(authorization))
    with pytest.raises(DemoExecutionContractError, match="signature"):
        validate_admission(admission(), policy_path=policy_path)
    release_executor_lock(policy_path)


def test_kill_flat_requires_stopped_flat_and_no_terminal():
    assert validate_kill_flat(
        halted=True,
        positions=0,
        orders=0,
        inflight=0,
        orphan_no_sl=0,
        terminal_trade_allowed=False,
        terminal_processes=0,
    )["passed"]
    for changed in (
        {"halted": False},
        {"positions": 1},
        {"orders": 1},
        {"inflight": 1},
        {"orphan_no_sl": 1},
        {"terminal_trade_allowed": True},
        {"terminal_processes": 1},
    ):
        values = {
            "halted": True,
            "positions": 0,
            "orders": 0,
            "inflight": 0,
            "orphan_no_sl": 0,
            "terminal_trade_allowed": False,
            "terminal_processes": 0,
        }
        values.update(changed)
        with pytest.raises(DemoExecutionContractError):
            validate_kill_flat(**values)


def test_factor_cluster_bindings_include_cross_symbol_correlations():
    assert "JPY_SHORT" in directional_factor_keys("USDJPY", "BUY")
    assert "JPY_SHORT" in directional_factor_keys("EURJPY", "BUY")
    assert "USD_LONG" in directional_factor_keys("USDCAD", "BUY")
    assert "USD_LONG" in directional_factor_keys("GBPUSD", "SELL")
    assert "INDEX_LONG" in directional_factor_keys("US100.cash", "BUY")


def test_engine_base_risk_matches_ea_signals_header():
    import re
    from pathlib import Path
    from ops_cloud.node2_demo_execution import T3_ENGINE_BASE_RISK_PCT

    header = (
        Path(__file__).resolve().parents[2]
        / "exports"
        / "Include"
        / "Naqex_Signals_7E.mqh"
    ).read_text(encoding="utf-8")
    matches = re.findall(
        r"m_baseRisk\[\d+\]\s*=\s*([0-9.]+);\s*//\s*(E\d+_[A-Z0-9_]+)",
        header,
    )
    assert len(matches) == 7
    ea_risks = {engine_id: float(risk) for risk, engine_id in matches}
    assert T3_ENGINE_BASE_RISK_PCT == ea_risks


def test_collect_admission_snapshot_handles_breakeven_open_position(monkeypatch):
    from datetime import UTC, datetime
    from ops_cloud import node2_demo_execution as mod

    now_ms = int(datetime.now(UTC).timestamp() * 1000)

    class Record:
        def __init__(self, **values):
            self._values = values

        def _asdict(self):
            return dict(self._values)

    class BreakevenSdk:
        def initialize(self):
            return True

        def shutdown(self):
            return True

        def account_info(self):
            return Record(
                login=123456,
                server="FTMO-Demo",
                trade_mode=0,
                currency="USD",
                balance=10000.0,
                margin_free=9500.0,
            )

        def terminal_info(self):
            return Record(connected=True, trade_allowed=True)

        def positions_get(self):
            return (
                Record(
                    type=0,
                    symbol="USDJPY",
                    volume=0.5,
                    price_open=160.123,
                    sl=160.123,
                ),
            )

        def symbol_info(self, _symbol):
            return Record(volume_min=0.01, volume_step=0.01, volume_max=50.0)

        def symbol_info_tick(self, _symbol):
            server_ms = now_ms + mod._server_utc_offset_hours(datetime.now(UTC)) * 3_600_000
            return Record(time_msc=server_ms, ask=160.200, bid=160.190)

        def order_calc_profit(self, _type, _sym, _vol, first, last):
            if abs(first - last) <= 1e-12:
                return None
            return -500.0

        def order_calc_margin(self, *_args):
            return 1000.0

    monkeypatch.setattr(mod.importlib, "import_module", lambda _name: BreakevenSdk())
    admission = DemoAdmission(
        engine_id="E1_USDJPY_TOKYO",
        symbol="USDJPY",
        side="BUY",
        sl_price=159.900,
        risk_mult=1.0,
        proposed_lots=0.1,
    )
    snapshot = mod._collect_mt5_admission_snapshot(
        admission,
        expected_login=123456,
        expected_server="FTMO-Demo",
    )
    assert snapshot.total_open_risk_pct == 0.0
    assert snapshot.current_symbol_risk_pct == 0.0


def test_policy_accepts_7_day_window_and_rejects_above_7_days(tmp_path):
    from ops_cloud.node2_demo_execution import load_policy

    policy = json.loads(
        (
            Path(__file__).resolve().parents[2]
            / "configs"
            / "demo_execution"
            / "node2_t3_demo_10k_v1.json"
        ).read_text(encoding="utf-8")
    )
    assert policy["executor"]["max_run_seconds"] == 604800
    assert policy["approval"]["max_age_seconds"] == 604800
    p = tmp_path / "policy.json"
    p.write_text(json.dumps(policy), encoding="utf-8")
    load_policy(p)
    policy["executor"]["max_run_seconds"] = 604801
    p.write_text(json.dumps(policy), encoding="utf-8")
    with pytest.raises(DemoExecutionContractError):
        load_policy(p)
