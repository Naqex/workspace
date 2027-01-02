# Tra Cứu Research Đã Có (Active Index)

> **Kiểm toán lô EA Telegram (`31/12/2026`):** [TELEGRAM-EA-BATCH-AUDIT-20261231.md](TELEGRAM-EA-BATCH-AUDIT-20261231.md) — `40/40` biến thể lệnh đơn (`TheAnomaly v1.70/v1.71`, `Lucifer HA M15`) âm cả A (`18–20`) và B (`21–24`) trên `EURUSD`/`GBPUSD`/`USDJPY`/`XAUUSD`; `3/3` bot lưới/nhồi (`GoldKylin`, `Lucifer v1.15`, `BlackWolf`) phá FTMO `-5%/-10%` (cháy `$0` lần lượt `08/2018` và `01/2020`). Chỉ `Position Sizer_MT5/MT4.zip` sạch và hữu ích.

> **Kiểm chứng chiến lược hộp H1 (`h1CoachZones.js`, 31/12/2026):** [H1-COACH-ZONE-BACKTEST-20261231.md](H1-COACH-ZONE-BACKTEST-20261231.md) — `TIER_3_DEAD_NO_EDGE` (`23/24` biến thể âm trên `EURUSD`/`GBPUSD`/`USDJPY` Dev `2016–2024`, `holdout=0`; `EURUSD V4` đạt `-0.086R` vs random null `-0.0871R`, `p = 0.50`). Giữ chỉ làm công cụ tập đọc chart.

