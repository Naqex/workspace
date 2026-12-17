"""Rebuild frozen Wave 5 account tapes for a bounded owner-wallet comparison."""

from __future__ import annotations

import io
import json
from dataclasses import asdict
from pathlib import Path

import numpy as np
import zstandard as zstd
from quant_core.io_utils import sha256_file

from quant_factory.wave5.build_wave5_owner_choices import AI_ENGINES, RUNTIME, build_analysis

OUT = RUNTIME / "owner-budget"
SCHEDULES = ("T2_SAFE_C00", "T3_BALANCED_EV", "BELLMAN_DP_6TIER", "C10_NEWS_ON")
CAPITALS = (10000, 25000, 50000, 100000, 200000)
# Array columns are bound explicitly to prevent one account borrowing another's risk policy.
POLICY_FIELDS = (
    "eval_is_dp",
    "p1_lock_trigger",
    "p2_lock_trigger",
    "p1_lock_frac",
    "p2_lock_frac",
    "eval_amber_dd",
    "eval_amber_mult",
    "eval_red_dd",
    "eval_red_mult",
    "eval_p1_kill_daily",
    "eval_p2_kill_daily",
    "eval_p1_kill_static",
    "eval_p2_kill_static",
    "eval_sizing_mode",
    "fn_amber_dd",
    "fn_red_dd",
    "fn_kill_daily",
    "fn_kill_static",
)
CONTRACT_FIELDS = (
    "capital_usd",
    "fee_orig_usd",
    "fee_promo_usd",
    "card_fx_fee_frac",
    "withdrawal_fee_frac",
    "fee_refund_external_cash_frac",
    "p1_target_frac",
    "p2_target_frac",
    "daily_loss_limit_frac",
    "static_loss_limit_frac",
    "min_trading_days",
    "payout_split_frac",
    "payout_split_max_frac",
    "payout_days",
    "min_payout_usd",
)


