"""Present the completed wallet comparison as a Vietnamese beginner decision guide."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path

from quant_core.io_utils import atomic_write_text, sha256_file

from quant_factory.wave5.owner_budget_inputs import OUT, RUNTIME


def load_ticket_histories(results: dict, *, out: Path) -> dict | None:
    path = RUNTIME / "owner-budget-sequences/results.json"
    if not path.exists():
        return None
    history = json.loads(path.read_bytes())
    if not history.get("complete"):
        return None
    protocol = history["protocol"]
    if protocol["source_results_sha256"] != sha256_file(out / "results.json"):
        raise ValueError("Ticket history/result version mismatch")
    encoded = json.dumps(protocol, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    if hashlib.sha256(encoded.encode()).hexdigest() != history["protocol_sha256"]:
        raise ValueError("Ticket history protocol drift")
    if history["holdout_rows_analysed"] or history["order_send_count"]:
        raise ValueError("Ticket history scope drift")
    for name, digest in protocol["observer_source_sha256"].items():
        if sha256_file(Path(__file__).with_name(name)) != digest:
            raise ValueError("Ticket observer source drift")
    expected = {(g["budget"], g["sale"], g["friction"], row["id"]): row for g in results["groups"] for row in g["rows"]}
    found = {}
    for gi, group in enumerate(history["groups"]):
        if group["monetary_parity"] != "EXACT_ALL18":
            raise ValueError("Ticket monetary parity missing")
        if sha256_file(path.parent / "raw" / group["history_file"]) != group["history_sha256"]:
            raise ValueError("Ticket history archive drift")
        for ri, row in enumerate(group["rows"]):
            key = group["budget"], group["sale"], group["friction"], row["id"]
            if key not in expected or key in found or row["paths"] != 10000:
                raise ValueError("Ticket history census drift")
            if sum(p["count"] for p in row["patterns"]) != row["paths"]:
                raise ValueError("Ticket pattern partition mismatch")
            means = row["ticket_means"]
            if any(not math.isfinite(v) or v < 0 for v in means.values()):
                raise ValueError("Invalid ticket count")
            if abs(means["bought"] - sum(means[x] for x in ("passed", "failed", "pending"))) > 1e-9:
                raise ValueError("Ticket status partition mismatch")
            if abs(means["bought"] - expected[key]["mean_tickets"]) > 1e-9:
                raise ValueError("Ticket count differs from original")
            if any(not math.isfinite(v) or not 0 <= v <= 100 for v in row["owner_pct"].values()):
                raise ValueError("Invalid owner history percentage")
            for p in row["patterns"]:
                if p["count"] < 0 or abs(p["pct"] - p["count"] * 100 / row["paths"]) > 1e-9:
                    raise ValueError("Invalid pattern percentage")
            found[key] = {
                **row,
                "json_pointer": f"/groups/{gi}/rows/{ri}",
                "raw_archive": str((path.parent / "raw" / group["history_file"]).resolve()),
                "raw_sha256": group["history_sha256"],
            }
    if found.keys() != expected.keys():
        raise ValueError("Incomplete ticket history census")
    return {f"{b:g}:{str(s).lower()}:{f:g}:{ident}": row for (b, s, f, ident), row in found.items()}


def write_index(results: dict, *, out: Path) -> None:
    """Index existing results and raw archive members without copying their metrics."""
    records, archives = {}, []
    for gi, group in enumerate(results["groups"]):
        archive = out / "confirmed" / group["path_file"]
        if sha256_file(archive) != group["path_sha256"]:
            raise ValueError("Indexed path archive digest mismatch")
        archives.append({"path": str(archive.resolve()), "sha256": group["path_sha256"]})
        for ri, row in enumerate(group["rows"]):
            key = f"{group['budget']:g}:{str(group['sale']).lower()}:{group['friction']:g}:{row['id']}"
            if key in records:
                raise ValueError("Duplicate indexed case")
            variants = [results["variants"][v] for v in row["plan"]]
            records[key] = {
                "budget_m_vnd": group["budget"],
                "sale": group["sale"],
                "friction": group["friction"],
                "row_id": row["id"],
                "json_pointer": f"/groups/{gi}/rows/{ri}",
                "profiles": [v["schedule"] for v in variants],
                "packages_usd": [v["capital_usd"] for v in variants],
                "opening": row["opening"],
                "reinvest": row["reinvest"],
                "reserve": row["reserve"],
                "research_only": row.get("research_only", False),
                "raw_archive": str(archive.resolve()),
                "raw_member": row["id"],
            }
            history = (results.get("ticket_histories") or {}).get(key)
            if history:
                records[key]["ticket_history"] = {
                    "results_path": str((RUNTIME / "owner-budget-sequences/results.json").resolve()),
                    "json_pointer": history["json_pointer"],
                    "raw_archive": history["raw_archive"],
                    "raw_sha256": history["raw_sha256"],
                    "raw_member": row["id"],
                }
    sources = [
        out / name for name in ("results.json", "protocol.json", "inputs.json", "account_tapes.npz.zst", "REPORT.md")
    ]
    sources += [
        RUNTIME / "wave5_master_metrics.json",
        RUNTIME / "pareto/mc_spectrum_all_cases.json",
        RUNTIME / "pareto/mc_spectrum_summary.json",
        RUNTIME.parent / "offensive4/ai/prospective_shadow_ledger.json",
    ]
    if results.get("ticket_histories"):
        sources += [
            RUNTIME / "owner-budget-sequences/results.json",
            RUNTIME / "owner-budget-sequences/protocol.json",
            RUNTIME / "owner-budget-sequences/validation.json",
            RUNTIME / "owner-budget-sequences/ui-validation.json",
            RUNTIME / "owner-budget-sequences/verifier/adversarial-receipt.json",
        ]
    sources += [
        out / "validation.json",
        out / "playwright.json",
        out / "verifier/adversarial-receipt.json",
        out / "PROFILE-GUIDANCE.md",
    ]
    sources = [p for p in sources if p.exists()]
    example = "10:false:1:30:o1:i0.8:r0"
    if example not in records:
        example = next(iter(records))
    document = {
        "schema": "owner-budget-data-index-v1",
        "results_path": str((out / "results.json").resolve()),
        "results_sha256": sha256_file(out / "results.json"),
        "case_count": len(records),
        "group_count": len(results["groups"]),
        "holdout_rows_analysed": results["holdout_rows_analysed"],
        "order_send_count": results["order_send_count"],
        "sources": [{"path": str(p.resolve()), "sha256": sha256_file(p)} for p in sources],
        "archives": archives,
        "cases": records,
    }
    atomic_write_text(out / "index.json", json.dumps(document, ensure_ascii=False, indent=2) + "\n")
    lines = [
        "# Mục lục dữ liệu bảng ngân sách, gói thi và mức rủi ro",
        "",
        f"{len(records):,} trường hợp / {len(results['groups'])} nhóm. "
        "Dùng dữ liệu đã nghiên cứu đến hết 2024; không đọc giá Holdout 2025+.",
        "",
        "- [Trang để xem và lọc](../visuals/wave5_packages_and_risk.html#rankings)",
        "- [Báo cáo và đối chứng 10K sale](REPORT.md)",
        "- [Số liệu nguồn duy nhất](results.json): không ghép với bảng 972 trường hợp cũ.",
        "- [Chỉ mục máy đọc](index.json): lọc theo ngân sách, sale, chi phí, gói, profile và cách mở vé. "
        "Mỗi trường hợp dẫn tới JSON Pointer và đúng member trong archive nén; không nhân bản lợi nhuận.",
        "- [Quy tắc mô phỏng](protocol.json) và [nguồn đầu vào](inputs.json)",
        "- [Kiểm tra lần tính kết quả](validation.json), [kiểm tra trình duyệt lần tính](playwright.json), "
        "[kiểm toán độc lập](verifier/adversarial-receipt.json)",
        "- [Nguồn Wave 5 gốc](../wave5_master_metrics.json) và "
        "[kiểm tra lỗ trong ngày T4/T5](../pareto/mc_spectrum_summary.json): trường intraday_trade_dd_audit.",
        "",
        "## Tra một dòng",
        "",
        "Khóa: ngân_sách_triệu_VND:sale_true_false:hệ_số_chi_phí:row_id. "
        f"Ví dụ một khóa có thật trong bộ này: {example}.",
        "Đọc json_pointer trong results.json; raw_archive + raw_member dẫn tới 10.000 đường thô. "
        "SHA256 trong chỉ mục dùng để kiểm tệp nguồn còn đúng phiên bản.",
        "",
        "## Đọc thứ hạng",
        "",
        "- Lời tuyệt đối: median36 giảm dần, hoặc mean36 giảm dần nếu muốn bình quân. "
        "Trung vị ít bị một số kết quả rất lớn kéo lên hơn bình quân.",
        "- Hiệu quả vốn: median36 / toàn bộ ngân sách ban đầu, gồm tiền dự phòng; giảm dần.",
        "- Rủi ro hòa/lỗ: loss24 tăng dần; mốc rút đầu: payout_capped_days tăng dần.",
        "- Hạng toàn bộ dùng mọi trường hợp; hạng cùng nhóm dùng cùng ngân sách, bảng giá, chi phí. "
        "Đồng điểm được đồng hạng kiểu 1, 1, 3. Lọc chỉ ẩn dòng; không tính lại hạng.",
        "- T4/T5 và kế hoạch trộn có chúng chỉ nghiên cứu. Hạng cao không phải chứng nhận vận hành.",
        "",
        "## Cập nhật",
        "",
        "Chạy lại module quant_factory.wave5.build_owner_budget_guide --speeds bằng Python của repo "
        "với PYTHONPATH=tooling/ai-engines. Lệnh chỉ dựng trang/báo cáo/chỉ mục từ kết quả đã có; "
        "không chạy lại chiến lược hay mở dữ liệu giá mới.",
        "",
    ]
    if (out / "PROFILE-GUIDANCE.md").exists():
        lines += [
            "## Cách chọn để kiểm chứng tiếp",
            "",
            "[Giải thích thứ hạng, bằng chứng rủi ro T4 và đối chứng 10K sale](PROFILE-GUIDANCE.md).",
            "",
        ]
    if results.get("ticket_histories"):
        lines += [
            "## Chuỗi vé đậu/rớt",
            "",
            "[Thống kê chuỗi](../owner-budget-sequences/results.json) và "
            "[quy tắc ghi nhận](../owner-budget-sequences/protocol.json). "
            "Mỗi case trong index.json có ticket_history trỏ tới đúng dòng và archive gốc. "
            "Vé xếp theo thứ tự mua; vé chưa xong không tính là rớt. "
            "Các nhóm ba vé đầu là phân rã kết quả cuối36tháng, không phải tín hiệu dự báo.",
            "",
            "[Kiểm tra lần bổ sung chuỗi](../owner-budget-sequences/validation.json) · "
            "[QA chuỗi trên trình duyệt](../owner-budget-sequences/ui-validation.json) · "
            "[Kiểm toán độc lập chuỗi](../owner-budget-sequences/verifier/adversarial-receipt.json).",
            "",
        ]
    atomic_write_text(out / "INDEX.md", "\n".join(lines))


def write_report(results: dict, *, out: Path | None = None) -> None:
    out = OUT if out is None else out
    labels = {
        "T2_SAFE_C00": "Thận trọng",
        "T3_BALANCED_EV": "Cân bằng v1.03",
        "BELLMAN_DP_6TIER": "Tự giảm rủi ro",
        "C10_NEWS_ON": "C10 giữ quỹ 1,25x",
        "C00": "Cơ sở C00",
        "T1_ULTRA_SAFE": "Rất thận trọng",
        "T4_TURBO_FAST": "Tăng tốc mạnh T4 (chỉ nghiên cứu)",
        "T5_MAX_THROTTLE_YOLO": "Rất liều T5 (chỉ nghiên cứu)",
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
    if "research_only" in results["protocol"]:
        lines += [
            "## Bổ sung đủ mức tốc độ",
            "",
            "- Giữ mọi finalist cũ; thêm mức C00, T1, T4, T5 với cấu hình đã khóa.",
            "- Có đối chứng cùng gói, cùng cách thi, cùng tỷ lệ tái đầu tư để tránh so lệch điều kiện.",
            "- Mọi kế hoạch chứa T4/T5 chỉ nghiên cứu; không được chọn làm preferred.",
            "- Giữ rổ trộn cũ; rổ mới giới hạn cùng tốc độ/trộn gói hoặc cùng cỡ gói/trộn tốc độ.",
            "- Mở rộng hạng thay đổi mẫu đối chiếu; từ phiên bản này các bộ lọc vẫn giữ nguyên hạng.",
            "",
        ]
        lines += [
            "## Đối chứng 10K sale — chỉ một vé đang thi",
            "",
            "Ngân sách 10 triệu VND; tái đầu tư 40%, không giữ riêng lượt dự phòng. "
            "Có thể thi lại và giữ quỹ đã đậu rồi thi tiếp; không phải chỉ một vé suốt ba năm.",
            "",
            "| Hạng theo lãi giữa trong 8 mức | Mức tốc độ | Lãi giữa 3 năm | Hòa/lỗ 2 năm | "
            "Lãi giữa khi phí tăng 50% | Hòa/lỗ khi phí tăng | Giới hạn |",
            "|---:|---|---|---:|---|---:|---|",
        ]
        normal = next(g for g in results["groups"] if g["budget"] == 10 and g["sale"] and g["friction"] == 1)
        stress = next(g for g in results["groups"] if g["budget"] == 10 and g["sale"] and g["friction"] == 1.5)
        matched = [
            r
            for r in normal["rows"]
            if len(r["plan"]) == 1
            and r["opening"] == 0
            and r["reinvest"] == 0.4
            and not r["reserve"]
            and results["variants"][r["plan"][0]]["capital_usd"] == 10000
        ]
        for rank, row in enumerate(sorted(matched, key=lambda r: -r["median36"]), 1):
            other = next(r for r in stress["rows"] if r["id"] == row["id"])
            sid = results["variants"][row["plan"][0]]["schedule"]
            status = "Chỉ nghiên cứu" if row["research_only"] else "Tham chiếu; chưa xác minh vận hành"
            lines.append(
                f"| {rank} | {labels[sid]} | {money(row['median36'])} | {row['loss24']:.2f}% | "
                f"{money(other['median36'])} | {other['loss24']:.2f}% | {status} |"
            )
        lines.append("")
    if results.get("ticket_histories"):
        lines += [
            "## Lịch sử thi tiếp và thi lại",
            "",
            "Các trường hợp đã được chạy lại đúng đường thị trường cũ chỉ để ghi nhận từng vé; "
            "cả18 cột số liệu gốc khớp tuyệt đối. Không đổi tín hiệu/risk, không chạy optimizer mới.",
            "Vé xếp theo thứ tự mua, không phải thứ tự kết thúc. Vé đang thi cuối kỳ là chưa có kết quả, "
            "không tính là rớt. Vé từng đậu rồi mất quỹ vẫn là vé đã đậu; mất quỹ tính riêng.",
            "[Nguồn thống kê](../owner-budget-sequences/results.json) · "
            "[Protocol](../owner-budget-sequences/protocol.json). "
            "Bấm Xem chuỗi trên trang để lọc kết quả từng vé trong ba vé mua đầu tiên.",
            "",
        ]
    atomic_write_text(out / "REPORT.md", "\n".join(lines))


def build(*, source: Path | None = None) -> Path:
    out = OUT if source is None else source
    results = json.loads((out / "results.json").read_bytes())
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
    if results["schema"] == "owner-budget-results-v2-eight-speeds":
        for name, digest in results["source_sha256"].items():
            if sha256_file(Path(__file__).with_name(name)) != digest:
                raise ValueError("Speed comparison source binding drift")
        for group in results["groups"]:
            for row in group["rows"]:
                research = any(
                    results["variants"][v]["schedule"] in ("T4_TURBO_FAST", "T5_MAX_THROTTLE_YOLO") for v in row["plan"]
                )
                if row.get("research_only") is not research or research and row["id"] == group["preferred"]:
                    raise ValueError("Research-only comparison gate violated")
    raw = json.loads((RUNTIME / "pareto/mc_spectrum_all_cases.json").read_bytes())
    results["risk_profiles"] = {
        sid: {
            "p1": raw["schedules"][sid]["p1_mult"],
            "p2": raw["schedules"][sid]["p2_mult"],
            "funded": raw["schedules"][sid]["funded_mult"],
            "research_only": sid in ("T4_TURBO_FAST", "T5_MAX_THROTTLE_YOLO"),
        }
        for sid in results["protocol"]["schedules"]
    }
    results["ranked_count"] = sum(len(g["rows"]) for g in results["groups"])
    results["screened_count"] = sum(g["screened"] for g in results["groups"])
    results["data_index_href"] = "../" + out.name + "/INDEX.md"
    results["ticket_histories"] = load_ticket_histories(results, out=out)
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
    write_report(results, out=out)
    write_index(results, out=out)
    return target


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--speeds", action="store_true", help="Use the completed eight-speed comparison")
    args = parser.parse_args()
    expanded = RUNTIME / "owner-budget-speeds"
    completed = False
    if (expanded / "results.json").exists():
        latest = json.loads((expanded / "results.json").read_bytes())
        completed = latest.get("complete") is True and latest.get("cross_cost_verified") is True
    print(build(source=expanded if args.speeds or completed else None))
