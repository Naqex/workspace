"""Pack frozen, consumed M1 trade marks for account-state-aware replay.

No quote downloads or broker calls. Missing observation minutes retain the last
observed mark explicitly; they are not asserted to be observed bars or fills.
"""

from __future__ import annotations

import io
import json
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import zstandard as zstd
from quant_core.io_utils import atomic_write_text, sha256_file

from quant_factory.offensive3 import m1_v103_sprint_optimizer as source
from quant_factory.wave5.owner_budget_inputs import CONTRACT_FIELDS, RUNTIME

OUT = RUNTIME / "owner-event-repair"
ASSETS = {"USDJPY": 0, "GBPUSD": 1, "US100": 2, "EURJPY": 3}
PROFILES = ("T2_SAFE_C00", "T3_BALANCED_EV", "C10_NEWS_ON")
CAPITALS = (10000, 25000, 50000, 100000, 200000)


def raw_loss_and_friction(row):
    if row.get("initial_risk_usd") is not None:
        raw = float(row["initial_risk_usd"])
    elif row.get("entry_conv_rate") is not None and row.get("sl_price") is not None:
        raw = abs(float(row["entry_price"]) - float(row["sl_price"])) * float(row["entry_conv_rate"])
        raw *= 1.0 if row["asset"] == "US100" else 100000.0
    else:
        raise ValueError("Raw SL loss unavailable; cannot substitute arbitrary percentage")
    # FX conversion at stop and entry can differ: stop_cost-initial_risk can
    # even be negative despite positive real friction. Preserve producer costs.
    if row.get("friction_R") is not None:
        friction = float(row["friction_R"]) * float(row["initial_risk_usd"])
    else:
        friction = float(row["stop_risk_with_cost_usd"]) - raw
    if not np.isfinite([raw, friction]).all() or raw <= 0 or friction < -1e-7:
        raise ValueError("Invalid raw SL/friction decomposition")
    return raw, max(0.0, friction)


def phase_vector(spec, phase):
    fn = phase == "funded"
    prefix = "funded" if fn else "eval"
    base = spec["funded_mult"] if fn else spec[phase + "_mult"]
    target = 0.0 if fn else (0.1 if phase == "p1" else 0.05)
    lock = 0.0 if fn else 100 * target * spec[phase + "_lock_trigger"]
    return [
        base,
        target,
        lock,
        base if fn else spec[phase + "_lock_mult"],
        spec[prefix + "_amber_dd_pct"],
        spec[prefix + "_amber_mult"],
        spec[prefix + "_red_dd_pct"],
        spec[prefix + "_red_mult"],
        spec["funded_kill_daily_pct"] if fn else spec[phase + "_kill_daily_pct"],
        spec["funded_kill_static_pct"] if fn else spec[phase + "_kill_static_pct"],
        0 if fn else spec["eval_sizing_mode"],
        spec["funded_symcap_pct"] if fn else spec[phase + "_symcap_pct"],
        spec["funded_usd_cluster_pct"] if fn else spec[phase + "_usd_cluster_pct"],
        spec["funded_jpy_cluster_pct"] if fn else spec[phase + "_jpy_cluster_pct"],
        spec["funded_idx_cluster_pct"] if fn else spec[phase + "_idx_cluster_pct"],
        spec["funded_total_open_cap_pct"] if fn else spec[phase + "_total_open_cap_pct"],
    ]


def weekday_calendar():
    current, end = date(2018, 1, 1), date(2024, 12, 31)
    result = []
    while current <= end:
        if current.weekday() < 5:
            result.append(current.isoformat())
        current += timedelta(days=1)
    return result


