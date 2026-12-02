"""Bounded prospective quote-only observation using the existing owned Trial session.

No history reads, no orders, no credentials or account IDs in stdout. Artifacts
are private runtime files. A short quote sample cannot measure slippage or edge.
"""

from __future__ import annotations

import json
import math
import subprocess
import time
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from quant_core.io_utils import atomic_write_json, sha256_file

from quant_factory.wave4.ftmo_m1_exporter import DEFAULT_PORTABLE_ROOT
from quant_factory.wave5.owner_execution_qualification import QUAL, ROOT, require


class QuoteOnlySDK:
    ALLOWED = frozenset(("account_info", "terminal_info", "symbol_info", "symbol_info_tick", "symbol_select"))

    def __init__(self, sdk):
        self.sdk = sdk

    def __getattr__(self, name):
        if name not in self.ALLOWED:
            raise ValueError("quote-only SDK method outside allowlist")
        return getattr(self.sdk, name)


def validate_terminal(account, info, values):
    require(account is not None and info is not None, "account/terminal read failed")
    require(
        account.login == int(values["FTMO_MT5_LOGIN"]) and account.server == values["FTMO_MT5_SERVER"],
        "explicit account binding changed",
    )
    require(account.trade_mode == 0 and account.currency == "USD", "demo USD account required")
    require(bool(info.connected), "terminal not connected")
    require(info.trade_allowed is False, "terminal automated trading must be disabled")


def terminal_identities():
    command = (
        "Get-CimInstance Win32_Process -Filter \"Name='terminal64.exe'\" | "
        "Select-Object ProcessId,ExecutablePath,CreationDate,"
        "@{Name='CreatedUtcMs';Expression={([DateTimeOffset]$_.CreationDate).ToUnixTimeMilliseconds()}} | "
        "ConvertTo-Json -Compress"
    )
    raw = subprocess.check_output(
        ["powershell", "-NoProfile", "-Command", command],
        text=True,
        encoding="utf-8",
        timeout=10,
        creationflags=subprocess.CREATE_NO_WINDOW,
    ).strip()
    values = json.loads(raw) if raw else []
    return values if isinstance(values, list) else [values]


def same_owned_process(saved, current):
    return (
        type(saved.get("ProcessId")) is int
        and saved["ProcessId"] > 0
        and saved.get("ExecutablePath")
        and saved.get("CreationDate")
        and saved["ProcessId"] == current.get("ProcessId")
        and saved["CreationDate"] == current.get("CreationDate")
        and str(saved["ExecutablePath"]).casefold() == str(current.get("ExecutablePath", "")).casefold()
    )


