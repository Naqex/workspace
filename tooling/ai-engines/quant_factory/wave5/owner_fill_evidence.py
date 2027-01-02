"""Strict audit of existing prospective Demo telemetry and optional read-only deal witness.

Account deal telemetry is separate from sealed research-price history. No price
series, orders, new permissions or live broker actions are requested here.
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
from quant_core.io_utils import atomic_write_json, sha256_file

from quant_factory.wave5.owner_execution_qualification import QUAL, ROOT, require

OUT = QUAL / "existing-fill-audit-v5"


def number(row, key, positive=False):
    try:
        value = float(row[key])
    except (KeyError, TypeError, ValueError):
        raise ValueError("invalid numeric field: " + key) from None
    require(math.isfinite(value) and (not positive or value > 0), "nonfinite/nonpositive field: " + key)
    return value


def validate_rows(rows, expected_login, expected_server):
    require(
        type(expected_login) is int and expected_login > 0 and bool(expected_server),
        "explicit account binding required",
    )
    require(bool(rows), "empty calibration telemetry")
    deals = set()
    pairs = {}
    for row in rows:
        require(row.get("dry_run") in ("False", "false", "0"), "only explicit native/non-dry rows admitted")
        require(
            int(row["account_login"]) == expected_login and row["server"] == expected_server, "fill identity mismatch"
        )
        for key in ("trade_seq", "position_id", "order_id", "deal_id", "utc_ts", "retcode"):
            raw = row[key]
            value = int(raw)
            require(str(value) == raw and value > 0, "invalid fill identifier/timestamp")
        require(row["deal_id"] not in deals, "duplicate calibration deal")
        deals.add(row["deal_id"])
        require(row["symbol"] in ("USDJPY", "GBPUSD", "EURJPY", "US100.cash"), "unexpected calibration symbol")
        require(row["leg"] in ("ENTRY", "EXIT") and row["side"] in ("BUY", "SELL"), "unknown fill leg/side")
        require(row["position_side"] in ("BUY", "SELL"), "unknown position side")
        require((row["side"] == row["position_side"]) == (row["leg"] == "ENTRY"), "position/deal side mismatch")
        require(row["retcode"] in ("10009", "10010"), "successful fill retcode required")
        require(number(row, "latency_ms") >= 0, "negative fill latency")
        require(number(row, "pre_bid", True) <= number(row, "pre_ask", True), "crossed spread")
        for key in ("fill_price", "expected_price", "volume"):
            number(row, key, True)
        for key in ("commission_usd", "swap_usd", "pnl_usd", "adverse_slip_pts", "adverse_slip_bps"):
            number(row, key)
        point = 0.001 if row["symbol"] in ("USDJPY", "EURJPY") else 0.00001 if row["symbol"] == "GBPUSD" else 0.01
        signed = (number(row, "fill_price") - number(row, "expected_price")) * (1 if row["side"] == "BUY" else -1)
        require(abs(number(row, "adverse_slip_pts") - signed / point) <= 0.00051, "signed slippage points mismatch")
        require(
            abs(number(row, "adverse_slip_bps") - signed / number(row, "expected_price") * 10000) <= 0.000051,
            "signed slippage basis points mismatch",
        )
        at = datetime.fromisoformat(row["utc_iso"])
        require(at.tzinfo is not None and abs(at.timestamp() - int(row["utc_ts"])) < 1, "fill timestamp mismatch")
        require(
            datetime(2026, 11, 24, tzinfo=UTC).timestamp()
            <= int(row["utc_ts"])
            < datetime(2026, 11, 27, tzinfo=UTC).timestamp(),
            "telemetry outside registered prospective calibration window",
        )
        key = (row["symbol"], row["trade_seq"], row["position_id"])
        pair = pairs.setdefault(key, {})
        require(row["leg"] not in pair, "duplicate entry/exit leg")
        pair[row["leg"]] = row
    for pair in pairs.values():
        require(set(pair) == {"ENTRY", "EXIT"}, "unpaired calibration roundtrip")
        en, ex = pair["ENTRY"], pair["EXIT"]
        require(int(ex["utc_ts"]) >= int(en["utc_ts"]), "exit before entry")
        require(en["side"] != ex["side"] and en["position_side"] == ex["position_side"], "fill direction mismatch")
        require(abs(number(en, "volume") - number(ex, "volume")) < 1e-10, "entry/exit volume mismatch")
    return pairs


def stats(values):
    require(bool(values) and all(math.isfinite(v) for v in values), "finite samples required")
    return {
        "n": len(values),
        "p50": float(np.percentile(values, 50)),
        "sample_p95": float(np.percentile(values, 95)),
        "maximum": max(values),
    }


def sources():
    from ftmo_connection import credentials

    values = credentials(ROOT / "config/ftmo_free_trial.env")
    require(values is not None, "expected configured calibration account required")
    folder = ROOT / ".runtime/live-overnight"
    files = list(folder.glob("ftmo_calibration_fills_*.csv"))
    require(len(files) == 1, "explicit unique calibration CSV required")
    with files[0].open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    pairs = validate_rows(rows, int(values["FTMO_MT5_LOGIN"]), values["FTMO_MT5_SERVER"])
    return files[0], rows, pairs, values


def audit():
    OUT.mkdir(exist_ok=True)
    require(not (OUT / "telemetry-review.json").exists(), "existing telemetry review frozen")
    path, rows, pairs, _ = sources()
    grouped = {}
    for sym in sorted({r["symbol"] for r in rows}):
        subset = [r for r in rows if r["symbol"] == sym]
        timed = [r for r in subset if r["exit_reason"] != "SL_HIT" and number(r, "latency_ms") > 0]
        grouped[sym] = {
            "legs": len(subset),
            "client_request_latency_ms_reported": stats([number(r, "latency_ms") for r in timed]),
            "automatic_stop_legs_not_client_timed": sum(r["exit_reason"] == "SL_HIT" for r in subset),
            "sessions": dict(Counter(r["session"] for r in subset)),
            "commission_usd": sum(number(r, "commission_usd") for r in subset),
            "swap_usd": sum(number(r, "swap_usd") for r in subset),
            "signed_adverse_slippage_bps": stats([number(r, "adverse_slip_bps") for r in subset]),
        }
    receipt = {
        "schema": "owner-existing-calibration-evidence-v1",
        "source_sha256": sha256_file(path),
        "rows": len(rows),
        "roundtrips": len(pairs),
        "symbols": grouped,
        "reported_client_request_latency_ms": stats(
            [number(r, "latency_ms") for r in rows if r["exit_reason"] != "SL_HIT" and number(r, "latency_ms") > 0]
        ),
        "gross_after_spread_deal_profit_usd": sum(number(r, "pnl_usd") for r in rows),
        "net_after_commission_and_swap_usd": sum(
            number(r, "pnl_usd") + number(r, "commission_usd") + number(r, "swap_usd") for r in rows
        ),
        "native_history_reconciled": False,
        "source_claim": "Existing CSV self-reports Demo fills; native history witness pending",
        "new_broker_order_calls": 0,
        "holdout_price_rows_analysed": 0,
        "quote_prices_are_prospective_execution_telemetry": True,
    }
    atomic_write_json(OUT / "telemetry-review.json", receipt)
    print(
        json.dumps(
            {"reported_fill_legs": len(rows), "reported_roundtrips": len(pairs), "native_history_reconciled": False}
        )
    )
    return receipt


def witness():
    from ftmo_connection import ClockSDK

    from quant_factory.wave5.owner_readonly_observation import cached_session, validate_terminal

    OUT.mkdir(exist_ok=True)
    require(not (OUT / "native-deal-witness.json").exists(), "existing native deal witness frozen")
    path, rows, pairs, values = sources()
    receipt = {
        "status": "NOT_VERIFIED",
        "telemetry_sha256": sha256_file(path),
        "new_broker_order_calls": 0,
        "history_price_series_calls": 0,
        "account_deal_history_calls": 0,
        "holdout_price_rows_analysed": 0,
        "expected_rows": len(rows),
        "matched_rows": 0,
        "unmatched": [],
    }
    try:
        with cached_session():
            sdk = __import__("MetaTrader5")
            validate_terminal(sdk.account_info(), sdk.terminal_info(), values)
            require(sdk.positions_get() is not None and sdk.orders_get() is not None, "current order snapshot unknown")
            start = datetime.fromtimestamp(min(int(r["utc_ts"]) for r in rows) - 86400, UTC)
            end = datetime.fromtimestamp(max(int(r["utc_ts"]) for r in rows) + 86400, UTC)
            normal = ClockSDK(sdk, values["FTMO_MT5_SERVER"])
            receipt["account_deal_history_calls"] = 1
            raw = normal.history_deals_get(start, end)
            require(raw is not None, "native deal history transport failure")
            byid = {str(d.ticket): d for d in raw}
            expected = []
            for row in rows:
                deal = byid.get(row["deal_id"])
                match = deal is not None
                if match:
                    match = (
                        deal.symbol == row["symbol"]
                        and str(deal.position_id) == row["position_id"]
                        and str(deal.order) == row["order_id"]
                        and abs(deal.volume - number(row, "volume")) < 1e-8
                        and abs(deal.price - number(row, "fill_price")) < 1e-7
                        and int(deal.type) == (0 if row["side"] == "BUY" else 1)
                        and int(deal.entry) == (0 if row["leg"] == "ENTRY" else 1)
                        and int(deal.magic) == 20261198
                        and abs(deal.commission + getattr(deal, "fee", 0) - number(row, "commission_usd")) < 1e-4
                        and abs(deal.swap - number(row, "swap_usd")) < 1e-4
                        and abs(deal.profit - number(row, "pnl_usd")) < 1e-4
                        and abs(deal.time - int(row["utc_ts"])) <= 10
                    )
                receipt["matched_rows"] += int(match)
                # Hash the ID in public-facing evidence, keep full raw broker data private.
                identity = hashlib.sha256(row["deal_id"].encode()).hexdigest()
                expected.append(
                    {
                        "deal_id_sha256": identity,
                        "matched": bool(match),
                        "symbol": row["symbol"],
                        "side": row["side"],
                        "leg": row["leg"],
                        "native_type": int(deal.type) if deal is not None else None,
                        "native_entry": int(deal.entry) if deal is not None else None,
                        "native_magic_matches": bool(deal is not None and deal.magic == 20261198),
                    }
                )
            receipt["deal_matches"] = expected
            receipt["native_deals_seen"] = len(raw)
            receipt["status"] = (
                "ALL_MATCHED" if receipt["matched_rows"] == len(rows) else "MISMATCH_OR_MISSING_NATIVE_HISTORY"
            )
            validate_terminal(sdk.account_info(), sdk.terminal_info(), values)
        receipt["owned_cleanup_verified"] = True
    except Exception as exc:
        import traceback

        receipt.update(
            status="NATIVE_WITNESS_FAILED",
            failure_type=type(exc).__name__,
            failure_locations=[
                {"file": Path(f.filename).name, "line": f.lineno, "function": f.name}
                for f in traceback.extract_tb(exc.__traceback__)
            ],
        )
    atomic_write_json(OUT / "native-deal-witness.json", receipt)
    print(json.dumps({k: receipt[k] for k in ("status", "expected_rows", "matched_rows", "new_broker_order_calls")}))
    return receipt


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("audit", "witness"))
    args = parser.parse_args()
    audit() if args.action == "audit" else witness()
