# Kiểm Toán & Kiểm Nghiệm Lô File MQ5/MQ4/EX5 Telegram (`31/12/2026`)

> **Phạm vi & rào chắn:** Kiểm toán tĩnh chỉ đọc trên `31` file trading mới tải tại `E:\WIN-MEDIA\Downloads\Telegram Desktop` (ngày `31/12/2026 12:31–12:38`, không tính `3` file `UNEX45*.zip` đã kiểm riêng). Không chạy, không giải nén cài đặt, không crack/decompile `17` file `.ex5` và `2` gói zip chứa binary. Toàn bộ backtest chạy nhân quả trên **Dev M1 đã khóa (`2018–2024`, `max_ts < 2025-01-01`, `holdout_rows_analysed = 0`)**, `SL` ưu tiên trước `TP` trong cùng nến M1, phí FX `$5.00/lot` RT, XAUUSD `$4.00/lot` RT, lệnh đơn đóng phẳng `20:55 UTC` (`swap = 0`).

## 1. Kết luận nhanh

- **Xếp loại `🔴 Xấu (Loại)` cho toàn bộ bot chiến lược trong lô:** `40/40` biến thể vào lệnh đơn (`TheAnomaly v1.70`, `TheAnomaly v1.71`, `Lucifer HA M15`) **âm cả Cluster A (`2018–2020`) lẫn Cluster B (`2021–2024`)** trên cả `4` mã (`EURUSD`, `GBPUSD`, `USDJPY`, `XAUUSD`).
- **`3/3` bot lưới/nhồi lệnh (`BlackWolf`, `GoldKylin`, `Lucifer v1.15`) đều vi phạm luật FTMO `$10,000` (`-5%` ngày / `-10%` tổng)** ngay trong mô phỏng `swap = 0` bảo thủ; riêng `GoldKylin` và `Lucifer v1.15` **cháy về `$0`**.
- **Tài sản duy nhất hữu ích, sạch mã:** `Position Sizer_MT5.zip` và `Position Sizer_MT4.zip` (công cụ tính lot thủ công từ `earnforex.com`, không DLL, không `WebRequest`).

## 2. Phân loại `31` file

| Nhóm | Số lượng | File chính | Bản chất / Rủi ro |
|---|---:|---|---|
| **Hữu ích (tiện ích)** | `2` | `Position Sizer_MT5.zip`, `Position Sizer_MT4.zip` | Công cụ tính khối lượng tay (EarnForex open-source). Không `DLL`/`WebRequest`. |
| **Lưới / Gồng lỗ / Hedge (cấm quỹ)** | `6` | `BlackWolf_decompiled.mq5`, `BlackWolf_complete_full_bundle.zip`, `GoldKylin_Modified_EN_recovered.mq5`, `LuciferTopHedging_Rebuild.mq5`, `Lucifer_v110_Lot_0.01.set`, `Lucifer_v115_Stop_Lot_0.01.set` | Không `SL` thực tế, nhồi lệnh/nhân lot (`1.3^n`, `1.2^n`), đánh 2 chiều hedging. Tín hiệu vào lệnh đơn **`Lucifer HA M15`** ở mục 3A tách riêng từ logic Heikin-Ashi `M15` trong `LuciferTopHedging_Rebuild.mq5` (`SL = 1.5 × ATR`, bỏ lưới/hedge). |
| **Viết lại hành vi (có SL, 1 lệnh)** | `2` | `TheAnomaly_Rebuild.mq5` (`v1.70`), `TheAnomaly_Rebuild (2).mq5` (`v1.71`) | Không `DLL`/`WebRequest`, tự khai không phải dịch ngược 1:1. Nhiều bug code (`v1.70`: `InpManLot` bỏ không, `g_collapsed` chết, tràn box, `RefreshStats` mỗi tick). |
| **Rỗng / Phụ thuộc ngoài** | `2` | `3XComboAI_v99.10_mq5_v0.1.zip`, `EA made by Phu ver comment test 2.mq4` | `3XComboAI`: khung `// TODO` rỗng + URL license (`license.comboai.net/api/v1/check`). `Phu.mq4`: đọc nhãn chart `SIPro_info_41/43/49` của chỉ báo ngoài. |
| **Cách ly nhị phân (không chạy/mổ)** | `19` | `17` file `.ex5` + `TurtleSoupEA.ex5.zip` + `AI Nox EA V1.1 MT4 (1421).zip` | Hộp đen. Trùng hệt: `LuxAlgo - Smart Money Concepts.ex5` == `LuxAlgo - ULTIMATE Smart Money Concepts.ex5` (`SHA-256 471C6ADC767E`). Tổng cộng: `2 + 6 + 2 + 2 + 19 = 31` file. |

## 3. Kết quả kiểm nghiệm M1 nhân quả (`Dev 2018–2024`, `holdout_rows = 0`)

### A. Ba logic vào lệnh đơn (`swap = 0`, `SL = 1.5 × ATR`)

