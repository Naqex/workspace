"""Report modeled owner cash separately from rewards, refunds and account equity."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
from pathlib import Path

import numpy as np
import zstandard as zstd

NAMES = {
    "single": "Một vé mỗi lần",
    "two_now_one_sale": "Hai vé ngay: một sale + một thường",
    "second_at_p2": "Mở thêm khi vé trước tới vòng 2",
    "second_after_cash": "Mở thêm sau payout đầu",
    "up_to_four": "Tối đa4 vé thi đồng thời",
}


def pocket_income(monthly, month=24):
    if (
        monthly.ndim != 3
        or monthly.shape[1] < month
        or monthly.shape[2] != 4
        or month < 6
        or not np.isfinite(monthly).all()
    ):
        raise ValueError("Expected finite owner monthly cash ledger")
    # column0 already includes every ticket fee and settled reward/refund.
    previous = monthly[:, month - 7, 0] if month > 6 else 0.0
    return (monthly[:, month - 1, 0] - previous) / 6.0


def validate_cash_ledger(v, m, e, paths, loss_limit_vnd, fx):
    if v.shape != (paths, 18) or m.shape != (paths, 24, 4) or e.shape != (paths, 4):
        raise ValueError("Unexpected wallet shape")
    if not all(np.isfinite(a).all() for a in (v, m, e)) or np.max(v[:, 8]) > 1e-7:
        raise ValueError("Non-finite or unconserved owner cash")
    if not np.allclose(v[:, 1], -v[:, 3] + v[:, 4] + v[:, 5], atol=1e-7, rtol=0):
        raise ValueError("Recomputed fees/rewards/refunds do not conserve cash")
    if not np.allclose(m[:, -1, 0], v[:, 1], atol=1e-7, rtol=0):
        raise ValueError("Monthly terminal pocket cash mismatch")
    if not np.allclose(m[:, -1, 2], v[:, 3], atol=1e-7, rtol=0) or not np.allclose(
        m[:, -1, 3], v[:, 2], atol=1e-7, rtol=0
    ):
        raise ValueError("Monthly terminal fee/withdrawal mismatch")
    if (np.diff(m[:, :, 1:], axis=1) < -1e-7).any() or (m[:, :, 1] > m[:, :, 3] + 1e-7).any():
        raise ValueError("Invalid reward/fee/withdrawal accumulation")
    if -np.min(e[:, 0]) * fx > loss_limit_vnd + 1e-3:
        raise ValueError("Owner loss cap violated")


def build(folder):
    folder = Path(folder)
    result = json.loads((folder / "results.json").read_bytes())
    protocol = result["protocol"]
    fx = protocol["fx_scenario_vnd_per_usd"]
    rows = []
    for row in result["rows"]:
        path = folder / row["raw_file"]
        if (
            path.parent.resolve() != folder.resolve()
            or hashlib.sha256(path.read_bytes()).hexdigest() != row["raw_sha256"]
        ):
            raise ValueError("Unbound raw wallet artifact")
        with np.load(io.BytesIO(zstd.ZstdDecompressor().decompress(path.read_bytes())), allow_pickle=False) as data:
            v, m, e = (data[k] for k in ("values", "monthly", "extra"))
        validate_cash_ledger(v, m, e, protocol["paths"], protocol["max_net_pocket_loss_vnd"], fx)
        income = pocket_income(m)
        rows.append(
            {
                **row,
                "median_net_income_last6m_usd": float(np.median(income)),
                "net_monthly_ge3m_pct": float(100 * np.mean(income * fx >= 3e6)),
                "net_monthly_ge5m_pct": float(100 * np.mean(income * fx >= 5e6)),
                "gross_reward_monthly_metric_warning": (
                    "Inherited monthly_ge3m/5m fields exclude ticket fees. "
                    "Use net_monthly fields for owner income."
                ),
            }
        )
    for f in (1.0, 1.5):
        eligible = sorted(
            [r for r in rows if r["risk_view"] == "native_risk" and r["friction"] == f],
            key=lambda r: (-r["24"]["median_net_usd"], r["profile"], r["id"]),
        )
        for rank, row in enumerate(eligible, 1):
            row["model_net_rank"] = rank
    (folder / "owner-metrics.json").write_text(
        json.dumps(
            {
                "status": result["status"],
                "ranking_basis": (
                    "Median24month net settled pocket cash within each cost scenario; not a live recommendation"
                ),
                "income_definition": (
                    "Sixmonth change in owner cash+withdrawn minus initialbankroll; "
                    "fees included, funded equity excluded"
                ),
                "rows": rows,
            },
            indent=2,
        ),
        encoding="utf8",
    )

    def money(usd):
        return f"{usd * fx / 1e6:.2f} triệu VND / {usd:.2f} USD"

    lines = [
        "# Ví thi quỹ 15 triệu — kết quả có điều kiện",
        "",
        "**Chưa đủ cơ sở chốt phương án mua vé hoặc T3 đứng đầu ngoài thực tế.** "
        "Mô phỏng tiền đã giữ mức âm tiền túi tối đa 10 triệu, "
        "nhưng cổng tập lệnh Python–EA còn thiếu đối soát.",
        "",
        f"Mỗi phương án dùng {protocol['paths']} đường chung, 24 tháng, dữ liệu 2018–2024 đã dùng nghiên cứu. "
        "Bootstrap 5 ngày không phải dữ liệu ngoài mẫu mới hoặc xác suất tương lai đã hiệu chỉnh. "
        "Một vé sale ban đầu, những vé còn lại giá thường; tái đầu tư 40% theo quy tắc cũ. "
        f"Tỷ giá kịch bản {fx:,.2f} VND/USD. "
        "Phí vé/tỷ giá là giả định lịch sử đã khóa, chưa xác minh checkout hiện hành.",
        "",
        "**Cách xếp hạng:** theo trung vị lời ròng sau 24 tháng trong từng mức phí. "
        "Đây là hạng mô hình, không gộp thành điểm “tốt nhất” tùy ý. "
        "Tỷ lệ có payout không bảo đảm thu nhập đều.",
        "",
    ]
    for f in (1.0, 1.5):
        lines += [
            f"## Ma sát {'chuẩn' if f == 1.0 else 'stress 1,5 lần'}",
            "",
            "| Hạng mô hình | Cấu hình | Cách mở vé | Trung vị lời ròng 24 tháng | "
            "Mẫu hòa/lỗ | Chưa có payout 24 tháng | Mẫu đạt 3 triệu/tháng ròng sáu tháng cuối |",
            "|---:|---|---|---:|---:|---:|---:|",
        ]
        for row in sorted(
            [r for r in rows if r["risk_view"] == "native_risk" and r["friction"] == f],
            key=lambda r: r["model_net_rank"],
        ):
            lines.append(
                f"|{row['model_net_rank']}|"
                f"{('T3 cân bằng' if row['profile'] == 'T3_BALANCED_EV' else 'C10 đối chứng')}|"
                f"{NAMES[row['id']]}|{money(row['24']['median_net_usd'])}|"
                f"{row['24']['loss_pct']:.1f}%|{row['no_cash_by24_pct']:.1f}%|"
                f"{row['net_monthly_ge3m_pct']:.1f}%|"
            )
        lines.append("")
    lines += [
        "## Giới hạn bắt buộc",
        "",
        "- Các nguồn lệnh/đường giá chưa khớp native hoàn toàn: 2024 pack 426 ứng viên, "
        "native 469 lệnh mỗi cấu hình; sửa riêng risk E1/E2 chưa giải quyết cohort/fill/path.",
        "- Không dùng funded equity để mua vé hoặc bù giới hạn tiền túi. "
        "Kiểm raw luôn bảo đảm mức âm không vượt 10 triệu VND.",
        "- Thu nhập 3–5 triệu/tháng ở bảng dùng **biến động tiền túi sau phí vé**, khác số reward rút về. "
        "Đây là bình quân sáu tháng cuối, không chứng minh tháng nào cũng đạt. "
        "Các trường reward cũ được giữ và gắn cảnh báo trong owner-metrics.json.",
        "- Giá sale/chính sách hoàn phí, ngày cấp tài khoản, độ trễ payout, lịch ngân hàng/thuế "
        "và phí thực thi chưa được chứng nhận cho tương lai; bảng không đủ để quyết định chi tiền.",
        "",
        "Bằng chứng: [protocol](protocol.json), [raw bindings](results.json), "
        "[số liệu chủ sở hữu](owner-metrics.json).",
    ]
    (folder / "REPORT.md").write_text("\n".join(lines) + "\n", encoding="utf8")
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    rows = build(args.folder)
    print(f"RECONCILED {len(rows)} scenario rows")