def prepare(out: Path = OUT):
    out.mkdir(parents=True, exist_ok=True)
    old = json.loads((RUNTIME / "owner-budget-speeds/inputs.json").read_bytes())
    frozen = source.load_frozen_tapes_direct()
    if frozen["npz_sha256"] != old["frozen_tapes_sha256"]:
        raise ValueError("Historical tape version changed")
    spread = source.calibrate_m1_spread_guard(frozen["tapes"])
    if not spread["available"]:
        raise ValueError("Original spread admissions unavailable")
    tapes, stats = source.apply_shield_b2_b3_guards(
        frozen["tapes"],
        red_news_cal=source.load_red_news_calendar_6ccy(),
        news_pad_sec=600,
        spread_caps_pts=spread["calibrated_dev_caps_a"],
        entry_spread_pts=spread["entry_spread_pts"],
    )
    if stats != old["guard_stats"]:
        raise ValueError("Admission cohort drift")
    days = weekday_calendar()
    source.verify_pre_holdout_days(days)
    frozen_spec = json.loads((RUNTIME / "pareto/mc_spectrum_all_cases.json").read_bytes())["schedules"]
    catalog_path = source.DEFAULT_FIRMS_CATALOG_PATH
    catalog = json.loads(catalog_path.read_bytes())
    contracts, profiles, variants = [], [], []
    for sid in PROFILES:
        for capital in CAPITALS:
            contract = dict(catalog["contracts"][f"ftmo_standard_{capital // 1000}k"])
            contract["payout_days"] = source._payout_cycle_trading_days(contract)
            contracts.append([contract[k] for k in CONTRACT_FIELDS])
            profiles.append([phase_vector(frozen_spec[sid], phase) for phase in ("p1", "p2", "funded")])
            variants.append({"profile": sid, "capital_usd": capital})
    day_meta, trades, all_marks, observation_counts = [], [], [], []
    mark_offset, gap_count, missing_minutes, original_observations = 0, 0, 0, 0
    engine_counts = dict.fromkeys(source.CORE7_IDS, 0)
    friction_summary = {eng: [] for eng in source.CORE7_IDS}
    no_signal_days = 0
    for dk in days:
        cands = sorted(
            [(eng, tapes[eng][dk]) for eng in source.CORE7_IDS if dk in tapes.get(eng, {})],
            key=lambda x: (int(x[1][1][0]), x[0]),
        )
        trade_start, k = len(trades), len(cands)
        if not k:
            day_meta.append([trade_start, 0, mark_offset, 0])
            no_signal_days += 1
            continue
        beginning = min(int(stamps[0]) for _, (_, stamps, _) in cands)
        releases = [int(stamps[-1]) + (0 if row.get("at_open", False) else 60) for _, (row, stamps, _) in cands]
        nminutes = (max(releases) - beginning) // 60 + 1
        cube = np.zeros((nminutes, k, 4), dtype=np.float64)
        for j, (eng, (row, stamps, mark)) in enumerate(cands):
            if len(stamps) < 1 or mark.shape != (len(stamps), 4) or np.any(np.diff(stamps) <= 0):
                raise ValueError("Malformed historical mark path")
            if not np.isfinite(mark).all() or np.any(stamps >= 1735689600):
                raise ValueError("Invalid/non-development mark path")
            offsets = ((stamps - beginning) // 60).astype(np.int64)
            if np.any((stamps - beginning) % 60):
                raise ValueError("Non-minute source timestamps")
            release = (releases[j] - beginning) // 60
            entry = int(offsets[0])
            lookup = np.searchsorted(offsets, np.arange(nminutes), side="right") - 1
            active = lookup >= 0
            cube[active, j, :] = mark[lookup[active], 3, None]
            cube[offsets, j, :] = mark
            cube[release:, j, :] = float(row["net_usd_per_lot"])
            gaps = np.diff(stamps) // 60 - 1
            gap_count += int(np.sum(gaps > 0))
            missing_minutes += int(gaps[gaps > 0].sum())
            original_observations += len(stamps)
            observation_counts.append([len(stamps), int(np.sum(gaps[gaps > 0])), int(stamps[0]), int(stamps[-1])])
            raw, cost = raw_loss_and_friction(row)
            asset = row["asset"]
            # Reuse explicit historical quote conversions where producer has one;
            # avoid the old EURJPY 1.15 notional proxy when entry conversion exists.
            margin, vmin, step, vmax, _ = source.margin_per_lot_for_leverage(
                asset, float(row["entry_price"]), leverage_fx=100, leverage_indices=50
            )
            if asset == "EURJPY" and row.get("entry_conv_rate") is not None:
                margin = 100000 * float(row["entry_price"]) * float(row["entry_conv_rate"]) / 100
            if row.get("margin_quote") is not None and asset in ("USDJPY", "GBPUSD"):
                margin = 100000 * float(row["margin_quote"]) / 100
            trades.append(
                [
                    ASSETS[asset],
                    row["side"],
                    source.CORE7_BASE_RISK_FRAC[eng],
                    entry,
                    release,
                    row["entry_price"],
                    raw,
                    cost,
                    margin,
                    vmin,
                    step,
                    vmax,
                    row["net_usd_per_lot"],
                    1,
                    *source.directional_factor_deltas(asset, row["side"]),
                ]
            )
            engine_counts[eng] += 1
            friction_summary[eng].append(cost)
        flat = cube.reshape(-1)
        all_marks.append(flat)
        day_meta.append([trade_start, k, mark_offset, nminutes])
        mark_offset += len(flat)
    arrays = {
        "day_meta": np.asarray(day_meta, np.int64),
        "trade_meta": np.asarray(trades, np.float64),
        "marks": np.concatenate(all_marks),
        "contracts": np.asarray(contracts, np.float64),
        "profiles": np.asarray(profiles, np.float64),
        "observation_counts": np.asarray(observation_counts, np.int64),
    }
    if not all(np.isfinite(a).all() for a in arrays.values()):
        raise ValueError("Non-finite packed event inputs")
    buffer = io.BytesIO()
    np.savez(buffer, **arrays)
    packed = out / "event_inputs.npz.zst"
    packed.write_bytes(zstd.ZstdCompressor(level=3, threads=2).compress(buffer.getvalue()))
    packed.with_suffix(".zst.sha256").write_text(sha256_file(packed) + "\n")
    manifest = {
        "schema": "owner-event-inputs-v1",
        "arrays_sha256": sha256_file(packed),
        "variants": variants,
        "days": days,
        "fx": old["fx"],
        "source_tape_sha256": frozen["npz_sha256"],
        "source_binding_sha256": frozen["binding_sha256"],
        "catalog_sha256": sha256_file(catalog_path),
        "loader_sha256": sha256_file(__file__),
        "guard_stats": stats,
        "engine_counts": engine_counts,
        "no_signal_weekdays": no_signal_days,
        "old_calendar_days": len(frozen["ext_days"]),
        "new_calendar_days": len(days),
        "source_gap_intervals": gap_count,
        "no_observation_minutes": missing_minutes,
        "source_observations": original_observations,
        "estimated_ram_bytes": sum(a.nbytes for a in arrays.values()),
        "friction_medians_usd_per_lot": {eng: float(np.median(values)) for eng, values in friction_summary.items()},
        "limits": [
            "M1 observed marks, not raw ticks or broker fills; adverse-first OHLC sequence declared",
            "No-observation intervals retain last mark, not observed bars; tick freshness uncertified",
            "Raw SL/quote conversions from pinned producer; native tick-value/session parity unmeasured",
            "Volume min/step and leverage are historical assumptions, not newly measured account specs",
            "Weekdays include zero-signal dates; holiday/nontrading dates remain in modeled calendar clocks",
            "Phase transitions modeled synchronous only after flat witness; no real broker completion delay modeled",
        ],
        "holdout_rows_analysed": 0,
        "order_send_count": 0,
    }
    atomic_write_text(out / "inputs.json", json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
    return manifest, arrays


def load(out: Path = OUT):
    manifest = json.loads((out / "inputs.json").read_bytes())
    source.verify_pre_holdout_days(manifest["days"])
    packed = out / "event_inputs.npz.zst"
    if sha256_file(packed) != manifest["arrays_sha256"] or sha256_file(__file__) != manifest["loader_sha256"]:
        raise ValueError("Event input/source binding changed")
    with np.load(io.BytesIO(zstd.ZstdDecompressor().decompress(packed.read_bytes())), allow_pickle=False) as z:
        arrays = {key: z[key] for key in z.files}
    return manifest, arrays


if __name__ == "__main__":
    m, _ = prepare()
    print(
        json.dumps(
            {
                k: m[k]
                for k in (
                    "new_calendar_days",
                    "no_signal_weekdays",
                    "engine_counts",
                    "source_gap_intervals",
                    "no_observation_minutes",
                    "estimated_ram_bytes",
                )
            }
        )
    )
