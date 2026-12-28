# Bài học giữ lại từ `codex/solo-prop-system` (lưu trữ 29/12/2026)

Nhánh nghiên cứu độc lập `codex/solo-prop-system` (PR #84, 28 commits, chốt tại `0426db2c`) cùng 2 nhánh cũ (`chore/step3-v102ab-merged-and-4m-replay-20261126` và `codex/shadow-ops-30nov`) đã được chọn lọc và dọn dẹp để kho gọn hơn. File này chỉ giữ lại 4 bài học kiểm định thực tế còn dùng được cho các đợt nghiên cứu và đối soát sau này; không dùng file này làm bằng chứng PnL, không mở dữ liệu `2025+`.

## 4 bài học đáng tái sử dụng

1. **Đối chiếu ngang từng trường trước khi tính tiền (`Addendum G1`, commits `ade99c79`, `0426db2c`):**
   - Nhãn `PASS` hoặc hash tự tính lại không đủ chứng minh bộ chạy chính (producer) tạo ra cùng sổ lệnh với bộ đối chiếu độc lập (oracle).
   - Trước khi ghép danh mục hay tính PnL, phải chạy `preview` toàn bộ cơ hội thô (kể cả lệnh bị lọc phí, gắn rõ `COUNTERFACTUAL_ONLY`), rồi so khớp chính xác từng trường: thời điểm biết tín hiệu, giá vào Bid/Ask, thứ tự tick cùng millisecond, và lần chạm SL đầu tiên.
   - Ràng buộc thành phần sổ lệnh chuẩn bị với manifest để chặn lỗ hổng "xóa bớt lệnh khỏi sổ chuẩn bị rồi tính lại hash" (ghi nhận trong `SOLO-THREE-ASSET-VALIDATION-RESULTS-20261118.md`).

2. **Nến H1 đóng gói sẵn có thể lệch tick gốc ở giai đoạn cuối năm (commits `b353293d`, `7dcb8837`):**
   - Trên dữ liệu `GBPUSD` cuối năm 2024 (`1.632` giờ held, `7.287.413` tick), nến H1 Bid/Ask lệch tick gốc ở `13` giờ (`26` sai khác OHLC hai chiều vào `30/12/2024 17–20 UTC` và `31/12/2024 09–17 UTC`), làm ảnh hưởng `ATR/SL` của lệnh giữ qua giao thời.
   - Cách xử lý chuẩn: không xóa ngày xấu và không nới dung sai; khóa lại bản hiệu chỉnh riêng (`v2`) chỉ thay đúng các giờ đã chứng minh bằng tick gốc và giữ nguyên bản gốc `v1` dạng chỉ đọc.

3. **Kiểm cổng chi phí bằng số nguyên và gắn chặt nguồn (commit `9ca78a6f`, `SOLO-THREE-ASSET-VALIDATION-RESULTS-20261118.md`):**
   - Khi kiểm tra biên giới chi phí (ví dụ ngưỡng lọc phí `15%`), nên tính bằng số nguyên để tránh sai số dấu phẩy động ở đúng ranh giới loại/nhận.
   - Khi gặp chênh lệch bất thường (ví dụ mã lỗi nội bộ bị bộ quét secret báo nhầm tại `bc79b9ab`), chỉ thêm đúng dấu vân tay dòng/commit đó vào ignore list, tuyệt đối không tắt cả quy tắc quét.

4. **Giữ nguyên trạng thái "chưa biết" (`unknown`) cho khoảng trống dữ liệu `XAU` (commits `32916e7f`, `e8ecf2ff`):**
   - Khi chạy danh mục nhiều tài sản chung ngân sách, các khoảng trống dữ liệu hoặc giờ bảo trì của vàng (`XAU`) phải được đánh dấu rõ là `unknown` và ghi nhận phạm vi tài khoản bị ảnh hưởng — không tự lấp bằng `0` và không biến lỗi thiếu dữ liệu thành kết luận "chiến lược không có lợi thế".

## Hồ sơ nhánh cũ đã dọn

| Nhánh / PR / Issue | Commit cuối | Lý do đóng & xóa |
|---|---|---|
| `codex/solo-prop-system` / PR #84 (draft) | `0426db2c` (+ WIP 18/11) | 4 bài học ở trên đã chưng cất vào file này; nhánh và worktree cô lập đã dừng sử dụng (WIP đã sao lưu cục bộ ngoài repo). |
| `chore/step3-v102ab-merged-and-4m-replay-20261126` | `c829ed05` | Bản cũ `v1.02-B`; báo cáo `STEP3-V102AB-MERGED-AND-CONTINUOUS-REPLAY-AUDIT-20261126.md` đã có trên `codex/total-offensive-4`, mã nguồn đã lên `v1.03`. |
| `codex/shadow-ops-30nov` | `9c17c140` | Công cụ ghi sổ shadow zero-cost (`prospective_shadow_ops.py`) đã được thay thế bằng Demo thật đang chạy trên Node2. |
| PR #118 (draft `codex/total-offensive-4 -> main`) | `codex/total-offensive-4` | Đóng draft cũ để các lần push trực tiếp theo **Solo Fast Mode** không còn tự kích hoạt CI nặng không cần thiết; giữ nguyên nhánh `codex/total-offensive-4` cho lần merge `main` sau này. |
| Issue #10 (`04/11/2026`) | — | Công việc bàn giao/khôi phục chỉ đọc cũ, đã được thay thế bằng bộ chạy Demo Node2, `naqex_mt5_watchdog.ps1` và cảnh báo Heroku deadman. |

## Chú thích phạm vi

- Không sao chép các module `solo_validation_*.py` cũ sang nhánh chính vì đã cũ so với kiến trúc T3/`node2_demo_execution.py`.
- Không chạy lại dữ liệu `2025+`, không chạm `FTMO-Server4`, không ảnh hưởng bản Demo Node2 Ngày 2 đang chạy.
