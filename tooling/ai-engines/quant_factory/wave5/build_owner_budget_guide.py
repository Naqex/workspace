"""Present the completed wallet comparison as a Vietnamese beginner decision guide."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from quant_core.io_utils import atomic_write_text

from quant_factory.wave5.owner_budget_inputs import OUT, RUNTIME


def write_report(results: dict) -> None:
    labels = {
        "T2_SAFE_C00": "Thận trọng",
        "T3_BALANCED_EV": "Cân bằng v1.03",
        "BELLMAN_DP_6TIER": "Tự giảm rủi ro",
        "C10_NEWS_ON": "C10 giữ quỹ 1,25x",
    }
    fx = results["fx"]

    def money(value):
        return f"{value * fx:,.0f} VND / {value:,.2f} USD"

    lines = [
        "# Ngân sách, gói thi và cách mở rộng — phép so sánh mới",
        "",
        "Dữ liệu đã nghiên cứu 2018–2024; không phải xác nhận thu nhập tương lai.",
        "Báo cáo học bằng mô phỏng, không phải chỉ dẫn mua vé. FTMO yêu cầu từ 18 tuổi và đủ điều kiện đăng ký.",
        "Giá VN lưu 26/11/2026, thanh toán +2,5%, tỷ giá 25.765,94 VND/USD.",
        "Sale chỉ cho vé thực mua ngày đầu. Mọi vé mua sau đó là giá thường; hoàn đúng phí gốc đã trả.",
        "Mọi tài khoản cùng dùng một đường thị trường. Tín hiệu không đổi; không đọc giá 2025+.",
        "",
        "Quy tắc cân bằng: giữ ít nhất 90% mức lãi trung vị ba năm cao nhất trong các finalist, "
        "rồi chọn tỷ lệ chưa có lãi hai năm thấp nhất. Đây là giả định so sánh của báo cáo.",
        "",
        f"Protocol SHA256: {results['protocol_sha256']}",
    ]
    for sale in (False, True):
        lines += [
            "",
            "## " + ("Black Friday ngày đầu" if sale else "Giá thường"),
            "",
            "| Vốn ban đầu | Vé bắt đầu | Phí ngày đầu | Giữ lại | Lãi giữa 3 năm | Chưa lãi 2 năm | "
            "Lãi giữa khi phí khớp tăng 50% | Chưa lãi khi phí tăng | Lãi giữa/vốn |",
            "|---|---|---|---|---|---:|---|---:|---:|",
        ]
        for group in results["groups"]:
            if group["sale"] != sale or group["friction"] != 1:
                continue
            row = next(r for r in group["rows"] if r["id"] == group["preferred"])
            stress_group = next(
                g
                for g in results["groups"]
                if g["budget"] == group["budget"] and g["sale"] == sale and g["friction"] == 1.5
            )
            stress = next(r for r in stress_group["rows"] if r["id"] == row["id"])
            basket = " + ".join(
                f"{results['variants'][v]['capital_usd'] // 1000}K ({labels[results['variants'][v]['schedule']]})"
                for v in row["initial_variants"]
            )
            lines.append(
                f"| {money(group['budget'] * 1e6 / fx)} | {basket or 'Giữ tiền'} | "
                f"{money(row['initial_fees'])} | {money(row['initial_cash'])} | {money(row['median36'])} | "
                f"{row['loss24']:.2f}% | {money(stress['median36'])} | {stress['loss24']:.2f}% | "
                f"{row['median36'] / (group['budget'] * 1e6 / fx):.3f}x |"
            )
    lines += [
        "",
        "## Phạm vi và giới hạn",
        "",
        f"- {sum(g['screened'] for g in results['groups']):,} ô cấu hình "
        "có ngân sách/bảng giá/chi phí riêng được sàng lọc.",
        f"- {sum(g['confirmed'] for g in results['groups']):,} finalist/control được xác nhận; mỗi ô 10.000 đường.",
        "- Phương án gồm một hoặc hai biến thể gói/risk, lặp lại khi mua thêm; không phải mọi danh mục tùy ý.",
        "- Lọc 128 đường, kiểm lại 1.024 đường, xác nhận 10.000 đường bằng các seed khác nhau; "
        "vẫn cùng nguồn giá đã nghiên cứu.",
        "- Thời gian chưa rút được bị chặn ở 730 ngày; không phải thời gian chờ thực chắc chắn.",
        "- Thiếu tiền mua vé kế tiếp không đồng nghĩa mất trắng; "
        "số vốn danh nghĩa quỹ cấp không tính vào tài sản owner.",
        "- So với bảng cũ: rổ gói lặp cố định, tối đa hai vé thi, "
        "dừng vĩnh viễn tại ngưỡng nội bộ, rút 60% hoặc 20% tiền nhận.",
        "- Còn cổng quan sát thực địa; bảng này không cho phép tự động mua vé hoặc giao dịch.",
        "- Giới hạn 12 tài khoản hoạt động là giới hạn mô hình; có thể hạn chế phương án dùng nhiều gói nhỏ.",
        "- Mốc 84 ngày giao dịch thay cho bốn tháng; sizing sau tăng quy mô còn giả định tuyến tính.",
        "- Chưa trừ thuế, điện, máy chủ. Giá checkout, giới hạn lượt sale "
        "và khả năng thực thi tài khoản lớn còn chưa đo.",
        "",
    ]
    atomic_write_text(OUT / "REPORT.md", "\n".join(lines))


def build() -> Path:
    results = json.loads((OUT / "results.json").read_bytes())
    if not results["complete"] or not results.get("cross_cost_verified") or len(results["groups"]) != 36:
        raise ValueError("Incomplete budget comparison")
    protocol = json.dumps(results["protocol"], ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    if hashlib.sha256(protocol.encode()).hexdigest() != results["protocol_sha256"]:
        raise ValueError("Protocol digest mismatch")
    for group in results["groups"]:
        if not group["rows"] or any(row["paths"] != 10000 or row["max_cash_error"] > 1e-6 for row in group["rows"]):
            raise ValueError("Unverified finalist")
        if not any(row["id"] == group["preferred"] for row in group["rows"]):
            raise ValueError("Missing preferred finalist")
    if results["holdout_rows_analysed"] != 0 or results["order_send_count"] != 0:
        raise ValueError("Safety scope drift")
    shadow = json.loads((RUNTIME.parent / "offensive4/ai/prospective_shadow_ledger.json").read_bytes())
    summary = shadow.get("summary", {})
    results["readiness"] = {
        "verified": summary.get("verified") is True,
        "days": summary.get("distinct_session_dates"),
        "required_days": shadow.get("min_evaluation_days"),
        "ready": summary.get("ready_for_prospective_oos_audit") is True,
    }
    template = Path(__file__).with_name("owner_budget_guide.template.html").read_text(encoding="utf-8")
    payload = json.dumps(results, ensure_ascii=False, separators=(",", ":"), allow_nan=False).replace("<", "\\u003c")
    target = RUNTIME / "visuals/wave5_packages_and_risk.html"
    atomic_write_text(target, template.replace("__BUDGET_DATA__", payload))
    write_report(results)
    return target


if __name__ == "__main__":
    print(build())
