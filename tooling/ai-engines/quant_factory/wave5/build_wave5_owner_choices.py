"""Rank published Wave 5 outcomes and bounded fee scenarios without rerunning signals."""

from __future__ import annotations

import itertools
import json
import sys
from datetime import UTC, datetime
from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP, Decimal
from pathlib import Path

AI_ENGINES = Path(__file__).resolve().parents[2]
if str(AI_ENGINES) not in sys.path:
    sys.path.insert(0, str(AI_ENGINES))

from quant_core.io_utils import atomic_write_text, sha256_bytes, sha256_file  # noqa: E402

from quant_factory.wave5.build_wave5_owner_story import load_story, one  # noqa: E402

ROOT = AI_ENGINES.parents[1]
RUNTIME = ROOT / ".runtime/offensive5"
OUTPUT = RUNTIME / "owner-choices"
TEMPLATE = Path(__file__).with_name("wave5_owner_choices.template.html")
LABELS = {
    "T1_ULTRA_SAFE": "Rất thận trọng",
    "T2_SAFE_C00": "Thận trọng",
    "T3_BALANCED_EV": "Cân bằng v1.03",
    "T4_TURBO_FAST": "Tăng rủi ro mạnh",
    "T5_MAX_THROTTLE_YOLO": "Rủi ro rất cao",
    "C00": "Thi theo mức rủi ro cơ sở",
    "C10_NEWS_ON": "Giữ quỹ với rủi ro tăng 25%",
    "BELLMAN_DP_6TIER": "Tự hạ rủi ro theo tình trạng vốn",
}
MODES = {
    "CONSERVATIVE_1_TICKET": "Một vé thi tại một thời điểm",
    "GATED_STAGGER": "Mở các vé lệch nhau",
    "AGGRESSIVE_PARALLEL": "Mở nhiều vé cùng lúc",
}
ALLOCATION = {
    "P1_RECOUP_FIRST": "Ưu tiên thu hồi tiền",
    "P2_BALANCED_40_40_20": "Chia tiền cân bằng",
    "P3_SCALE_80_20": "Ưu tiên tăng quy mô",
}


def rounded(value: float | Decimal, digits: int = 2) -> float:
    return float(Decimal(str(value)).quantize(Decimal(1).scaleb(-digits), rounding=ROUND_HALF_UP))