@contextmanager
def cached_session():
    import ftmo_trial_runner as runner

    require(not runner.terminal_inventory(), "existing terminal running; do not take over")
    portable = DEFAULT_PORTABLE_ROOT
    ini = QUAL / "cached-readonly.ini"
    ini.write_text(
        "[Common]\nKeepPrivate=0\nNewsEnable=0\n[Charts]\nProfileLast=OwnerQualification_NoCharts\nMaxBars=1\n"
        "[Experts]\nEnabled=0\nAllowLiveTrading=0\nAllowDllImport=0\n[StartUp]\nExpert=\nScript=\n",
        encoding="ascii",
    )
    startup = subprocess.STARTUPINFO()
    startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startup.wShowWindow = 0
    started_ms = int(time.time() * 1000)
    process = subprocess.Popen(
        [str(portable / "terminal64.exe"), "/portable", f"/config:{ini}"],
        cwd=portable,
        startupinfo=startup,
        creationflags=subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    sdk = __import__("MetaTrader5")
    initialized = False
    owned = []
    try:
        initialized = sdk.initialize(str(portable / "terminal64.exe"), timeout=30000, portable=True)
        require(initialized, "cached terminal IPC attach failed")
        owned = [
            p
            for p in terminal_identities()
            if p.get("ExecutablePath") and Path(p["ExecutablePath"]).resolve() == portable / "terminal64.exe"
        ]
        require(len(owned) == 1, "one owned terminal identity required")
        yield str(portable / "terminal64.exe")
    finally:
        try:
            if initialized:
                sdk.shutdown()
        finally:
            # The SDK can relaunch even when initialize() ultimately times out.
            # Pre-launch inventory was empty; reconcile new identities in the
            # exclusively owned portable folder on both success and failure.
            for current in terminal_identities():
                if (
                    current.get("ExecutablePath")
                    and Path(current["ExecutablePath"]).resolve() == portable / "terminal64.exe"
                    and type(current.get("CreatedUtcMs")) is int
                    and current["CreatedUtcMs"] >= started_ms - 1000
                ):
                    if not any(same_owned_process(saved, current) for saved in owned):
                        owned.append(current)
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
            for current in terminal_identities():
                if any(same_owned_process(saved, current) for saved in owned):
                    subprocess.run(
                        ["taskkill", "/PID", str(current["ProcessId"]), "/T", "/F"],
                        capture_output=True,
                        check=False,
                        creationflags=subprocess.CREATE_NO_WINDOW,
                    )
            require(
                not any(same_owned_process(saved, current) for current in terminal_identities() for saved in owned),
                "owned terminal cleanup incomplete",
            )


def run(seconds=120, cached=False, output=None):
    import ftmo_connection
    import ftmo_free_trial_adapter as adapter
    import ftmo_trial_runner as runner
    from ops_cloud.x13_probe import read_ntp_offset_ms

    require(type(seconds) is int and 60 <= seconds <= 180, "bounded 60-180 second observation required")
    folder = (
        Path(output)
        if output is not None
        else QUAL / ("prospective-quotes-" + datetime.now(UTC).strftime("%Y%m%dT%H%M%S"))
    )
    folder = folder.resolve()
    require(folder.is_relative_to(QUAL.resolve()), "quote output must remain in private qualification runtime")
    folder.mkdir(exist_ok=False)
    result = {
        "status": "NOT_OBSERVED",
        "broker_order_calls": 0,
        "history_calls": 0,
        "holdout_rows_analysed": 0,
        "spend_vnd": 0,
        "slippage_measured": False,
        "historical_cost_calibration_certified": False,
        "seconds_requested": seconds,
        "source_sha256": sha256_file(Path(__file__)),
        "stage": "CLOCK_CHECK",
    }
    try:
        offset = read_ntp_offset_ms()
        result["ntp_offset_ms"] = offset
        require(
            offset is not None and math.isfinite(offset) and abs(offset) < 1000,
            "current clock offset unknown or >=1000ms; quote collection not started",
        )
        values = ftmo_connection.credentials(ROOT / "config/ftmo_free_trial.env")
        require(values is not None, "configured Trial credentials unavailable")
        result["stage"] = "ISOLATED_TRIAL_CONNECTION"
        with cached_session() if cached else ftmo_connection.trial_session(values) as terminal:
            result["stage"] = "ACCOUNT_AND_AUTOTRADING_CHECK"
            sdk = __import__("MetaTrader5")
            account, info = sdk.account_info(), sdk.terminal_info()
            validate_terminal(account, info, values)
            positions, orders = sdk.positions_get(), sdk.orders_get()
            require(positions is not None and orders is not None, "position/order read failed; flatness unknown")
            binding = dict(server=account.server, account_hash=adapter.account_hash(account.login, account.server))
            result.update(
                binding=binding,
                terminal_automated_trading=False,
                positions_observed=len(positions),
                orders_observed=len(orders),
                leverage_observed=account.leverage,
                observed_at_unix_ms=int(time.time() * 1000),
            )
            assets = ("USDJPY", "GBPUSD", "EURJPY", "US100.cash")
            result["stage"] = "QUOTE_CAPTURE"
            runner.run(
                "read-only",
                folder / "capture",
                terminal=terminal,
                require_native=True,
                expected_binding=binding,
                owned_sdk=QuoteOnlySDK(sdk),
                symbols=assets,
                seconds=seconds,
            )
            validate_terminal(sdk.account_info(), sdk.terminal_info(), values)
            report = json.loads((folder / "capture/report.json").read_bytes())
            capture = report["quote_window"]
            require(report.get("native_terminal_verified") is True, "native quote source not verified")
            result["coverage"] = capture
            complete = all(
                s["rows"] >= 20 and s["last_msc"] - s["first_msc"] >= (seconds - 10) * 1000
                for s in capture["symbols"].values()
                if s["first_msc"] is not None
            )
            complete = complete and len(capture["symbols"]) == len(assets)
            complete = complete and all(s["first_msc"] is not None for s in capture["symbols"].values())
            result["status"] = "SHORT_QUOTE_SAMPLE_COMPLETE" if complete else "SHORT_QUOTE_SAMPLE_INCOMPLETE"
        result["owned_terminal_cleanup_verified"] = True
    except Exception as exc:
        # Connection helpers already sanitize broker errors; never serialize exception payloads.
        result["status"] = "OBSERVATION_OR_CLEANUP_FAILED"
        result["failure_type"] = type(exc).__name__
        result["failure_stage"] = "CLOCK_OR_OWNED_DEMO_READONLY_OBSERVATION"
        try:
            import MetaTrader5 as sdk

            error = sdk.last_error()
            result["sdk_error_code"] = int(error[0]) if error else None
        except Exception:
            result["sdk_error_code"] = None
    finally:
        atomic_write_json(folder / "receipt.json", result)
    print(json.dumps({k: result[k] for k in ("status", "history_calls", "broker_order_calls", "slippage_measured")}))
    return result


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cached-terminal", action="store_true")
    parser.add_argument("--seconds", type=int, default=120)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    run(seconds=args.seconds, cached=args.cached_terminal, output=args.output)
