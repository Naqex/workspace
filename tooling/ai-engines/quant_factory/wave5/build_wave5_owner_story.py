"""Build a standalone Vietnamese summary from the sealed Wave 5 artifacts."""

from __future__ import annotations

import json
import re
import sys
from decimal import Decimal
from pathlib import Path

AI_ENGINES = Path(__file__).resolve().parents[2]
if str(AI_ENGINES) not in sys.path:
    sys.path.insert(0, str(AI_ENGINES))

from quant_core.io_utils import atomic_write_text, canonical_json, sha256_bytes  # noqa: E402

ROOT = AI_ENGINES.parents[1]
RUNTIME = ROOT / ".runtime/offensive5"
MASTER_PATH = RUNTIME / "wave5_master_metrics.json"
DETAIL_PATH = RUNTIME / "pareto/mc_spectrum_all_cases.json"
TEMPLATE_PATH = Path(__file__).with_name("wave5_owner_story.template.html")
OUTPUT_PATH = RUNTIME / "visuals/wave5_owner_story.html"
CONTRACT = "ftmo_standard_100k"
SCHEDULE = "T3_BALANCED_EV"


def one(rows: list[dict], **criteria: object) -> dict:
    matches = [row for row in rows if all(row.get(key) == value for key, value in criteria.items())]
    if len(matches) != 1:
        raise ValueError(f"Expected one published row for {criteria}, found {len(matches)}")
    return matches[0]


def load_story() -> dict:
    master_bytes = MASTER_PATH.read_bytes()
    master = json.loads(master_bytes)
    recorded_sha = master["report_sha256"]
    body = {key: value for key, value in master.items() if key != "report_sha256"}
    if sha256_bytes(canonical_json(body, ensure_ascii=True).encode("ascii")) != recorded_sha:
        raise ValueError("Wave 5 master digest mismatch")
    pinned = one(master["artifact_reconciliation_ledger"]["artifacts"], artifact_id="mc_spectrum_all_cases")
    detail_bytes = DETAIL_PATH.read_bytes()
    if len(detail_bytes) != pinned["bytes"] or sha256_bytes(detail_bytes) != pinned["file_sha256"]:
        raise ValueError("Pinned simulation artifact digest or size mismatch")
    detail = json.loads(detail_bytes)

    safety = master["hard_invariants"]
    zero_fields = ("holdout_rows_analysed", "order_send_count", "spend_vnd")
    if safety["holdout_2025_plus_sealed"] is not True or any(safety[key] != 0 for key in zero_fields):
        raise ValueError("Wave 5 safety evidence is inconsistent")

    single_summary = master["single_ticket_spectrum_summary"]
    single = [
        one(single_summary["all_54_core_cases"], contract_id=CONTRACT, schedule_id=SCHEDULE, friction_mult=level)
        for level in (1, 1.5, 2)
    ]
    baseline = single[0]
    assessment = master["four_tier_inside_out_scorecard"]["tier_1_cfd_prop"]
    if baseline["overall_grade"] != assessment["current_unified_grade"]:
        raise ValueError("Wave 5 single-ticket grade mismatch")
    full = one(detail["tier_a_core_cases"], contract_id=CONTRACT, schedule_id=SCHEDULE, friction_mult=1)
    raw_phases = full["phases"]
    if raw_phases["pass_eval"]["pass_12m_pct"] != baseline["pass_eval_12m_pct"]:
        raise ValueError("Single-ticket pass rate drift")
    funded = raw_phases["funded_12m"]
    if funded["blowup_12m_pct"] != baseline["fn12_blowup_pct"] or not funded["funded_entered_count"]:
        raise ValueError("Funded baseline mismatch")
    pending = round(100 * funded["funded_censored_12m_count"] / funded["funded_entered_count"], 2)
    failed = funded["blowup_12m_pct"]
    phases = [
        [baseline[f"p1_{outcome}_12m_pct"] for outcome in ("pass", "fail", "pending")],
        [baseline[f"p2_{outcome}_12m_pct"] for outcome in ("pass", "fail", "pending")],
        [baseline[f"{outcome}_eval_12m_pct"] for outcome in ("pass", "fail", "pending")],
        [round(100 - failed - pending, 2), failed, pending],
    ]
    if any(sum(Decimal(str(value)) for value in phase) != 100 for phase in phases):
        raise ValueError("Pass/fail/pending no longer add to 100 percent")

    fleet_summary = master["fleet_9bankroll_summary"]
    bankrolls = fleet_summary["bankroll_tiers_m_vnd"]
    if len(bankrolls) != 9 or bankrolls != sorted(set(bankrolls)) or (bankrolls[0], bankrolls[-1]) != (10, 500):
        raise ValueError("Expected the nine published capital levels")
    representatives = fleet_summary["representative_pareto_by_tier_bankroll"]
    fleet = [
        [one(representatives, bankroll_m_vnd=bank, schedule_id=SCHEDULE, friction_mult=level) for level in (1, 1.5)]
        for bank in bankrolls
    ]
    risk = [
        one(fleet_summary["intraday_trade_dd_audit"], contract_id=CONTRACT, schedule_id=schedule)
        for schedule in ("T4_TURBO_FAST", "T5_MAX_THROTTLE_YOLO")
    ]
    oof_rows = single_summary["all_36_oof_ml_cases"]
    oof = [
        one(oof_rows, contract_id=CONTRACT, schedule_id=SCHEDULE, friction_mult=level, cohort=cohort)
        for level in (1, 1.5)
        for cohort in ("PORT_7E_OOF_CONTROL", "V105_ML_FILTER", "V105_ML_ASYMFLOOR")
    ]
    gaps = assessment["concrete_gap_to_top_1_pct"]
    return {
        "fx": fleet_summary["usd_vnd_rate"],
        "cutoff": safety["holdout_cutoff_date"],
        "grade": assessment["current_unified_grade"],
        "invested_vnd": safety["spend_vnd"],
        "capital_usd": full["capital_usd"],
        "paths": detail["simulation_settings"]["n_paths"],
        "single": single,
        "phases": phases,
        "fleet": fleet,
        "risk": risk,
        "oof": oof,
        "arena": master["alpha_factory_closed_loop_summary"]["m1_alpha_arena_w5_g07_g09"],
        "ml": master["alpha_factory_closed_loop_summary"]["ml_v105_arena_w5_g11"]["verdict"],
        "goal_days": int(re.search(r"duoi (\d+) ngay", gaps[0])[1]),
        "goal_loss_pct": int(re.search(r"duoi (\d+)%", gaps[1])[1]),
        "audit": {
            "artifacts": master["reconciled_artifact_count"],
            "self_hashes": master["self_hash_verified_count"],
            "cross_links": master["cross_artifact_sha256_links_verified"],
            "file_sha256": sha256_bytes(master_bytes),
            "report_sha256": recorded_sha,
            "simulation_sha256": pinned["file_sha256"],
        },
    }


def main() -> None:
    template = TEMPLATE_PATH.read_text(encoding="utf-8")
    marker = "__WAVE5_STORY_DATA__"
    if template.count(marker) != 1:
        raise ValueError("Expected one embedded data marker in the Wave 5 story template")
    data = json.dumps(load_story(), ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    atomic_write_text(OUTPUT_PATH, template.replace(marker, data.replace("<", "\\u003c")))
    print(OUTPUT_PATH)


if __name__ == "__main__":
    main()