| Logic / Khung (mẫu tốt nhất mỗi nhóm) | Mã | N | WR | RR | EV/lệnh (R) | Tổng R | PF | Max DD (R) | A (`18–20`) | B (`21–24`) |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `ANM171_H1_S65_RR2.0` *(tốt nhất 40 case)* | XAUUSD | 2.714 | 39,1% | 2,0 | `-0,0363R` | `-98,57R` | 0,93 | 131,9 | `-39,8R` | `-58,8R` |
| `ANM171_H1_S65_RR2.0` | USDJPY | 1.622 | 39,3% | 2,0 | `-0,0598R` | `-96,92R` | 0,89 | 122,7 | `-55,4R` | `-41,6R` |
| `ANM171_H1_S65_RR2.0` | GBPUSD | 2.182 | 38,2% | 2,0 | `-0,0712R` | `-155,41R` | 0,87 | 160,7 | `-29,4R` | `-126,0R` |
| `ANM171_H1_S65_RR2.0` | EURUSD | 2.032 | 37,1% | 2,0 | `-0,1031R` | `-209,44R` | 0,81 | 226,9 | `-84,4R` | `-125,0R` |
| `ANM170_H1_T2.2_RR1.4` | XAUUSD | 3.910 | 41,2% | 1,4 | `-0,0680R` | `-266,02R` | 0,87 | 273,6 | `-116,6R` | `-149,4R` |
| `LUC_HA_M15_RR2.0` *(Heikin-Ashi flip)* | XAUUSD | 12.887 | 31,1% | 2,0 | `-0,1485R` | `-1.914,09R` | 0,78 | 1.930,7 | `-965,0R` | `-949,0R` |
| `ANM170_M15_T1.3_RR1.8` *(tệ nhất)* | EURUSD | 23.822 | 26,4% | 1,8 | `-0,3599R` | `-8.574,42R` | 0,53 | 8.581,3 | `-3.154,0R` | `-5.420,5R` |

*Ghi chú: dữ liệu `XAUUSD` Dukascopy parquet không có `tick_volume`, nên `ANM171` trên XAUUSD chuẩn hóa trọng số `(0.35, 0.25, 0.20) / 0.80`. Toàn bộ `40/40` cấu hình nằm trong file JSON scratch `telegram_eas_backtest.json`.*

### B. Ba bot lưới/nhồi lệnh trên tài khoản FTMO `$10,000` (`NO SL`, `swap = 0` bảo thủ)

| Bot (preset mô phỏng) | Số dư đã chốt (`Balance`) | Lỗ nổi sâu nhất (`Max DD`) | Lệnh / Lot đỉnh | Vi phạm Daily `-5%` (`-$500`) | Vi phạm Total `-10%` (`-$1,000`) | Cháy về `$0` |
|---|---:|---:|---:|---|---|---|
| `GoldKylin` (`XAUUSD`, `0.01×1.3^n`, step `$1`) | `$16.320,91` *(ảo ảnh chốt lời)* | **`-$12.778,80`** | `29` lệnh / `23,55 lot` | `2018-01-02 20:35` | `2018-01-02 23:41` | **`2018-08-16`** |
| `Lucifer v1.15` (`XAUUSD`, `+0.01`, hedge `1.2^n`) | `$11.908,56` | **`-$10.040,32`** | `19` lệnh / `0,66 lot` | `2018-04-11 14:53` | `2019-01-25 15:24` | **`2020-01-07`** |
| `BlackWolf` (`EURUSD`, `0.01`, step `40p`) | `$14.952,14` | **`-$4.900,58` (`-49%`)** | `89` lệnh | `2018-05-21 00:42` | `2019-07-31 21:00` | Không (`swap=0`) |

*(Ngưỡng hòa vốn EV cần `>= 0R` sau phí, `PF > 1.0`, `Đậu` ổn định cả Cluster A và B. Cả 3 bot lưới đều bị `Balance` tăng đều đánh lừa trong khi lỗ nổi phá luật quỹ ngay năm đầu.)*

## 4. Thang đánh giá (`Xấu -> Top 1%` theo chuẩn bot CFD prop đơn mã)

- 🔴 **Xấu (vị trí hiện tại của toàn bộ lô EA Telegram):** `PF < 1.0` (`0,53–0,93`), hoặc lưới/martingale phá `-10%` tổng / cháy `$0`.
- 🟡 **Đủ dùng:** `PF 1,05–1,15`, `EV > +0,02R`, dương cả A & B, `SL` cứng, không lưới.
- 🟢 **Tốt:** `PF 1,15–1,35`, `Calmar >= 0,8`, chịu được ma sát `1,5×`.
- 🏆 **Top 1% thực tế (tham chiếu nội bộ `PORT_7E` / `T3_BALANCED_EV`):** danh mục `7` động cơ bổ trợ (`Dev PF 1,219`, `Max DD 7,36%`, `Pass P1+P2 12T 69,78% / Rớt 23,92% / Chờ 6,30%`).

## 5. Khuyến nghị & bằng chứng tái lập

- Giữ `Position Sizer_MT5.zip` (hoặc MT4) nếu cần công cụ đi lot tay.
- Không đưa bất kỳ EA nào trong lô này vào Demo/FTMO. Nếu muốn dọn ổ, cân nhắc xóa `UNEX45*.zip`, `GoldKylin*`, `Lucifer*`, `BlackWolf*`, `3XComboAI*` và bản trùng `LuxAlgo - ULTIMATE`.
- Script/output kiểm nghiệm *(owner-local, ngoài Git — số liệu chi tiết `40/40` biến thể chưa thể kiểm tra độc lập trực tiếp từ repo checkout)*: `backtest_telegram_eas.py` (`29.575 B`, `SHA-256: 40065BFA622DD3E3814955990B0DAA3D49E30A596800B74FA3BE5674E8DC816C`) · `telegram_eas_backtest.json` (`24.478 B`, `SHA-256: 67DD9CAAF41E139E1EAA9FF7AFEC186417519688F241306653816326DFAF88CD`).
