"""Integration & unit tests for Naqex Heroku Dead-Man's-Switch & Windows 10 PC Heartbeat Sender."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import threading
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[3]
HEROKU_DIR = ROOT / "tooling/ai-engines/ops_cloud/heroku_deadman"
if str(HEROKU_DIR) not in sys.path:
    sys.path.insert(0, str(HEROKU_DIR))

import app as deadman_app  # noqa: E402
import pc_heartbeat_sender as pc_sender  # noqa: E402


def _req(url: str, *, method: str = "GET", headers: dict | None = None, body: dict | None = None) -> tuple[int, str]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    hdrs = dict(headers or {})
    if body is not None:
        hdrs.setdefault("Content-Type", "application/json")
    r = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(r, timeout=10) as resp:
            return resp.status, resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8")


def test_deadman_auth_alerts_stale_recovery_and_mobile_dashboard():
    assert deadman_app.ORDER_SEND_COUNT == 0
    now_box = [1_795_500_000.0]
    emitted: list[str] = []

    def fake_send(msg: str) -> dict:
        emitted.append(msg)
        return {"sent": ["mock"], "errors": [], "configured": True}

    mon = deadman_app.DeadmanMonitor(
        ingest_token="secret-test-token-123",
        view_token="view-secret-456",
        stale_after_sec=180,
        alert_cooldown_sec=900,
        alert_sender=fake_send,
        clock_fn=lambda: now_box[0],
    )
    srv = deadman_app.create_server(mon, host="127.0.0.1", port=0)
    port = srv.server_address[1]
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    base = f"http://127.0.0.1:{port}"

    try:
        # 1. Health endpoint works without auth
        st, raw = _req(f"{base}/health")
        assert st == 200 and json.loads(raw)["order_send_count"] == 0

        # 2. Ingest fails closed without valid Bearer token
        st, raw = _req(f"{base}/api/heartbeat", method="POST", body={"account_label": "PC1"})
        assert st == 401 and json.loads(raw)["error"] == "MISSING_BEARER_TOKEN"

        st, raw = _req(
            f"{base}/api/heartbeat",
            method="POST",
            headers={"Authorization": "Bearer wrong-token"},
            body={"account_label": "PC1"},
        )
        assert st == 401 and json.loads(raw)["error"] == "INVALID_BEARER_TOKEN"

        # 3. Valid healthy heartbeat ingests cleanly with 0 alerts
        st, raw = _req(
            f"{base}/api/heartbeat",
            method="POST",
            headers={"Authorization": "Bearer secret-test-token-123"},
            body={
                "account_label": "FTMO_HOME_PC",
                "mt5_running": True,
                "heartbeat": {"balance": 10000.0, "equity": 10004.5, "open_positions": 1, "orphan_no_sl": 0, "regime": "NORMAL", "kill_switch": False},
            },
        )
        assert st == 200 and json.loads(raw)["status"] == "OK"
        assert len(emitted) == 0

        # 4. Mobile dashboard requires view token when configured
        st, _ = _req(f"{base}/")
        assert st == 401
        st, html_doc = _req(f"{base}/?token=view-secret-456")
        assert st == 200 and "FTMO_HOME_PC" in html_doc and "10,004.50" in html_doc

        # 5. Simulate PC power loss (> 180s without heartbeat) -> STALE HTML alert fires ONCE (cooldown blocks spam!)
        now_box[0] += 210.0
        staled = mon.check_stale_nodes()
        assert len(staled) == 1
        assert len(emitted) == 1 and "MẤT KẾT NỐI" in emitted[-1] and "3m 30s" in emitted[-1]
        # Second check 30s later within cooldown -> no duplicate spam
        now_box[0] += 30.0
        mon.check_stale_nodes()
        assert len(emitted) == 1

        # 6. PC comes back online -> RECOVERED alert fires immediately!
        st, raw = _req(
            f"{base}/api/heartbeat",
            method="POST",
            headers={"Authorization": "Bearer secret-test-token-123"},
            body={
                "account_label": "FTMO_HOME_PC",
                "mt5_running": True,
                "heartbeat": {"balance": 10000.0, "equity": 10005.0, "open_positions": 1, "orphan_no_sl": 0, "regime": "NORMAL", "kill_switch": False},
            },
        )
        assert st == 200
        assert len(emitted) == 2 and "ĐÃ PHỤC HỒI" in emitted[-1]

        # 7. Orphan no-SL position -> CRITICAL alert fires immediately!
        st, raw = _req(
            f"{base}/api/heartbeat",
            method="POST",
            headers={"Authorization": "Bearer secret-test-token-123"},
            body={
                "account_label": "FTMO_HOME_PC",
                "mt5_running": True,
                "heartbeat": {"balance": 10000.0, "equity": 9980.0, "open_positions": 1, "orphan_no_sl": 1, "regime": "NORMAL", "kill_switch": False},
            },
        )
        assert st == 200 and json.loads(raw)["status"] == "CRITICAL"
        assert len(emitted) == 3 and "ORPHAN_NO_SL=1" in emitted[-1] and "CẢNH BÁO KHẨN" in emitted[-1]

        # 8. DELETE /api/nodes/<label> requires Bearer ingest token and prunes stale test nodes cleanly
        st, _ = _req(f"{base}/api/nodes/FTMO_HOME_PC", method="DELETE")
        assert st == 401
        st, raw = _req(
            f"{base}/api/nodes/FTMO_HOME_PC",
            method="DELETE",
            headers={"Authorization": "Bearer secret-test-token-123"},
        )
        assert st == 200 and json.loads(raw)["ok"] is True
        st, raw = _req(f"{base}/api/status?token=view-secret-456")
        assert st == 200 and json.loads(raw)["nodes"] == []
    finally:
        srv.shutdown()
        srv.server_close()


def test_format_duration_vi_and_html_escaping():
    assert deadman_app.format_duration_vi(45) == "45s"
    assert deadman_app.format_duration_vi(210) == "3m 30s"
    assert deadman_app.format_duration_vi(6497) == "1h 48m"
    html_msg, plain_msg = deadman_app.format_alert_message(
        kind="CRITICAL",
        label="NODE<1>&TEST",
        now_ts=1_795_510_560.0,
        hb={"balance": 10000.0, "equity": 10012.5, "open_positions": 1, "orphan_no_sl": 0, "daily_dd_pct": 0.0, "regime": "NORMAL"},
        reasons=["MT5_PROCESS_DOWN"],
    )
    assert "NODE&lt;1&gt;&amp;TEST" in html_msg
    assert "<b>CẢNH BÁO KHẨN</b>" in html_msg
    assert "NODE<1>&TEST" in plain_msg


def test_deadman_fails_closed_when_ingest_token_unset():
    mon = deadman_app.DeadmanMonitor(ingest_token="")
    ok, err = mon.verify_ingest_token("Bearer anything")
    assert ok is False and err == "INGEST_TOKEN_NOT_CONFIGURED"
    # Astra F20: view token fails closed by default when NAQEX_VIEW_TOKEN is empty!
    assert mon.verify_view_token("", "") is False


def test_deadman_f17_retry_failed_alert_broker_disconnect_and_stale_inner_ts():
    now_box = [1_795_500_000.0]
    calls = [0]

    def flaky_send(msg: str) -> dict:
        calls[0] += 1
        if calls[0] == 1:
            return {"sent": [], "errors": ["telegram:timeout"], "configured": True}
        return {"sent": ["telegram"], "errors": [], "configured": True}

    mon = deadman_app.DeadmanMonitor(
        ingest_token="tok",
        view_token="vtok",
        stale_after_sec=180,
        alert_cooldown_sec=900,
        alert_sender=flaky_send,
        clock_fn=lambda: now_box[0],
    )
    # 1. Broker disconnected + replayed stale inner utc_ts -> CRITICAL & tries alert
    r1 = mon.ingest_heartbeat({
        "account_label": "NODE1",
        "mt5_running": True,
        "heartbeat": {"utc_ts": now_box[0] - 400, "terminal_connected": False, "balance": 10000.0, "equity": 10000.0},
    })
    assert r1["status"] == "CRITICAL"
    assert "BROKER_DISCONNECTED" in r1["reasons"]
    assert any(x.startswith("INNER_HEARTBEAT_STALE=") for x in r1["reasons"])
    assert calls[0] == 1

    # 2. First delivery FAILED -> cooldown must NOT be armed -> retries cleanly 15s later!
    now_box[0] += 15.0
    mon.ingest_heartbeat({
        "account_label": "NODE1",
        "mt5_running": True,
        "heartbeat": {"utc_ts": now_box[0] - 415, "terminal_connected": False, "balance": 10000.0, "equity": 10000.0},
    })
    assert calls[0] == 2
    # 3. Second delivery SUCCEEDED -> cooldown IS now armed -> 3rd call 15s later is suppressed!
    now_box[0] += 15.0
    mon.ingest_heartbeat({
        "account_label": "NODE1",
        "mt5_running": True,
        "heartbeat": {"utc_ts": now_box[0] - 430, "terminal_connected": False, "balance": 10000.0, "equity": 10000.0},
    })
    assert calls[0] == 2


def test_pc_heartbeat_sender_dry_run_and_heroku_manifest(tmp_path: Path):
    assert pc_sender.ORDER_SEND_COUNT == 0
    hb = tmp_path / "naqex_heartbeat.json"
    hb.write_text(json.dumps({"utc_ts": 1795500000, "balance": 10000.0, "equity": 10004.0, "open_positions": 1, "orphan_no_sl": 0}), encoding="utf-8")

    proc = subprocess.run(
        [
            sys.executable, "-X", "utf8",
            str(HEROKU_DIR / "pc_heartbeat_sender.py"),
            "--heartbeat-path", str(hb),
            "--endpoint", "https://example.herokuapp.com/api/heartbeat",
            "--account-label", "TEST_PC",
            "--once", "--dry-run", "--skip-process-check",
        ],
        capture_output=True, text=True, check=False,
    )
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout)
    assert out["dry_run"] is True
    assert out["envelope"]["order_send_count"] == 0
    assert out["envelope"]["heartbeat"]["equity"] == 10004.0

    # Verify Heroku deploy files exist & valid JSON
    assert (HEROKU_DIR / "Procfile").read_text(encoding="utf-8").strip() == "web: python app.py"
    app_json = json.loads((HEROKU_DIR / "app.json").read_text(encoding="utf-8"))
    assert app_json["formation"]["web"]["size"] == "basic"
    assert "heroku-postgresql:essential-0" in app_json["addons"]


def test_win10_home_vps_bootstrap_script_dry_run():
    ps_script = ROOT / "tooling/ai-engines/exports/deployment_kit/vps_kit/setup_win10_home_vps.ps1"
    assert ps_script.is_file()
    proc = subprocess.run(
        [
            "powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
            "-File", str(ps_script),
            "-HeartbeatJsonPath", "C:\\NaqexMT5\\MQL5\\Files\\naqex_heartbeat.json",
            "-AccountLabel", "FTMO_HOME_PC",
            "-RegisterHerokuHeartbeatTask", "-DryRun",
        ],
        capture_output=True, text=True, check=False,
    )
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout)
    assert out["dry_run"] is True and out["order_send"] == 0
    assert any("DRYRUN_OPENSSH" in a for a in out["actions"])
    assert any("DRYRUN_REGISTER_SCHTASK" in a for a in out["actions"])


def test_deadman_r2_08_expected_node_missing_and_unknown_positions():
    """Astra R2-08: alert if expected node never reported (e.g. DB fallback) & flag UNKNOWN positions_state."""
    now_box = [1_795_500_000.0]
    sent_msgs: list[str] = []

    def fake_send(msg: str) -> dict:
        sent_msgs.append(msg)
        return {"sent": ["telegram"], "errors": [], "configured": True}

    mon = deadman_app.DeadmanMonitor(
        ingest_token="tok",
        view_token="vtok",
        stale_after_sec=180,
        expected_nodes=["NAQEX_NODE1"],
        alert_sender=fake_send,
        clock_fn=lambda: now_box[0],
    )
    # After 200s with zero heartbeats ever received -> MUST fire STALE for NAQEX_NODE1!
    now_box[0] += 200.0
    staled = mon.check_stale_nodes()
    assert len(staled) == 1 and staled[0]["account_label"] == "NAQEX_NODE1"
    assert len(sent_msgs) == 1

    # Ingesting heartbeat with positions_state=UNKNOWN / open_positions=-1 / UNRECOVERED_AFTER_GAP -> CRITICAL!
    res = mon.ingest_heartbeat({
        "account_label": "NAQEX_NODE1",
        "mt5_running": True,
        "heartbeat": {
            "utc_ts": now_box[0] - 5,
            "terminal_connected": True,
            "positions_state": "UNKNOWN",
            "anchor_state": "UNRECOVERED_AFTER_GAP",
            "open_positions": -1,
            "balance": 10000.0,
            "equity": 10000.0,
        },
    })
    assert res["status"] == "CRITICAL"
    assert "POSITIONS_STATE_UNKNOWN" in res["reasons"]
    assert "DAILY_ANCHOR_UNRECOVERED" in res["reasons"]


def test_deadman_opsec_rdp_hint_env_and_secret_error_scrubbing(monkeypatch):
    """Wave 2.8A OPSEC: zero hardcoded IP in alerts & bot token / webhook URL scrubbed from exception errors."""
    monkeypatch.delenv("NAQEX_NODE_RDP_HINT", raising=False)
    for kind in ("STALE", "CRITICAL", "WARNING"):
        h_msg, p_msg = deadman_app.format_alert_message(
            kind=kind,
            label="NAQEX_NODE1",
            now_ts=1_795_510_560.0,
            reasons=["MT5_PROCESS_DOWN"],
            age_sec=210.0,
        )
        assert "100.72." not in h_msg and "100.72." not in p_msg
        assert "RDP" not in h_msg and "RDP" not in p_msg

    monkeypatch.setenv("NAQEX_NODE_RDP_HINT", "node-rdp-alias")
    h_with, p_with = deadman_app.format_alert_message(
        kind="STALE",
        label="NAQEX_NODE1",
        now_ts=1_795_510_560.0,
        age_sec=210.0,
    )
    assert "<code>node-rdp-alias</code>" in h_with
    assert "RDP node-rdp-alias" in p_with

    fake_tg_token = "123456789:AAFakeSecretTelegramTokenXYZ"
    fake_webhook = "https://discord.com/api/webhooks/999888777/SuperSecretWebhookToken"

    def _boom(req, timeout=10.0):
        raise RuntimeError(f"Connection failed for {req.full_url} with token={fake_tg_token}")

    monkeypatch.setattr(deadman_app.urllib.request, "urlopen", _boom)
    res = deadman_app.dispatch_alert_message(
        "test alert",
        telegram_bot_token=fake_tg_token,
        telegram_chat_id="42",
        webhook_url=fake_webhook,
    )
    joined = " ".join(res["errors"])
    assert len(res["errors"]) == 2
    assert fake_tg_token not in joined
    assert fake_webhook not in joined
    assert "SuperSecretWebhookToken" not in joined
    assert "<REDACTED" in joined


def test_deadman_red_news_reminders_and_scheduled_digests(tmp_path):
    # Monday 2026-12-28 00:05 UTC = 07:05 VN
    monday_ts = 1_798_416_300.0
    cal = tmp_path / "cal.json"
    cal.write_text(
        json.dumps(
            {
                "events": [
                    {
                        "utc_ts": int(monday_ts + 1800),
                        "utc_iso": "2026-12-28T00:35:00Z",
                        "ccy": "USD",
                        "event": "TEST_CPI_A",
                        "confidence": "OFFICIAL",
                    },
                    {
                        "utc_ts": int(monday_ts + 1800),
                        "utc_iso": "2026-12-28T00:35:00Z",
                        "ccy": "USD",
                        "event": "TEST_PPI_B",
                        "confidence": "OFFICIAL",
                    },
                    {
                        "utc_ts": int(monday_ts + 2 * 86_400 + 3600),
                        "utc_iso": "2026-12-30T01:05:00Z",
                        "ccy": "GBP",
                        "event": "TEST_BOE_NOTE",
                        "confidence": "OFFICIAL",
                    },
                ]
            }
        ),
        encoding="utf-8",
    )
    now_box = [monday_ts]
    sent: list[str] = []

    def fake_send(msg: str) -> dict:
        sent.append(msg)
        return {"sent": ["telegram"], "errors": [], "configured": True}

    mon = deadman_app.DeadmanMonitor(
        ingest_token="tok",
        view_token="vtok",
        alert_sender=fake_send,
        clock_fn=lambda: now_box[0],
        calendar_path=cal,
        enable_red_news_alerts=True,
        enable_scheduled_digests=True,
        red_news_lead_min=60,
    )
    # 1. Grouped red-news reminder fires once and deduplicates on rerun.
    keys1 = mon.check_red_news_reminders()
    assert keys1 == [f"news:{int(monday_ts + 1800)}"]
    assert len(sent) == 1
    assert "TEST_CPI_A" in sent[0] and "TEST_PPI_B" in sent[0]
    assert mon.check_red_news_reminders() == []

    # 2. Monday 07:05 VN fires WEEKLY digest only, deduplicated on rerun.
    w_keys = mon.check_scheduled_digests()
    assert len(w_keys) == 1 and w_keys[0].startswith("weekly:")
    assert "BÁO CÁO TUẦN" in sent[-1]
    assert "TEST_BOE_NOTE" in sent[-1]
    assert mon.check_scheduled_digests() == []

    # 3. Tuesday 07:05 VN fires DAILY digest once.
    now_box[0] = monday_ts + 86_400
    d_keys = mon.check_scheduled_digests()
    assert d_keys == ["daily:2026-12-29"]
    assert "BÁO CÁO NGÀY" in sent[-1]
    assert mon.check_scheduled_digests() == []