> **Quy tắc tra cứu:** Xem SSOT tổng thể tại [TOP1-SOLO-QUANT-MASTER-PLAN.md](../TOP1-SOLO-QUANT-MASTER-PLAN.md), trạng thái phiên tại [CURRENT-CONTEXT.md](../CURRENT-CONTEXT.md), và sổ đăng ký máy đọc tại [PORTFOLIO-REGISTRY.json](PORTFOLIO-REGISTRY.json).
> Kiểm tra metadata bằng `python -X utf8 tooling/ai-engines/research_inventory.py` ([catalogue JSON](STRATEGY-CATALOGUE-20261107.json) · [hướng dẫn](STRATEGY-CATALOGUE-20261107.md#tra-bằng-chứng-đã-gắn-nhãn)).

**Cập nhật kiểm chứng T3/C10 03/12/2026:** [hồ sơ local mới](../../.runtime/offensive5/owner-event-repair/qualification/EXECUTION-FOLLOWUP.md) đối soát vòng đời native một vé 2024, mười case trễ Tester, deal Demo cũ và điểm đo Trader. Chưa chứng nhận ví hai vé/tái đầu tư, payout thật hoặc so khớp EA–Trader trên runtime thật; chưa cho phép mua vé/triển khai. [Bảng độ nhạy chi phí](../../.runtime/offensive5/owner-event-repair/qualification/REPORT.md) và kết quả Wave 5 bên dưới giữ phạm vi lịch sử của từng mô hình.

**Đối chiếu điều khoản FTMO 21/12/2026:** [báo cáo contract-fit](FTMO-CHALLENGE-TERMS-FIT-20261221.md) chốt `PARTIAL / BLOCKED` cho target `2-Step Standard 10K MT5 1:100`. External T1 đã xác minh EA algorithmic legitimate, VPS/VPN generally allowed nhưng tránh US geolocation, `>2.000 server requests/day` là Forbidden Practice, còn `1% Risk per Trade Idea` là guidance/conservative enforcement ceiling chứ không phải fixed universal limit. Current Demo caps `2,25%` symbol / `2,25–2,75%` cluster / `3%` total nên cần paid risk gate riêng; cooldown `60 phút` chưa có official corroboration. Báo cáo không cấp quyền mua/chạy tài khoản trả phí.

## 0A. Chiến Dịch Total Offensive #5 v5.3 FINAL (`28/11/2026` — Deep Alpha Factory & Quang Phổ `5` Bậc × `4` Pha)

| Hạng mục | Tóm tắt bằng chứng (`0 VND`, `OrderSend = 0`, `Holdout = 0`, `26/26` SHA-256) | Tài liệu gốc |
|---|---|---|
| **Tổng kết Wave 5 & Quang phổ `9` Lịch × `4` Pha** | Chấm `4` tầng Inside-Out (`UI/contracts/evaluation-scorecard/1.0.0/`), giữ `v1.03` + `T3_BALANCED_EV` (`100K 1x` `EV/Phí 11,93x`, `Pass12 69,78%`, `Fn12 0,30%`), `355` M1/`28` mã (`0/6` Tier 1, `PORT_V5 == PORT_7E`, `1` Bench Reserve), đóng `W4-RT1-P1-01` `777/777` & `REJECT_V105_ML_KEEP_V103`, `Modular_v105` `16`-slot `== v1.03` (`0,00 USD`), `5/5` Alpha Factory drills, `unified_eval_catalog.duckdb` (`1.342 + 1.250`), Cockpit `118,3 KB`. | [WAVE5-DEEP-ALPHA-FACTORY-AND-CHALLENGE-SPECTRUM-20261128.md](WAVE5-DEEP-ALPHA-FACTORY-AND-CHALLENGE-SPECTRUM-20261128.md) |

## 0B. Chiến Dịch Total Offensive #4 v4.8.1 FINAL (`28/11/2026` — `3` Tài Liệu)

| Hạng mục | Tóm tắt bằng chứng (`0 VND`, `OrderSend = 0`, `Holdout = 0`, `40/40` SHA-256) | Tài liệu gốc |
|---|---|---|
| **Hybrid AI & Pareto `81` Case** | Chấm `4` tầng, Same-Feed `100%` (`3.320/3.320`), `v1.04-ML` ONNX/MQL5 (`+639,18 USD`, `PF 1,21`), Pareto `81` case (`10..500 tr`, `10k` Shared Paths), Frontier `2/3` PASS (tháng đói `20,8–29,2%`), CME `SKIP`, `16/16` M1 (`36,83 tr` nến), PIT-24 `24/24`. | [WAVE4-TOP1-HYBRID-AI-AND-CAPITAL-CURVE-20261128.md](WAVE4-TOP1-HYBRID-AI-AND-CAPITAL-CURVE-20261128.md) |
| **Sổ tay Sổ Vốn Riêng VN** | Lộ trình `S7` `4` ngưỡng vốn (`<100` -> `>=500 tr`), `60/10/15/15` khóa `CEX <= 25%`, `4/4` Stress PASS, UCITS Ireland `< 60k USD` & `OPS-4`. | [VN-OWNBOOK-EXECUTION-PLAYBOOK.md](VN-OWNBOOK-EXECUTION-PLAYBOOK.md) |
| **Sổ tay Đội Prop (`S0–S7` & `E1–E6`)** | FSM `S0..S7`, Cổng 2 khóa `S4->S5` chống nhầm `.set` Eval, `6` chốt `E1..E6`, CLI SHA-256 & Web Cockpit `?view=prop-fleet`. | [MULTI-ACCOUNT-FLEET-RUNBOOK.md](MULTI-ACCOUNT-FLEET-RUNBOOK.md) |

## 0. Chiến Dịch Total Offensive #3 v3.5 (`27/11/2026` — Prop Alpha Factory)

| Hạng mục | Tóm tắt bằng chứng (`0 VND`, `OrderSend = 0`, `Holdout = 0`) | Tài liệu gốc |
|---|---|---|
| **Prop Alpha Factory & `v1.03-Sprint`** | Mù `1.137` ứng viên `F01..F12` (`0` Tier 1/2), chốt `v1.03-Sprint` (`.set`-only `+8,74x` 10K BF / `+13,38x` 100K, Funded `1x` cháy `0,17%`), `28` mã Dev, `115` đặc tả Cleanroom & `OPS-1..OPS-6`. | [OFFENSIVE3-PROP-ALPHA-FACTORY-20261127.md](OFFENSIVE3-PROP-ALPHA-FACTORY-20261127.md) · [Funnel JSON](OFFENSIVE3-ALPHA-FUNNEL-20261127.json) |

## 1. Chiến Dịch Total Offensive #2 v2.5 (`27/11/2026` — `9` Báo Cáo)

| Hạng mục / Làn | Kết quả chuẩn hóa (`0 VND`, `OrderSend = 0`, `Holdout = 0`) | Tài liệu gốc |
|---|---|---|
| **Flash-Crash & `v1.03` (`D2`)** | Quét Pareto Khiên `A/B/C` (`<= 2024-12-31`, `SpreadGuard` + `6-CCY`) hạ sốc gap `<= 4,50%` & `Naqex_Master_Prop7E_v103.mq5`. | [FLASHCRASH-PARETO-DEFENSE-V103-20261127.md](FLASHCRASH-PARETO-DEFENSE-V103-20261127.md) |
| **Kiểm toán `naqex-node1` (`D4`)** | Kiểm toán chỉ-đọc `naqex-node1` + Deadman, khóa SOP thu log trước hạn Free Trial `08/12` & staging khi phẳng lệnh. | [NODE1-PRE-NFP-STAGING-AUDIT-20261127.md](NODE1-PRE-NFP-STAGING-AUDIT-20261127.md) |
| **Tối ưu vốn đa quỹ `V3` (`O1`)** | Kiểm tra `flat_at_reset_verified`, sốc floating rollover `00:00`, quyền chọn bill BF `14` ngày (`0 VND`) & X13. | [MULTI-FIRM-CAPITAL-OPTIMIZER-V3-20261127.md](MULTI-FIRM-CAPITAL-OPTIMIZER-V3-20261127.md) |
| **Alpha #2 Unified & Ghép `7E` (`O2`)** | Động cơ đơn nhất Backtest/Shadow, vá `5` lỗi `crypto_shadow_runner.py`, đo `DSR/PBO/CPCV` & `|r|` vs `PORT_7E`. | [ALPHA2-UNIFIED-ENGINE-AND-PORTFOLIO-COMBINATION-20261127.md](ALPHA2-UNIFIED-ENGINE-AND-PORTFOLIO-COMBINATION-20261127.md) |
| **Danh mục 3 Nhánh & Holdout `v2` (`O3`)** | Ghép `PORT_7E` + Crypto nhân quả + Macro ETF (`<= 2024-12-31`), ngưỡng `10k/25k USD` & khóa `holdout_v2_prospective`. | [THREE-SLEEVE-TOP1-ROADMAP-AUDIT-20261127.md](THREE-SLEEVE-TOP1-ROADMAP-AUDIT-20261127.md) |
| **Radar Luật Quỹ & Sale BF (`R2`)** | Đối chiếu nguồn gốc `ftmo.com`/`the5ers.com`/`icfunded.com` (`untrusted_external_data: true`), luật bill `14` ngày & sai lệch SSOT. | [PROP-LIVE-TERMS-AND-BLACKFRIDAY-RADAR-20261127.md](PROP-LIVE-TERMS-AND-BLACKFRIDAY-RADAR-20261127.md) |
| **Radar Alpha Lệch Pha (`R3`)** | Khảo sát đa nguồn (`2024–2026`) chọn `3–5` cơ chế lệch pha (`|r| < 0,15`, sạch `§3.4`) kèm `frontier_alpha_candidates.json`. | [FRONTIER-UNCORRELATED-ALPHA-RADAR-20261127.md](FRONTIER-UNCORRELATED-ALPHA-RADAR-20261127.md) |
| **Radar Harness AI & Quant (`R4`)** | Khảo sát Agent Harness (`@poteto`/OpenAI/Anthropic), công cụ Quant & kiến trúc kiểm chứng tự động cho Naqex. | [FRONTIER-AI-AGENT-AND-QUANT-TOOLING-RADAR-20261127.md](FRONTIER-AI-AGENT-AND-QUANT-TOOLING-RADAR-20261127.md) |
| **Cầu Sạch `strategy-intel` (`R5`)** | Cách ly 1 chiều `D:/ANNAM/strategy-intel` (`0` ghi ngược, `4/4` cổng sạch, lọc `2024..2029`/`oos2` & `§3.4`). | [STRATEGY-INTEL-CLEANROOM-PIPELINE-20261127.md](STRATEGY-INTEL-CLEANROOM-PIPELINE-20261127.md) |

## 2. Kiến Trúc Nền Tảng, Kiểm Toán Hệ Thống & Dữ Liệu (`25–27/11/2026`)

| Chủ đề | Kết luận chính (`0 VND`, `OrderSend = 0`) | Tài liệu gốc |
|---|---|---|
| **Khoảng trống Top 1% (`6` trụ cột)** | Chốt 5 lỗ hổng cấu trúc (1 họ CFD -> `60%` tháng đói Funded; thiếu Markout/PBO/CPCV; 390 script rời; CI) & lộ trình 30/60/90 ngày. | [TOP1-PCT-QUANT-SYSTEMS-AND-AI-AGENT-GAP-AUDIT-20261127.md](TOP1-PCT-QUANT-SYSTEMS-AND-AI-AGENT-GAP-AUDIT-20261127.md) |
| **Điều phối điện toán 3 máy** | Star Topology quanh `<DEV_PC>`, `<X13_WORKER>` Dev-only AC-only, `naqex-node1` cô lập 24/5, `compute_router.py`. | [THREE-NODE-COMPUTE-ORCHESTRATION-AND-SYNC-BLUEPRINT-20261127.md](THREE-NODE-COMPUTE-ORCHESTRATION-AND-SYNC-BLUEPRINT-20261127.md) |
| **Lịch tin đỏ 6-CCY & Đính chính** | Đính chính 9 mốc BLS 2025, xây `red_news_official_2018_2024_6ccy.json` (`523` mốc T1), giữ nguyên `492` dòng CSV production. | [RED-NEWS-2025-ERRATA-AND-6CCY-SOURCES-20261127.md](RED-NEWS-2025-ERRATA-AND-6CCY-SOURCES-20261127.md) |
| **An ninh, Gitleaks & License** | `0` lộ bí mật qua 5 repo; `0` AGPL/GPL/Commons-Clause lõi; gắn cờ `diffq-fixed` (`CC-BY-NC-4.0`) trong `vi-dubber/.venv`. | [ECOSYSTEM-SECURITY-LICENSE-AUDIT-20261127.md](ECOSYSTEM-SECURITY-LICENSE-AUDIT-20261127.md) |
| **Đối chiếu `C10_NEWS_ON` hậu-SSOT** | Tái dựng `frozen_9e_tapes_v2` (`FTMO 10K` `EV/Phí +8,25x`, `61,89/5,60/32,51%`), `15k` fuzz `<X13_WORKER>`, lộ sốc gap P1/P2. | [C10-POST-SSOT-LOOKAHEAD-RECONCILIATION-20261127.md](C10-POST-SSOT-LOOKAHEAD-RECONCILIATION-20261127.md) |
| **Tối ưu vốn & Sale 4 Quỹ `v2`** | `C10_NEWS_ON`, `42/42` gói có `verified_utc`, quét dày `0..180` ngày, đủ TB/Trung vị/`P<=0` & `Đậu/Rớt/Chờ = 100%`. | [MULTI-FIRM-CAPITAL-PROMO-OPTIMIZER-20261126.md](MULTI-FIRM-CAPITAL-PROMO-OPTIMIZER-20261126.md) |

## 3. Chuỗi Đồng Bộ Python ↔ MT5 `Master_Prop7E` (`Bước 1–7` & `Vòng 2–5`, `25–26/11/2026`)

| Đợt | Tóm tắt bằng chứng xác minh | Tài liệu gốc |
|---|---|---|
| **Bước 7 & Chốt `C10_NEWS_ON`** | Truy gốc lệch lot `L0` (`92 -> 0`), `BalDD 4,90/4,87%`, `112/8/0`, chốt `C10_NEWS_ON` (`P1 +809,26 / P2 +665,84 USD`, `313/313`). | [STEP7](STEP7-ASTRA-R10-CLOSURES-AND-ROUND11-AUDIT-20261126.md) · [STEP6](STEP6-C10-NEWS-ON-DEMO-RO-AND-ASTRA-ROUND10-AUDIT-20261126.md) · [STEP5](STEP5-C00-VS-C10-AND-ASTRA-ROUND9-AUDIT-20261126.md) |
| **Bước 1–4 (Parity & Restart)** | `v1.01/v1.02` khớp `100%` (`0,00 USD` dư, `0` lệch lot), diễn tập restart 2 MT5 ngoài Tester, vá lookahead `09:30` NY. | [STEP4](STEP4-HARDENING-RESTART-Q2-AND-DECOMP-AUDIT-20261126.md) · [STEP3](STEP3-V102AB-MERGED-AND-CONTINUOUS-REPLAY-AUDIT-20261126.md) · [STEP2](STEP2-V102AB-ISOLATED-AND-PYTHON-REPLAY-AUDIT-20261126.md) · [STEP1](STEP1-V101-PREDECISION-OBSERVABILITY-AND-FORMULA-PARITY-20261126.md) · [Sprint 6h](SPRINT-6H-STANDARD-PARITY-AND-C00-VS-C10-AUDIT-20261126.md) |
| **Kiến trúc Vòng 3 & Đối chứng** | Chốt `7E` cố định + khóa cụm `USD/JPY/US100` + `1` Master EA + thước đo `Settled Cash`. | [Vòng 3](ASTRA-ROUND3-FIRST-PRINCIPLES-ARCHITECTURE-AND-STRATEGY-20261125.md) · [Đối chứng `N=5.000`](ROUND3-FRAME-COUNTERFACTUAL-BENCHMARK-20261125.md) · [Vòng 2](ASTRA-ROUND2-VERIFICATION-AND-SYSTEM-AUDIT-20261125.md) · [Red-Team F01–F20](ASTRA-INDEPENDENT-REDTEAM-AUDIT-20261125.md) |
| **Vòng 4–5, Real-Tick & Pháp lý VN** | Vốn `12–15 tr`, 1 vé không retry, Real-Tick 2024, pháp lý rút tiền VN & kiểm toán sống `naqex-node1`. | [Vòng 5](ASTRA-ROUND5-BANKROLL-12-15M-BF-AND-14D-BILL-DOSSIER-20261125.md) · [Vòng 4](ASTRA-ROUND4-UNPAID-OPTION-SINGLE-TICKET-LATENCY-AUDIT-20261125.md) · [Real-Tick 7E](MUI3-MASTER-PROP7E-REALTICK-2024-20261125.md) · [Pháp lý VN](PROP-VN-PAYOUT-LEGAL-AND-VPS-COMPLIANCE-20261125.md) · [Live Node1](LIVE-NODE1-TELEMETRY-AND-SHADOW-AUDIT-20261124.md) |

## 4. Holdout `v1` (`CONSUMED`), Pass 23–32 & Các Nhánh Đa Tài Sản (`23–24/11/2026`)

| Chủ đề | Tóm tắt ngắn gọn | Tài liệu gốc |
|---|---|---|
| **Holdout `v1` (`2025–2026`)** | **`CONSUMED`** (`521926f`, `9/9` dương, `7E` `Calmar 1,75–1,94`). Mốc `holdout_v2_prospective` (`>= 2026-12-01`) **`SEALED`**. | [Verdict](HOLDOUT-2025-2026-ONE-TIME-VERDICT-20261123.md) · [Protocol G0](HOLDOUT-2025-2026-UNLOCK-PROTOCOL-20261123.md) · [Pre-Holdout](PRE-HOLDOUT-READINESS-AND-BLINDSPOT-AUDIT-20261123.md) · [Holdout Lock](NATIVE_FTMO_HOLDOUT_LOCK.json) |
| **Pass 23–28 (Lõi `7E`)** | Niêm phong 12 M1 Bid/Ask (`626,8 MB`), chọn `E1..E7` (`Calmar 1,21` Dev), khóa tin đỏ `±5m` giữ `91,7%` lãi. | [Pass 28](PASS28-FINAL-DISCOVERY-REDNEWS-AND-SHORT-HORIZON-RESULTS-20261123.md) · [Pass 27](PASS27-DEMO-SPEC-M1-AUDIT-AND-PHASE-PROFILES-RESULTS-20261123.md) · [Pass 26](PASS26-CROSS-ASSET-RS-LEADLAG-RESULTS-20261123.md) · [Pass 25](PASS25-4NEW-ASSETS-ENGINE56-RESULTS-20261123.md) · [Pass 24](PASS24-MTF-NEW-ARCHETYPES-RESULTS-20261123.md) · [Pass 23](PASS23-FULL-PARALLEL-RESULTS-20261123.md) |
| **Biên CFD (`Pass 29–32`, `Labs 10–12`)** | `0/66` & `0/36` qua 6 cổng -> khóa săn CFD intraday, giữ `7E`. | [Pass 29](PASS29-GOLD-INDEX-ORTHOGONAL-DEV-20261124.md) · [Pass 30](PASS30-FX-EXTENDED-ORTHOGONAL-DEV-20261124.md) · [Pass 31](PASS31-REDTEAM-GUARDED-DISCOVERY-20261124.md) · [Pass 32](PASS32-PORTFOLIO-PRUNING-AND-REGIME-DEV-20261124.md) · [v1 vs v2](PORTFOLIO-V1-VS-V2-ARCHITECTURE-STUDY-20261124.md) · [Lab #10](LAB10-V2-ROBUST-ALPHA-WF-AND-PROP-PACING-20261124.md) · [Lab #11](LAB11-ORTHOGONAL-PROP-V2-DISCOVERY-20261124.md) · [Lab #12](LAB12-ORTHOGONAL-MOMENTUM-V2-DISCOVERY-20261124.md) |
| **Own-Book & Đa tài sản (`Labs 1–9`)** | Crypto `S2`, Funding `S3A`, Macro ETF `S3B/S4`, trần `CEX <= 25%`, hoãn dưới `10k USD`. | [Crypto S2](CRYPTO-SLEEVE2-SURVIVORSHIP-FREE-20261124.md) · [Carry S3A](SLEEVE3A-FUNDING-RATE-CARRY-20261124.md) · [ETF S3B](SLEEVE3B-MACRO-ETF-TREND-18YR-20261124.md) · [Lab #4 ETF40](LAB4-40ETF-MULTIFACTOR-VRP-20261124.md) · [Lab #7](LAB7-OVERNIGHT-DRIFT-AND-RD-LOOP-20261124.md) · [Lab #8 CME](LAB8-CME-NATIVE-FUTURES-STRATEGY-LAB-20261124.md) · [Lab #9](LAB9-MULTICOIN-FUNDING-CARRY-V2-20261124.md) · [Pod v2 CexCap25](QUANT-POD-V2-NCO-CEXCAP-AND-REBALANCE-20261124.md) · [IBKR Lot](OWNBOOK-ETF-SUPER-SLEEVE-AND-IBKR-LOT-AUDIT-20261124.md) |
| **Hồ sơ Quỹ, Real-Tick & Công cụ** | MT5 `24/24`, The5ers, Red-Team `10k` MC, TypeSafe AI & lưu trữ. | [MT5 Kit](MT5-COMPILE-PARITY-AND-DEPLOYMENT-KIT-20261124.md) · [Real-Tick](MT5-REALTICK-RECONCILIATION-20261124.md) · [The5ers](THE5ERS-PARALLEL-PROFILE-AND-SPEC-PLAN-20261123.md) · [Red-Team](RED-TEAM-ADVERSARIAL-AUDIT-20261124.md) · [EV Frontier](PROP-EV-FRONTIER-BALANCED-VS-SPRINT-20261124.md) · [Robustness](ROBUSTNESS-GATE-DEV-AUDIT-20261124.md) · [TypeSafe](TYPESAFE-AI-EVALUATION-AND-BENCHMARK-20261124.md) · [Storage](STORAGE-HYGIENE-AUDIT-20261124.md) |

## 5. Lưu Trữ Lịch Sử (Pass 1 → Pass 22, V1–V26, US500/INDEX/PROP-V*)

- **Mục lục lưu trữ (100% link vào `archive/`):** [ARCHIVE-INDEX-202611.md](ARCHIVE-INDEX-202611.md) · **Thư mục:** `planning/research/archive/`
- **Chuyển hướng cũ:** [PROP-SYSTEM-ROADMAP.md](PROP-SYSTEM-ROADMAP.md) · [QUICKSTART-FTMO-FREE-TRIAL.md](QUICKSTART-FTMO-FREE-TRIAL.md)