def prepare(*, schedules: tuple[str, ...] | None = None, out: Path | None = None) -> dict:
    """Read only explicit 2018..2024 sources; never invoke the remote orchestrator."""
    from quant_factory.wave5 import run_challenge_spectrum_5tiers as old

    schedules = SCHEDULES if schedules is None else schedules
    out = OUT if out is None else out
    if not schedules or len(set(schedules)) != len(schedules):
        raise ValueError("Schedules must be non-empty and unique")
    out.mkdir(parents=True, exist_ok=True)
    analysis = build_analysis()  # Verify SSOT and price pins before using any numerical input.
    raw = json.loads((RUNTIME / "pareto/mc_spectrum_all_cases.json").read_bytes())
    frozen = old.load_frozen_tapes_direct()
    if frozen["npz_sha256"] != raw["upstream_provenance"]["frozen_tapes_npz_sha256"]:
        raise ValueError("Frozen tape version differs from Wave 5")
    days = frozen["ext_days"]
    old.verify_pre_holdout_days(days)
    spread = old.calibrate_m1_spread_guard(frozen["tapes"])
    if not spread["available"]:
        raise ValueError("Cannot silently disable the original spread guard")
    guarded, stats = old.apply_shield_b2_b3_guards(
        frozen["tapes"],
        red_news_cal=old.load_red_news_calendar_6ccy(),
        news_pad_sec=600,
        spread_caps_pts=spread["calibrated_dev_caps_a"],
        entry_spread_pts=spread["entry_spread_pts"],
    )
    if stats != raw["upstream_provenance"]["guard_stats_1x"]:
        raise ValueError(f"Original admission guards do not reconcile: {stats}")
    specs, _ = old.build_all_9_spectrum_schedules()
    catalog_path = AI_ENGINES / "configs/ssot/firms_catalog.json"
    catalog = json.loads(catalog_path.read_bytes())
    variants, contracts, policies, dp, cache = [], [], [], [], {}
    tapes = {}
    for friction in (1.0, 1.5):
        base = guarded if friction == 1 else old.apply_cost_stress_to_tapes(guarded, friction)
        pre = old.prealign_days_for_tapes(days, base)
        nets = np.zeros((3, len(schedules) * len(CAPITALS), 6, len(days)))
        dds = np.zeros_like(nets)
        flags = np.zeros(nets.shape, dtype=np.int8)
        for si, sid in enumerate(schedules):
            spec = specs[sid]
            if json.loads(json.dumps(asdict(spec))) != raw["schedules"][sid]:
                raise ValueError(f"Schedule drift: {sid}")
            p = [
                spec.eval_is_dp,
                spec.p1_lock_trigger,
                spec.p2_lock_trigger,
                spec.p1_lock_mult / spec.p1_mult,
                spec.p2_lock_mult / spec.p2_mult,
                spec.eval_amber_dd_pct / 100,
                spec.eval_amber_mult,
                spec.eval_red_dd_pct / 100,
                spec.eval_red_mult,
                spec.p1_kill_daily_pct / 100,
                spec.p2_kill_daily_pct / 100,
                spec.p1_kill_static_pct / 100,
                spec.p2_kill_static_pct / 100,
                spec.eval_sizing_mode,
                spec.funded_amber_dd_pct / 100,
                spec.funded_red_dd_pct / 100,
                spec.funded_kill_daily_pct / 100,
                spec.funded_kill_static_pct / 100,
            ]
            for ci, cap in enumerate(CAPITALS):
                v = si * 5 + ci
                c = dict(catalog["contracts"][f"ftmo_standard_{cap // 1000}k"])
                c["payout_days"] = old._payout_cycle_trading_days(c)
                built = old._build_phase_tier_arrays(
                    spec=spec,
                    ext_days=days,
                    pre_days=pre,
                    contract=c,
                    friction_mult=friction,
                    cohort_tag="CORE_PORT_7E",
                    trade_size_mults=None,
                    cache=cache,
                )
                for phase, name in enumerate(("p1", "p2", "fn")):
                    n = len(built[name + "_nets"])
                    nets[phase, v, :n] = built[name + "_nets"]
                    dds[phase, v, :n] = built[name + "_dds"]
                    flags[phase, v, :n] = built[name + "_flgs"]
                if friction == 1:
                    variants.append({"schedule": sid, "capital_usd": cap})
                    contracts.append([c[k] for k in CONTRACT_FIELDS])
                    policies.append(p)
                    tiers = np.zeros((2, 6, 3))
                    for phase, tier_list in enumerate((spec.dp_p1_tiers, spec.dp_p2_tiers)):
                        for j, tier in enumerate(tier_list):
                            tiers[phase, j] = tier
                    dp.append(tiers)
                print(f"inputs {friction}x {sid} {cap}", flush=True)
        tapes[f"net_{friction}"] = nets
        tapes[f"dd_{friction}"] = dds
        tapes[f"flag_{friction}"] = flags
    buffer = io.BytesIO()
    np.savez(buffer, **tapes, contracts=np.array(contracts, dtype=float), policies=np.array(policies), dp=np.array(dp))
    packed = out / "account_tapes.npz.zst"
    packed.write_bytes(zstd.ZstdCompressor(level=3, threads=2).compress(buffer.getvalue()))
    manifest = {
        "schema": "wave5-owner-budget-inputs-v1",
        "variants": variants,
        "days": days,
        "contract_fields": CONTRACT_FIELDS,
        "policy_fields": POLICY_FIELDS,
        "fx": analysis["fx"],
        "guard_stats": stats,
        "sources": analysis["sources"],
        "frozen_tapes_sha256": frozen["npz_sha256"],
        "arrays_sha256": sha256_file(packed),
        "holdout_rows_analysed": 0,
        "order_send_count": 0,
    }
    (out / "inputs.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return manifest


def load_inputs(*, out: Path | None = None) -> tuple[dict, dict]:
    out = OUT if out is None else out
    path = out / "inputs.json"
    if not path.exists():
        prepare(out=out)
    manifest = json.loads(path.read_bytes())
    if any(day >= "2025-01-01" or day < "2018-01-01" for day in manifest["days"]):
        raise ValueError("Development boundary violated")
    if manifest["sources"] != build_analysis()["sources"]:
        raise ValueError("Input provenance drift")
    packed = out / "account_tapes.npz.zst"
    if sha256_file(packed) != manifest["arrays_sha256"]:
        raise ValueError("Account tape digest mismatch")
    with np.load(io.BytesIO(zstd.ZstdDecompressor().decompress(packed.read_bytes())), allow_pickle=False) as z:
        arrays = {k: z[k] for k in z.files}
    if not all(np.isfinite(a).all() for a in arrays.values()):
        raise ValueError("Non-finite account inputs")
    return manifest, arrays


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    prepare()