def build_analysis() -> dict:
    story = load_story()
    master_path = RUNTIME / "wave5_master_metrics.json"
    all_path = RUNTIME / "pareto/mc_spectrum_all_cases.json"
    catalog_path = AI_ENGINES / "configs/ssot/firms_catalog.json"
    master = json.loads(master_path.read_bytes())
    raw = json.loads(all_path.read_bytes())
    catalog_bytes = catalog_path.read_bytes().replace(b"\r\n", b"\n")
    catalog_pin = master["hard_invariants"]["immutables_lf_verified"][
        "tooling/ai-engines/configs/ssot/firms_catalog.json"
    ]
    if sha256_bytes(catalog_bytes) != catalog_pin["lf_sha256"]:
        raise ValueError("Frozen firms catalog digest mismatch")
    catalog = json.loads(catalog_bytes)
    fx = Decimal(str(story["fx"]))
    packages = []
    for capacity in (10000, 25000, 50000, 100000, 200000):
        contract = catalog["contracts"][f"ftmo_standard_{capacity // 1000}k"]
        prices = {}
        for name, field in (("regular", "fee_orig_usd"), ("sale", "fee_promo_usd")):
            base = Decimal(str(contract[field]))
            card = Decimal(str(contract["card_fx_fee_frac"]))
            if not base.is_finite() or base <= 0 or not card.is_finite() or card < 0:
                raise ValueError("Invalid published fee")
            total = base * (1 + card)
            prices[name] = {
                "base_usd": float(base),
                "total_usd": rounded(total),
                "total_vnd": rounded(total * fx, 0),
                "exact_total_usd": str(total),
                "cost_per_100k_usd": rounded(total * 100000 / capacity),
                "cost_per_100k_vnd": rounded(total * 100000 / capacity * fx, 0),
            }
        packages.append(
            {
                "id": contract["contract_id"],
                "capital_usd": capacity,
                "prices": prices,
                "verified_utc": contract["verified_utc"],
            }
        )

    singles = []
    for row in raw["tier_a_core_cases"]:
        if row["schedule_id"] == "V103_SPRINT":
            continue
        fn = row["phases"]["funded_12m"]
        contract = catalog["contracts"][row["contract_id"]]
        delta = contract["fee_orig_usd"] - contract["fee_promo_usd"]
        card = contract["card_fx_fee_frac"]
        # A reduced fee saves day-0 outlay and reduces any later fee refund.
        # Discounted refund probability by 24 months is bounded by payout reach over 36 months.
        # Include the half-cent uncertainty in the published, rounded baseline expectation.
        low = fn["ev_npv_24m_usd"] - 0.005 + delta * (1 + card - fn["pay1_reached_pct"] / 100 - 0.00005)
        high = fn["ev_npv_24m_usd"] + 0.005 + delta * (1 + card)
        promo_total = contract["fee_promo_usd"] * (1 + card)
        singles.append(
            {
                "id": row["record_id"],
                "schedule": row["schedule_id"],
                "label": LABELS[row["schedule_id"]],
                "capital_usd": row["capital_usd"],
                "cost_mult": row["friction_mult"],
                "ev_usd": fn["ev_npv_24m_usd"],
                "ev_vnd": fn["ev_npv_24m_vnd"],
                "fee_usd": fn["effective_fee_usd"],
                "ev_per_fee": fn["ev_per_fee_npv24"],
                "sale_ev_usd_low": float(Decimal(str(low)).quantize(Decimal("0.01"), rounding=ROUND_FLOOR)),
                "sale_ev_usd_high": float(Decimal(str(high)).quantize(Decimal("0.01"), rounding=ROUND_CEILING)),
                "sale_ev_per_fee_low": float(
                    Decimal(str(low / promo_total)).quantize(Decimal("0.001"), rounding=ROUND_FLOOR)
                ),
                "sale_ev_per_fee_high": float(
                    Decimal(str(high / promo_total)).quantize(Decimal("0.001"), rounding=ROUND_CEILING)
                ),
                "pass_pct": row["phases"]["pass_eval"]["pass_12m_pct"],
                "fail_pct": row["phases"]["pass_eval"]["fail_12m_pct"],
                "pending_pct": row["phases"]["pass_eval"]["pending_12m_pct"],
                "payout_paid_days": fn["cond_med_pay1_cal_days"],
                "payout_all_days": fn["uncond_med_pay1_cal_days_cap730"],
                "loss_pct": fn["p_npv24_le_0_pct"],
                "funded_loss_pct": fn["blowup_12m_pct"],
                "research_only": row["schedule_id"] in ("T4_TURBO_FAST", "T5_MAX_THROTTLE_YOLO"),
                "grade": row["scorecard"]["overall_grade"],
            }
        )

    fleets = []
    for row in raw["tier_b_fleet_cases"]:
        fleets.append(
            {
                "id": row["record_id"],
                "schedule": row["schedule_id"],
                "label": LABELS[row["schedule_id"]],
                "budget_m_vnd": row["bankroll_m_vnd"],
                "cost_mult": row["friction_mult"],
                "mode": row["concurrency_mode"],
                "mode_label": MODES[row["concurrency_mode"]],
                "allocation": row["allocation_policy"],
                "allocation_label": ALLOCATION[row["allocation_policy"]],
                "median_usd": row["median_36m_net_usd"],
                "median_vnd": row["median_36m_net_vnd"],
                "mean_usd": row["mean_36m_net_usd"],
                "mean_vnd": row["mean_36m_net_vnd"],
                "p10_usd": row["net_profit_36m_usd"]["p10"],
                "p90_usd": row["net_profit_36m_usd"]["p90"],
                "loss_pct": row["p_net_le_0_24m_pct"],
                "ruin_pct": row["p_bankroll_ruin_pct"],
                "payout_all_days": row["uncond_med_pay1_cal_days_cap730"],
                "pass_pct": row["first_ticket_pass_fail_pending"]["12m"]["pass_pct"],
                "funded_loss_pct": row["funded_12m_blowup"]["blowup_12m_pct"],
                "research_only": row["schedule_id"] in ("T4_TURBO_FAST", "T5_MAX_THROTTLE_YOLO"),
            }
        )

    # Bounded purchase baskets are price/capacity arithmetic. They do not imply simulated payouts.
    baskets = {"regular": [], "sale": []}
    capacities = [package["capital_usd"] for package in packages]
    bounds = [range(min(12, 400000 // capacity) + 1) for capacity in capacities]
    for counts in itertools.product(*bounds):
        tickets = sum(counts)
        capacity = sum(count * value for count, value in zip(counts, capacities, strict=True))
        if not 0 < tickets <= 12 or capacity > 400000:
            continue
        label = " + ".join(
            f"{count} × {value // 1000}K" for count, value in zip(counts, capacities, strict=True) if count
        )
        for price in baskets:
            exact_cost = sum(
                Decimal(package["prices"][price]["exact_total_usd"]) * count
                for package, count in zip(packages, counts, strict=True)
            )
            baskets[price].append(
                {
                    "counts": counts,
                    "label": label,
                    "tickets": tickets,
                    "capital_usd": capacity,
                    "fee_usd": rounded(exact_cost),
                    "fee_vnd": rounded(exact_cost * fx, 0),
                    "exact_fee_usd": str(exact_cost),
                }
            )
    basket_ranks = []
    for budget in master["fleet_9bankroll_summary"]["bankroll_tiers_m_vnd"]:
        for price, candidates in baskets.items():
            available = [row for row in candidates if Decimal(row["exact_fee_usd"]) * fx <= budget * 1000000]
            available.sort(key=lambda row: (-row["capital_usd"], Decimal(row["exact_fee_usd"]), row["tickets"]))
            basket_ranks.append(
                {"budget_m_vnd": budget, "price": price, "candidates": len(available), "top": available[:10]}
            )

    if len(singles) != 48 or len(fleets) != 972:
        raise ValueError("Published ranking census drift")
    for row in singles:
        if round(row["pass_pct"] + row["fail_pct"] + row["pending_pct"], 2) != 100:
            raise ValueError("Single-ticket partition drift")
        if row["sale_ev_usd_low"] > row["sale_ev_usd_high"] or row["sale_ev_usd_low"] < row["ev_usd"]:
            raise ValueError("Fee sensitivity bounds inconsistent")
    one(singles, capital_usd=100000, cost_mult=1, schedule="T3_BALANCED_EV")
    return {
        "generated_utc": datetime.now(UTC).isoformat(),
        "fx": float(fx),
        "pricing_checked_utc": catalog["updated_utc"],
        "packages": packages,
        "singles": singles,
        "fleets": fleets,
        "baskets": basket_ranks,
        "basket_count_per_price": len(baskets["regular"]),
        "scope": {
            "single_published": 54,
            "single_unique": len(singles),
            "fleet_published": len(fleets),
            "single_packages_measured_usd": [10000, 100000],
            "new_strategy_runs": 0,
            "holdout_rows_analysed": 0,
            "order_send_count": 0,
            "spend_vnd": 0,
            "sale_single": "fee-only expected-value bounds with unchanged trading paths",
            "sale_fleet": "not measured",
            "mixed_speed_fleet": "not measured",
            "basket_objective": "largest nominal capital, then lowest fee, then fewer tickets",
            "basket_max_tickets": 12,
            "basket_max_base_capital_usd": 400000,
        },
        "sources": {
            "master_sha256": sha256_file(master_path),
            "simulations_sha256": sha256_file(all_path),
            "catalog_sha256": sha256_file(catalog_path),
            "sale_official_page": "https://ftmo.com/en/",
            "allocation_official_page": "https://ftmo.com/faq/how-many-accounts-can-i-have/",
        },
    }


def main() -> None:
    data = build_analysis()
    OUTPUT.mkdir(parents=True, exist_ok=True)
    atomic_write_text(OUTPUT / "rankings.json", json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n")
    lines = [
        "# Chọn gói thi và mức rủi ro",
        "",
        "Kết quả tính lại từ dữ liệu Đợt 5 tới hết 2024. Giá Việt Nam được lưu ngày 26/11/2026.",
        "Giá dưới đây đã gồm giả định phí thanh toán 2,5%. Chưa xác nhận checkout hiện tại theo từng gói.",
        "",
        "## Phí mua năm cỡ tài khoản",
        "",
        "| Quy mô USD | Giá thường USD | Giá thường VND | Black Friday USD | Black Friday VND |",
        "|---|---:|---:|---:|---:|",
    ]
    for package in data["packages"]:
        regular, sale = (package["prices"][price] for price in ("regular", "sale"))
        lines.append(
            f"| {package['capital_usd']:,.0f} | {regular['total_usd']:,.2f} | {regular['total_vnd']:,.0f} | "
            f"{sale['total_usd']:,.2f} | {sale['total_vnd']:,.0f} |"
        )
    lines.extend(
        [
            "",
            "100K và 200K ngang nhau về phí trên quy mô. 10K có phí mua thấp nhất.",
            "Đợt 5 mới đo lợi nhuận đơn vé trực tiếp ở 10K và 100K.",
            "",
            "## Một vé 100K, chi phí cơ sở",
            "",
            "Xếp theo lãi kỳ vọng hai năm, là giá trị tiền nhận đã chiết khấu và trừ phí.",
            "",
            "| Hạng | Cách đặt rủi ro | Lãi kỳ vọng giá thường VND / USD | Khoảng giá sale VND / USD | "
            "Rút đầu mọi vé, ngày | Hòa/lỗ 2 năm % | Mất quỹ năm đầu % |",
            "|---|---|---:|---:|---:|---:|---:|",
        ]
    )
    singles = sorted(
        [row for row in data["singles"] if row["capital_usd"] == 100000 and row["cost_mult"] == 1],
        key=lambda row: -row["ev_usd"],
    )
    for rank, row in enumerate(singles, 1):
        lines.append(
            f"| {rank} | {row['label']} | {row['ev_vnd']:,.0f} VND / {row['ev_usd']:,.2f} USD | "
            f"{row['sale_ev_usd_low'] * data['fx']:,.0f}–{row['sale_ev_usd_high'] * data['fx']:,.0f} VND / "
            f"{row['sale_ev_usd_low']:,.2f}–{row['sale_ev_usd_high']:,.2f} USD | "
            f"{row['payout_all_days']:.1f} | {row['loss_pct']:.2f} | {row['funded_loss_pct']:.2f} |"
        )
    lines.extend(
        [
            "",
            "Khoảng sale giữ nguyên đường giao dịch, tính giảm phí mua, giảm tiền hoàn phí và sai số làm tròn.",
            "Chưa suy ra tỷ lệ hòa/lỗ sau sale. Mô hình đơn vé chưa mua vé thi lại.",
            "Tăng rủi ro mạnh và rủi ro rất cao có cờ chỉ nghiên cứu từ kết quả gốc.",
            "",
            "## Đội quỹ vốn 100 triệu VND, giá thường, chi phí cơ sở",
            "",
            "Xếp theo lãi ròng trung vị sau ba năm. Rủi ro vẫn hiện cạnh thứ hạng.",
            "",
            "| Hạng | Mức rủi ro | Cách mở vé | Chia tiền | Lãi trung vị USD | Lãi trung vị VND | "
            "Hòa/lỗ 2 năm % | Hết vốn 3 năm % |",
            "|---|---|---|---|---:|---:|---:|---:|",
        ]
    )
    fleets = sorted(
        [row for row in data["fleets"] if row["budget_m_vnd"] == 100 and row["cost_mult"] == 1],
        key=lambda row: (-row["median_usd"], row["ruin_pct"]),
    )
    for rank, row in enumerate(fleets[:10], 1):
        lines.append(
            f"| {rank} | {row['label']} | {row['mode_label']} | {row['allocation_label']} | "
            f"{row['median_usd']:,.2f} | {row['median_vnd']:,.0f} | {row['loss_pct']:.2f} | {row['ruin_pct']:.2f} |"
        )
    lines.extend(
        [
            "",
            "## Phạm vi đã tính",
            "",
            "- 54 dòng đơn vé, 48 cấu hình riêng, 48 khoảng phí sale, 972 cấu hình đội quỹ giá thường.",
            f"- {data['basket_count_per_price']} giỏ vé cho mỗi bảng giá, giới hạn 12 vé và tổng quy mô 400K.",
            "- Giỏ vé xếp theo quy mô mua được và phí. Chưa mô phỏng lợi nhuận của từng giỏ.",
            "- Chưa có đường tiền đội quỹ giá sale rồi mua lại theo giá thường, hoặc nhiều mức rủi ro cùng một đội.",
            "- Không cộng các mô phỏng độc lập để giả thành mô phỏng danh mục hỗn hợp.",
            "",
            "Dữ liệu đầy đủ nằm ở rankings.json cạnh báo cáo này.",
            f"Sổ tổng SHA-256 {data['sources']['master_sha256']}",
            f"Mô phỏng SHA-256 {data['sources']['simulations_sha256']}",
            f"Bảng giá SHA-256 {data['sources']['catalog_sha256']}",
            "",
        ]
    )
    atomic_write_text(OUTPUT / "REPORT.md", "\n".join(lines))
    template = TEMPLATE.read_text(encoding="utf-8")
    embedded = json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False).replace("<", "\\u003c")
    for name, kind in (("wave5_packages_and_risk_details.html", "full"), ("wave5_risk_summary.html", "compact")):
        page = template.replace("__REPORT_KIND__", kind).replace("__RANKING_DATA__", embedded)
        target = RUNTIME / "visuals" / name
        atomic_write_text(target, page)
        print(target)


if __name__ == "__main__":
    main()
