# H1 Coach Zone Pullback Backtest (EURUSD / GBPUSD / USDJPY — Dev 2016–2024)

- **Ngày kiểm chứng:** `2026-12-31`
- **Phạm vi dữ liệu:** `.runtime/offensive4/m1/ftmo_dev_m1/{EURUSD,GBPUSD,USDJPY}.npz` (`2016-01-03 .. 2024-12-31`, `max_utc = 1735682040 < 2025-01-01T00:00:00Z`, **`holdout_rows_analysed = 0`**).
- **Quy tắc khớp lệnh:** Sao chép đúng logic `projects/trader/foundation_v2/web/src/h1CoachZones.js` (nến `H1` đã đóng, swing `left=2/right=2`, xu hướng `30` nến, vùng `6–15 pip` neo đầu râu, gộp `≤ 4 pip`, tối đa `3` hộp, đóng phẳng `20:55 UTC` `swap=0`). M1 Bid + spread thực (sàn tối thiểu `0.1 pip`), commission `$5.00/lot` khứ hồi (`FTMO Demo`), hòa nến trùng phút ưu tiên `SL` trước (`SL hit first`), chặn spread `> 2.0 pip` (`> 3.0 pip` JPY).
- **Split:** `Cluster A` = `2016–2020`, `Cluster B` = `2021–2024`.
- **Script:** `<artifact>/scratch/backtest_h1_zones.py` · **Output JSON:** `<artifact>/scratch/h1_zones_backtest_result.json`.

## Kết luận tổng thể (`TIER_3_DEAD_NO_EDGE`)

- 🔴 **`23/24` phép thử âm nặng** (`Base` trên `EURUSD`, `GBPUSD`, `USDJPY`).
- Trên **`EURUSD`** (`3,336,000` nến M1, `8.99` năm, spread trung vị `0.30p`):
  - **Stage-0 raw markout** (`14–22h VN`, `n=1,236`, `med_SL=10.70p`, `med_friction=0.70p`, `ratio=6.5%`): **`+1h: -0.670p`**, **`+2h: -1.337p`**, **`+4h: -1.182p`** → dừng ngay ở Stage-0 (âm ở cả 3 horizon).
  - **Random-Entry Null** (`100` seed, `10p/20p`, `14–22h VN`): **`mean = -0.0871R ± 0.0350R`**. `V4_CONF15_20R` đạt **`-0.086R` (`p = 0.50`)** — **không khác gì tung đồng xu**.
  - `Buy/Sell Limit` (`V1`/`V8`) tệ gấp ~`2.5×` xác nhận `15m` (`-0.210R` / `-0.212R` mỗi lệnh) do bắt dao xuyên hộp.
- **Khuyến nghị thực dụng:** giữ `h1CoachZones.js` chỉ làm công cụ tập đọc biểu đồ & quản lý thao tác tay; **không** dùng quy tắc cơ học này để thi quỹ FTMO. Nếu muốn luyện phương pháp **đã chứng minh có edge**, ưu tiên khung luật tay/semi-auto của `E1_USDJPY_TOKYO`, `E2_USDJPY_EXP80`, `E3_GBPUSD_VH`, `E4_US100_SESS40` (`PORT_7E_P28_CORE`, `PASS28` + `holdout_v1` `9/9` dương).

## Bảng kết quả đầy đủ (`Risk = $100/lệnh`, `Base = $5/lot RT`, `Stress = $10/lot RT`)

### `EURUSD` (Base `$5/lot RT`)
| Biến thể | `N` | `/tuần` | `WR%` | `RR` | `Tổng R` | `EV(R)` | `EV($)` | `PF` | `MaxDD(R)` | `Calmar` | `A (n/R)` | `B (n/R)` |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `V1_LIMIT_OPP_BOX` | 1266 | 2.71 | 26.5 | 3.15 | -265.74 | -0.210 | -20.99 | 0.72 | 286.68 | -0.10 | 687 / -153.1 | 579 / -112.6 |
| `V2_CONF15_OPP_BOX` | 1091 | 2.33 | 29.3 | 3.64 | -162.88 | -0.149 | -14.93 | 0.80 | 200.67 | -0.09 | 610 / -113.7 | 481 / -49.1 |
| `V3_CONF15_15R` | 1785 | 3.82 | 39.4 | 1.50 | -170.72 | -0.096 | -9.56 | 0.85 | 205.91 | -0.09 | 1008 / -115.7 | 777 / -55.0 |
| `V4_CONF15_20R` | 1710 | 3.66 | 34.6 | 2.00 | -146.55 | -0.086 | -8.57 | 0.87 | 190.19 | -0.09 | 969 / -85.9 | 741 / -60.7 |
| `V5_CONF15_20R_FULLDAY` | 3394 | 7.26 | 35.2 | 2.00 | -304.99 | -0.090 | -8.99 | 0.86 | 324.73 | -0.10 | 1968 / -140.0 | 1426 / -165.0 |
| `V6_OUTER_BOX_20R` | 102 | 0.22 | 30.4 | 2.00 | -18.85 | -0.185 | -18.48 | 0.74 | 20.64 | -0.10 | 64 / -8.6 | 38 / -10.3 |
| `V7_NO_TREND_20R` | 4124 | 8.82 | 35.8 | 2.00 | -150.75 | -0.037 | -3.66 | 0.94 | 203.36 | -0.08 | 2384 / -57.0 | 1740 / -93.7 |
| `V8_LIMIT_20R` | 1879 | 4.02 | 29.2 | 2.00 | -398.89 | -0.212 | -21.23 | 0.71 | 429.11 | -0.10 | 1044 / -246.4 | 835 / -152.5 |

### `EURUSD` (Double Commission Stress `$10/lot RT`)
- `V4_CONF15_20R`: `-245.33R` (`-0.143R/lệnh`, `PF 0.80`) · `V8_LIMIT_20R`: `-491.67R` (`-0.262R/lệnh`, `PF 0.66`).

### `GBPUSD` (Base `$5/lot RT`)
- Stage-0 raw markout (`n=1,084`, `med_SL=11.55p`, `med_friction=0.90p`, `ratio=7.8%`): `+1h: -0.605p`, `+2h: +0.000p`, `+4h: +1.225p`.
- `V1`: `-340.56R` (`PF 0.74`) · `V2`: `-141.10R` (`PF 0.84`) · `V4`: `-122.61R` (`PF 0.88`) · `V8`: `-333.69R` (`PF 0.78`).
- Ngoại lệ nhỏ **`V6_OUTER_BOX_20R`**: `N=100` (`0.21`/tuần), `WR 40.0%`, `+9.72R` (`PF 1.16`, `A -1.2R`, `B +10.9R`) — **mẫu quá ít (`1/24` phép thử dương, âm ở cụm A)** nên coi là nhiễu ngẫu nhiên, không promote.

### `USDJPY` (Base `$5/lot RT`)
- Stage-0 raw markout (`n=1,153`, `med_SL=11.60p`, `med_friction=1.02p`, `ratio=8.8%`): `+1h: -1.308p`, `+2h: -1.021p`, `+4h: -0.484p`.
- `8/8` âm (`V1`: `-166.90R`, `V2`: `-90.82R`, `V4`: `-176.26R`, `V8`: `-214.85R`).
