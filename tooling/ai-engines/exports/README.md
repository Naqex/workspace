# Bản đồ file nguồn T3 (`tooling/ai-engines/exports/`)

Chỉ **3 file** thật sự chạy bộ **T3**. Các file còn lại là bản tách lẻ để đọc, bản cũ hoặc bản nghiên cứu.

## 1. Bộ lõi đang dùng (chỉ cần quan tâm 3 phần này)
- **Não tìm lệnh (`E1..E7` + `S6`):** [Include/Naqex_Signals_7E.mqh](Include/Naqex_Signals_7E.mqh)
- **Phanh bảo vệ tài khoản (cắt lỗ ngày, chặn tin đỏ, spread, tính lot, filling mode):** [Include/Naqex_PropGuard.mqh](Include/Naqex_PropGuard.mqh)
- **Vỏ chạy MT5 (chọn 1 trong 2 chế độ):**
  - **Chạy thẳng 1 file `.ex5` (khuyến nghị khi đánh thật — nhanh, không qua Python):** [Naqex_Master_Prop7E_v103.mq5](Naqex_Master_Prop7E_v103.mq5)
    - *Đã biên dịch kiểm chứng cục bộ: `0 errors, 0 warnings`.*
    - *Cảnh báo/theo dõi ngoài luồng (chỉ đọc file nhịp tim, không gửi lệnh):* [deployment_kit/ops_watchdog/naqex_mt5_watchdog.ps1](deployment_kit/ops_watchdog/naqex_mt5_watchdog.ps1)
  - **Bản cầu nối Node2 Demo (ghi CSV sang Python để kiểm duyệt & đo phí thật):** [../configs/demo_execution/Naqex_Master_Prop7E_v103_Node2_DemoBridge.mq5](../configs/demo_execution/Naqex_Master_Prop7E_v103_Node2_DemoBridge.mq5)

## 2. File phụ (không dùng khi chạy trực tiếp bản chính)
- **8 file bot lẻ (`Naqex_WB_*.mq5`):** tách riêng từng máy (`E1..E7`, `S6`) để đọc/kiểm thử độc lập.
- **Bản cũ & thí nghiệm:** `Naqex_Master_Prop7E.mq5`, `Naqex_Master_Prop7E_v103_ParityResearch.mq5`, `Naqex_Master_Prop7E_v104_ML.mq5` — giữ lại để đối chiếu lịch sử, không tự xóa khi còn script/test trỏ tới.
- **Bảng cài đặt (`.set`, `.json`):** nằm trong `deployment_kit/master_v2/` (chạy thẳng) và `../configs/demo_execution/` (Node2 Demo).

## 3. Lưu ý an toàn
- Mặc định fail-closed: `InpDryRunLogOnly = true` và `InpGuardDryRunLogOnly = true` (`OrderSend = 0`).
- Luôn kiểm **tài khoản Demo** trước khi chạy thật; không đặt mật khẩu broker hay khóa ký vào thư mục này.
