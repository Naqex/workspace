---
doc_type: external-contract-fit-review
reviewed_utc: "2026-12-21"
status: PARTIAL_BLOCKED_FOR_PAID_TICKET
source: owner-provided-pdf
source_sha256: "70A83C864782E7D4D10CE6F42BA971145F084486CE6B686CD85E22CE07EE2B9D"
order_send_count: 0
spend_vnd: 0
holdout_rows_analysed: 0
---

# Đối Chiếu FTMO Challenge Terms Với Node2 T3 Demo (`21/12/2026`)

## 1. Phán quyết

**`PARTIAL / BLOCKED` nếu mục tiêu là mua và chạy “vé thường”.**

**SKU target của owner hiện đã chốt:** FTMO Challenge **2-Step Standard
10K MT5, leverage 1:100**. Swing không phải fallback. Policy hiện tại vẫn chỉ
là Demo T3 mô phỏng hướng này; nó chưa ràng buộc một FTMO order trả phí với
SKU/Options cụ thể.

Node2 T3 hiện tại chỉ được chứng minh là một executor **Demo 10K USD,
1:100, có chữ ký owner, một process, tối đa 24 giờ, bắt đầu phẳng và kết
thúc flat-only**. Chính kỹ thuật này không cho phép suy ra rằng EA, cơ chế
vận hành hoặc kết quả thắng Demo đã hợp lệ trên một FTMO Challenge trả phí.

PDF cho phép sử dụng technical equipment/software, kể cả third-party
software, **at your own risk** (Clauses 4.8–4.9). Tuy nhiên, điều đó chưa cấp
phép rõ ràng cho một EA/automation runner truy cập tài khoản hoặc phối hợp
thực hiện lệnh qua VPS; Clause 7.2 vẫn giới hạn personal use và giao dịch của
chính chủ sở hữu. PDF cũng dựa vào **Trading Objectives**, **Forbidden Trading
Practices** và **FTMO Account Terms and Conditions** được dẫn ở ngoài; ba tài
liệu đó phải được chốt theo đúng SKU và ngày mua trước khi đánh giá PASS.

> Đây là báo cáo đối chiếu kỹ thuật—hợp đồng, không phải tư vấn pháp lý.
> Nó không cấp quyền mua vé, bật `allow_real_account`, gửi lệnh, thay đổi
> tài khoản, hoặc thay đổi authority hiện tại.

## 2. Nguồn đã kiểm

| Nguồn | Phạm vi và trạng thái |
|---|---|
| Tệp owner cung cấp `docs_terms-and-conditions_7c7fd1d118664a9e8ef8dd4c204e3c22.pdf` | `FTMO Challenge Terms and Conditions`, 23 trang; `486.060` byte; SHA-256 ở frontmatter. Tệp gốc không được sao chép vào repo. |
| [node2_t3_demo_10k_v1.json](../../tooling/ai-engines/configs/demo_execution/node2_t3_demo_10k_v1.json) | Demo-only policy: 10K USD, 1:100, `allow_real_account=false`, 24 giờ, owner authorization, green CI, merged policy, một mutex. |
| [T3_BALANCED_EV_P1_NODE2_DEMO.set](../../tooling/ai-engines/configs/demo_execution/T3_BALANCED_EV_P1_NODE2_DEMO.set) | Target 10%, hard daily DD 5%, static kill 9,5%, daily kill 4,25%, symbol risk 2,25%, total risk 3%, cluster caps. |
| [node2_demo_execution.py](../../tooling/ai-engines/ops_cloud/node2_demo_execution.py) | Admission, snapshot freshness, SL từ broker, open-risk, symbol/cluster caps, free-margin gate và kill-flat contract. |
| [Native parity receipt](../../.runtime/offensive5/owner-event-repair/qualification/wallet-parity-20261211/enhanced-full-v4-server-time-final/receipt.json) *(owner-local, gitignored)* | `3.401 B`, `SHA-256: DE366428389E18041099BA94EA7800F1F97724FA3778CB3D1C0B2479DB961043`. Không có trong Git checkout (chỉ lưu local `.runtime/`). T3 `469/469` decision-equivalent, `0` lifecycle mismatch, `broker_order_calls=0`, `holdout_rows_analysed=0`; `full_python_ea_exact_diagnostic_parity=false`. |
| [Radar FTMO `27/11/2026`](PROP-LIVE-TERMS-AND-BLACKFRIDAY-RADAR-20261127.md) | Bằng chứng lịch sử về EA/VPS và điều khoản công khai. Không thay thế tài liệu hiện hành hoặc xác nhận riêng cho order mới. |
| [FTMO Forbidden Trading Practices](https://ftmo.com/en/forbidden-trading-practices/) | `T1_PRIMARY_OFFICIAL`, kiểm `21/12/2026`: EA hyperactive >`2.000 server requests/day`, cumulative Risk per Trade Idea và personal-use. Raw capture *(owner-local, không commit vào PR)*: `knowledge/inbox/20261221-forbidden-trading-practices-ftmo-com-22828a.md` (`6.474 B`, `SHA-256: 1AE968E2ECD39ACB1CFB2FD72EA2250C14C7CB15741AC0171C233888EAA98BFB`). |
| [FTMO risk-per-trade guidance](https://ftmo.com/en/blog/how-much-should-you-risk-on-one-trade/) | `T1_PRIMARY_OFFICIAL`, kiểm `21/12/2026`: khuyến nghị risk cẩn trọng; localized wording đề cập `1%`, còn global page nói FTMO không áp fixed limit chung và đánh giá account riêng. |
| [FTMO VPN/VPS FAQ](https://ftmo.com/en/faq/can-i-travel-or-use-vpn-vps/) | `T1_PRIMARY_OFFICIAL`, kiểm `21/12/2026`: VPN/VPS generally allowed; tránh US geolocation khi login MT/cTrader/TradingView. |
| [FTMO strategy/EA FAQ](https://ftmo.com/en/faq/which-instruments-can-i-trade-and-what-strategies-am-i-allowed-to-use/) | `T1_PRIMARY_OFFICIAL`, kiểm `21/12/2026`: algorithmic trading/EAs legitimate được phép; third-party EA có risk đụng capital allocation. |
| [FTMO VPS latency measurement](https://dipgate.com/guides/ftmo-vps/) | `T3_GENERAL_WEB`, ngày đo `26/11/2026`: 4 server-name bắt đầu FTMO đều nhanh nhất từ London trong mẫu; London/Paris/Frankfurt nhanh hơn New York. Không phải statement chính thức về toàn bộ hạ tầng FTMO. |
| [VPS Forex Việt Nam 2026 comparison](https://backcom.io/vi/vps-forex-tot-nhat-cho-mt4-mt5-ea) | `T3_GENERAL_WEB`: 2–4 GB/2 vCPU, 40–80 GB SSD/NVMe cho 1–3 terminal; chọn location gần broker; 5–7 ngày test ping/EA. Nội dung cộng đồng/commercial guide, không phải FTMO rule. |

## 3. Clause-to-system fit

| PDF | Nhận định hợp đồng | Bằng chứng Naqex | Trạng thái |
|---|---|---|---|
| **4.8–4.9** — cho phép equipment/software, gồm third-party software, nhưng hoàn toàn at owner risk/expense; FTMO không bảo đảm compatibility hay chịu trách nhiệm | Việc sử dụng software không tự chứng minh quyền để bot/automation truy cập account hoặc tự thực hiện/phối hợp giao dịch. | Node2 dùng MT5/EA bridge và owner-run tooling; policy chưa có xác nhận FTMO về mô hình VPS/runner cụ thể. | **PARTIAL — software được thừa nhận, authority chưa được chốt** |
| **5.3.4** — estimated costs; flat **0,7% currency conversion adjustment** trên realised P/L khi position P/L khác tiền tài khoản; giảm lãi/tăng lỗ | Chi phí FTMO có thể khác PnL/risk admission hiện tính; cần model hóa ở guard và trong dự phóng pass/reward. | Policy không có cờ/field riêng để tính flat adjustment `0,7%`; parity 469/469 chỉ chứng minh cơ học T3/native, không chứng minh PnL đã tính theo điều khoản này. | **GAP — chưa đủ** |
| **5.8.8 / 5.9.2** — phase phải activate bằng lệnh đầu trong 30 ngày; hết hạn có thể được gia hạn trong 6 tháng, nếu không chấm dứt không hoàn phí | Ngày nhận tài khoản, ngày kích hoạt và SKU phải được lưu trong gate mua/activation. | Contract hiện không chứa purchase date, challenge SKU/options, activation deadline hoặc renewal status. | **GAP VẬN HÀNH** |
| **5.8.8 / 5.9.3 / 6.1** — phải đạt đúng Trading Objectives; pass Challenge không bảo đảm được nhận FTMO Trader; có thể bị từ chối vì eligibility/KYC/KYB hoặc aggregate capital | Mục tiêu phải lấy từ current page đúng 1-Step/2-Step/Standard/Swing/Instant và Options đã chọn; **không hard-code từ báo cáo cũ**. | Preset có target 10%, các kill guards và tổng rủi ro; một tài khoản 10K nằm dưới trần 400K. Không có bằng chứng rằng `2-Step Standard` là SKU đã mua hoặc tổng vốn liên kết vẫn dưới trần. | **BLOCKED bởi tài liệu/SKU ngoài PDF** |
| **6.1–6.3** — FTMO Account được điều hành theo **FTMO Account Terms**, không thuộc phạm vi đầy đủ của PDF này | Không thể chốt reward, payout, drawdown sau pass, consistency hoặc điều kiện EA Funded từ tài liệu hiện tại. | Chỉ có mô hình Demo và evidence native; không có FTMO Account Terms pin trong policy. | **BLOCKED sau Challenge** |
| **7.1** — cấm Forbidden Practices; phải tuân thủ good market practice/risk management; FTMO có thể áp hạn chế của trading platform | Mức rủi ro bảo thủ là cần nhưng không đủ nếu pattern bị phân loại là exploit/game. | Evidence T3 có server SL và caps theo symbol/total/cluster. Các control risk đó không thay cho checklist Forbidden Practices và strategy frequency/behavior review. | **PARTIAL** |
| **7.2** — Services chỉ cho **personal use**; chỉ chủ sở hữu được access/thực hiện simulated trades; không để bên thứ ba trade hoặc phối hợp, không account management | Node2 phải chỉ là công cụ do owner khởi động/duyệt, không được thành account manager tự chủ. Cần FTMO xác nhận văn bản rằng owner-run EA trên dedicated VPS thuộc phạm vi chấp nhận. | Broker login thủ công/private runtime, owner authorization, một executor, Demo binding. Các guard này giảm exposure nhưng không tự chứng minh EA không bị xem là “third-party coordination”. | **BLOCKER cần FTMO xác nhận** |
| **7.3** — Forbidden Trading Practices nằm trong danh sách ngoài PDF và có thể thay đổi theo quyết định FTMO | Phải pin bản hiện hành và recheck ngay trước run; không dùng radar cũ làm substitute. | Chưa có receipt current-list theo timestamp/SKU trong policy. | **BLOCKER tài liệu hiện hành** |
| **7.4–7.5** — FTMO giữ discretion; genuine strategy phải dùng risk rules hợp lý như giao dịch bằng tiền thật; tránh position/frequency jumps và correlated cumulative exposure | Cần chứng minh risk nhất quán, không vượt cap bằng correlated symbols và không đổi lot/risk bất thường giữa Eval/Funded. | Policy/preset có `max_symbol_risk=2,25%`, `max_total_open_risk=3%`, cluster `USD 2,75% / JPY 2,5% / IDX 2,25%`, broker-derived open risk và margin ceiling. Phù hợp kỹ thuật nhưng vẫn tùy FTMO judgment. | **PARTIAL / hợp lý về control** |
| **7.6.6 / Risk per Trade Idea** — FTMO có thể enforce limitation do FTMO determine; measure là maximum realised/unrealised loss trên symbol hoặc correlated symbols trong một moment/time period | Official guidance khuyến nghị khoảng `1%`, nhưng global page nói không có fixed limit chung; không biến `1%` thành con số hợp đồng áp mọi account. | Demo Node2 cho phép individual symbol tới `2,25%`, clusters `2,25–2,75%`, total `3%`. Base risk tới `0,75% × risk_mult <= 4,5`, sau đó bị kẹp bởi symbol/cluster/total caps; vẫn có thể cao hơn `1%`. | **GAP lớn cho paid gate bảo thủ** |
| **Forbidden Practices current: EA hyperactivity** — more than `2.000 server requests/day` on opening/modifying/closing individual trades/pending orders | Đây là rule official, không phải chỉ rumor cộng đồng. Cần đếm mọi server trade-management request ở đúng ngày FTMO, không chỉ `OrderSend`. | `node2_demo_execution.py` hiện không có `daily_server_requests` counter hoặc throttle. | **BLOCKER kỹ thuật cụ thể** |
| **FTMO VPN/VPS FAQ current** — VPN/VPS generally allowed, nhưng avoid changing MT/cTrader/TradingView geolocation to United States | Paid runner phải chứng minh terminal connection không xuất phát từ US. Dedicated static non-US IP là control vận hành tốt, không phải yêu cầu literal "dedicated" trong Terms. | Runtime hiện chưa có location receipt hoặc US-egress hard gate; chưa có proof current Node2 public IP. | **GAP VẬN HÀNH** |
| **7.6–7.9** — FTMO có thể coi rớt, hủy/loại lệnh, đóng dịch vụ, hạ leverage hoặc hủy FTMO Account/reward khi vi phạm | Lỗi policy/EA không thể được bù bằng demo parity hoặc lợi nhuận; authority vẫn fail-closed. | Kill-flat, một mutex, time lease 24h và `allow_real_account=false` tạo containment tốt. Không thay đổi các hậu quả hợp đồng. | **CONTROL phù hợp; không phải exemption** |
| **9.4.6** — cấm dùng automated means để view/display/collect thông tin Website/Services/Content | Đây không phải bản thân cấm EA giao dịch; nhưng cấm tự động thu thập web/content ngoài phạm vi được phép. | Contract dùng snapshot/CSV/MT5 bridge, không có quy định phát triển scraper. Cần giữ collector read-only và không để bot cào User Area/Terms. | **Không thấy xung đột trực tiếp; giữ guard** |
| **12** — quyền withdraw 14 ngày chỉ tồn tại trước lệnh giả lập đầu tiên; mở lệnh đầu tức là kích hoạt | Nếu còn muốn quyền hoàn phí, ngày mua và lệnh đầu phải được gate riêng. | Policy không có trạng thái refund-waiver acknowledgement. | **GAP VẬN HÀNH** |
| **13.2.3(a)** — không mở ít nhất một simulated trade trong **30 consecutive calendar days** | Đây là rule inactivity riêng, không được dùng lệnh nhỏ lệch pattern chỉ để tạo activity. | Policy 24h và Demo receipt không monitor cửa sổ inactivity 30 ngày. | **GAP cho paid-account gate** |
| **13.2.3(b)** — account loss nằm trong **8%–10% inclusive** của Initial Simulated Capital **longer than 30 calendar days**; trades designed to circumvent vẫn bị tính | Phải monitor riêng khoảng thời gian loss 8%–10% inclusive và đánh dấu pattern-gaming; đây không phải chỉ một kill-threshold tức thời. | Preset có kill static 9,5% nhưng chưa ghi duration `>30 days` hoặc pattern-consistency check. | **GAP cho paid-account gate** |
| **14.1** — khi thấy lỗi kỹ thuật mà vẫn mở lệnh mới trước khi FTMO trả lời, owner có thể bị coi chịu toàn bộ kết quả | Reconnect automation trên tài khoản trả phí không được tự khôi phục new-entry chỉ vì hết grace 5 giây nếu defect đã được nhận diện. | Demo hiện có `reconnect_grace_seconds=5`; điều này chỉ phù hợp validation Demo. Paid-contract adapter phải fail-flat/no-new-orders và yêu cầu incident resolution/owner gate. | **BLOCKER cho paid runtime** |
| **15** — Terms có thể đổi; thường báo trước ít nhất 7 ngày và continued use là acceptance | Phải pin phiên bản tại purchase/activation và theo dõi modification; không dùng SHA PDF hôm nay để hợp thức hóa run tương lai. | Policy pin source/binary, chưa pin FTMO terms/current linked docs. | **GAP COMPLIANCE** |
| **16.3** — FTMO có thể dùng/ xử lý/automate dữ liệu simulated trading anonymized | Không phải blocker kỹ thuật; cần owner biết và chấp nhận data-use term. | Không có thêm exposure trong report; không lưu credential/account data công khai. | **ACKNOWLEDGE** |
| **20.4** — Agreement gồm toàn bộ tài liệu incorporated by reference | “Đọc riêng PDF” không đủ; mọi linked/current document đều là một phần điều khoản. | Report chỉ đóng phạm vi của PDF và local controls; các tài liệu bên ngoài vẫn mở. | **BLOCKED cho kết luận toàn thể** |

## 4. Những phần hiện đã phù hợp tốt

1. **Demo-only scope rất rõ:** `allow_real_account=false`, `Holdout=0`,
   `spend=0`; không có chuyển quyền vô tình sang Challenge trả phí.
2. **Account binding và execution fencing:** signed owner authorization,
   private runtime identity, một executor/mutex, lease tối đa 24 giờ và policy
   phải được merge + green CI.
3. **Flat-first safety:** start/stop flat, terminal stop sau khi phẳng, manual
   halt, no hidden real-account fallback.
4. **Sizing guards có chiều sâu:** server-side SL, broker loss/margin, margin
   ceiling `85% free margin`, fresh snapshot, independently derived current
   symbol/total/cluster risk.
5. **T3 caps có biên an toàn tương đối:** hard daily `5%` nhưng kill ở
   `4,25%`; static kill `9,5%`; symbol/total/cluster caps khóa cứng.
6. **Bằng chứng parity là hữu ích nhưng đúng giới hạn:** T3 `469/469` admission,
   trade, timing và report-resolution parity xác minh decision đã ghim; raw
   receipt vẫn giữ `full_python_ea_exact_diagnostic_parity=false`. Nó **không**
   chứng nhận FTMO judgement, reward, execution thật hoặc payout.

## 5. Những phần chưa phù hợp/chưa được chứng minh

- Chưa có xác nhận FTMO rằng owner-run EA, automation agent và dedicated VPS
  không vi phạm “personal use only” ở Clause 7.2.
- Chưa pin/current-review Forbidden Trading Practices theo SKU và ngày run.
- Owner đã chốt target **2-Step Standard 10K MT5, 1:100**, nhưng paid contract
  chưa pin SKU/Options/current Objectives nên chưa thể PASS Trading Objectives.
- Chưa đưa FTMO Account Terms vào review cho giai đoạn sau Challenge.
- Chưa model hóa flat `0,7%` currency conversion adjustment ở Clause 5.3.4.
- Chưa gate `USD 400K` aggregate cho toàn bộ owner/affiliates/FTMO Group.
- Chưa gate eligibility/KYC/KYB, 30-day activation, renewal và 14-day withdrawal.
- Chưa có hai monitor độc lập cho 13.2.3(a) `30 ngày không mở lệnh` và
  13.2.3(b) `loss 8%–10% inclusive kéo dài >30 ngày`; hai rule này phải tách
  khỏi deadline kích hoạt phase lần đầu trong Clause 5.8.
- Chưa có quy tắc paid runtime đối với Clause 14.1: technical defect phải
  chuyển hệ thống sang **no new entry / flat-only pending FTMO or owner decision**.
- Chưa có mechanism phát hiện/pin Terms/linked-doc changes trước activation và
  trước mỗi paid session.
- Chưa có paid-only cap khoảng ≤`1%` cho maximum realised/unrealised Risk per
  Trade Idea. Current Demo caps `2,25%` symbol / `2,25–2,75%` cluster /
  `3%` total cao hơn guidance.
- Chưa có request counter/throttle cho official `>2.000 server requests/day`
  hyperactivity rule.
- Chưa có non-US geolocation receipt cho MT5/VPS; dedicated static IP ngoài Mỹ
  là guard nên dùng, nhưng không phải literal clause riêng.
- **Cooldown cố định 60 phút chưa được xác minh trong nguồn official hiện
  hành.** Có thể chọn làm conservative internal rule, nhưng không gọi nó là
  luật FTMO universal. Exact case “37 phút / 1,17% payout denied” cũng chưa
  được corroborate thành primary evidence.

## 6. Gate bắt buộc trước “vé thường”

| Gate | Bằng chứng cần lưu | Hiện tại |
|---|---|---|
| `G1 — SKU/Options pin` | Pin đúng **2-Step Standard 10K MT5, 1:100** và current Objectives cho cả Challenge Phase + Verification: max DD, daily loss, profit target, time limits, news/EOW rules. Swing không dùng làm fallback. | OPEN |
| `G2 — Forbidden Practices pin` | Snapshot/download + date + SHA và checklist strategy-specific. | OPEN |
| `G3 — EA/VPS personal-use confirmation` | Thông báo FTMO bằng văn bản xác nhận owner-run EA/dedicated VPS/runner không trao account cho bên thứ ba. | OPEN |
| `G4 — Cost model` | Clause 5.3.4 `0,7%` được đưa vào admission/PnL projection và test negative/positive. | OPEN |
| `G5 — Aggregate eligibility` | Inventory owner/affiliate accounts, tổng capital <= 400K, residency/restricted-jurisdiction và KYC/KYB conditions đã kiểm. | OPEN |
| `G6 — FTMO Account Terms` | Current terms cho reward/payout/consistency sau Challenge, riêng khỏi Challenge PDF. | OPEN |
| `G7 — Technical-incident policy` | Paid adapter fail-flat/no-new-entry sau detected defect đến khi có resolution; test restart/reconnect phải cover. | OPEN |
| `G8 — Purchase/activation record` | Purchase timestamp, 14-day withdrawal decision, 30-day activation deadline, chosen Options và terms SHA. | OPEN |
| `G9 — Owner explicit authorization` | Signed manifest riêng cho account/SKU/run window; không tái sử dụng signed Demo authorization. | OPEN |
| `G10 — Inactivity monitors` | Rule riêng cho 13.2.3(a) 30-day no-open-trade và 13.2.3(b) loss 8%–10% inclusive longer than 30 days, với anti-pattern-gaming evidence. Không gộp với phase-activation deadline. | OPEN |
| `G11 — Paid Risk-per-Trade-Idea cap` | Paid manifest phải cap maximum realised + unrealised loss trên trade idea/specific symbol/correlated symbols; conservative default ≤`1%`, có cost/slippage headroom. Nếu cap khác, cần written FTMO confirmation. Cooldown/re-entry là internal control riêng. | OPEN |
| `G12 — Server-request budget` | Daily counter trên actual trade-management requests (open/close/modify/pending), throttle/warn sớm và hard-stop trước ngưỡng official >`2.000/day`; receipt theo ngày FTMO. | OPEN |
| `G13 — VPS geolocation receipt` | Prove MT5/VPS egress không US, pin stable non-US endpoint/dedicated IP và owner-only control. Thử London trước, Frankfurt/Paris fallback; chọn theo actual FTMO MT5 ping/uptime, không chọn chỉ vì gần Việt Nam. Không extrapolate rule thành “mọi Client Area login/browser”. | OPEN |

## 7. Hướng dùng với câu hỏi hiện tại

- **Chạy tiếp Demo 10K 1:100 hiện tại?** Có, trong đúng authorization và
  contract Demo hiện hành; đây chỉ là môi trường kiểm chứng.
- **Áp T3 thẳng vào vé thường như nhau?** **Chưa.** Kết quả Demo không tự tạo
  quyền paid execution, và engine vẫn chưa có adapter kiểm đúng SKU/Terms/cost.
- **Khuyến mãi thay đổi công thức/EA?** Không chứng minh được; promotion chỉ là
  điều kiện mua, còn order/Options/Trading Objectives và linked terms mới quyết
  định tính hợp lệ.
- **Điểm bắt buộc tiếp theo:** với target đã chốt **2-Step Standard 10K MT5
  1:100**, tải/pin các linked current documents của đúng SKU và gửi FTMO câu
  hỏi về Clause 7.2/EA/VPS trước khi tạo bất kỳ paid authorization nào.

## 8. Kết luận về góp ý cộng đồng (`21/12/2026`)

| Nhận định cộng đồng | Kết quả kiểm chứng | Dùng vào gate thế nào |
|---|---|---|
| Bot/EA tự viết và Python/MT5 API | **Có official support ở mức strategy legitimacy.** FTMO FAQ cho phép algorithmic trading/EAs; personal-use vẫn cấm third-party access/cooperation. Third-party EA có risk capital-allocation denial. | G3 giữ owner-run/proprietary/control receipt; không suy ra mọi automation đều được phép. |
| Risk ≤`1%` per trade idea | **Official guidance, không phải fixed universal Terms limit.** Global risk article nói FTMO không set fixed limit và đánh giá từng account; localized wording khuyến nghị ≤`1%`. Terms cho FTMO enforce maximum do FTMO determine. | G11 dùng conservative paid cap ≤`1%`, tính realised + unrealised và correlation. |
| Cooldown `60 phút` cho same/correlated idea | **Chưa có official page hiện hành được tìm thấy cho 60 phút.** Reddit/T3 chưa corroborate exact anecdote 37m/1,17%. | Có thể chọn internal 60m cooldown, nhưng gắn `owner_policy_not_ftmo_rule` trong manifest/test. |
| >`2.000 server requests/day` | **VERIFIED T1** trong Forbidden Trading Practices. Rule áp cho EAs mở/sửa/đóng trades/pending orders. | G12 hard counter/throttle; `OnTick()` alone không đồng nghĩa server request — chỉ đếm request thật. |
| US-located VPS | **VERIFIED T1** trong VPN/VPS FAQ ở mức platform login geolocation: generally allowed, avoid US geolocation. | G13 hard-fail US egress. Dedicated non-US static IP giúp attribution, không phải separate literal clause. |
| VPS cho trader Việt Nam | Cộng đồng/guide VN thường chọn location gần broker hơn là gần Việt Nam; một measurement độc lập `26/11/2026` thấy London nhanh nhất với 4 server-name FTMO. 2–4 GB RAM/2 vCPU đủ cho 1–3 terminal, tùy EA. | **Thử London trước**, Frankfurt/Paris làm fallback; chạy Demo 3–5 ngày và chọn theo actual ping/reconnect. Đây là evidence vận hành `T3`, không phải FTMO official server-location guarantee. |
| Case Reddit payout-denied theo risk/cooldown | `T3_FORUM_EXPERIENCE`; lượt kiểm hiện chưa xác minh case 37 phút/1,17% hoặc mẫu 2025–2026 đủ để gọi đây là “phổ biến nhất”. | Dùng như risk signal, không dùng làm probability hoặc fixed policy claim. |

## 9. Delta so với research cũ

[Radar `27/11/2026`](PROP-LIVE-TERMS-AND-BLACKFRIDAY-RADAR-20261127.md)
trước đây ghi nhận FTMO cho phép EA tự viết/third-party và dedicated VPS theo
nguồn public historical. Kết luận đó được giữ làm **historical lead**, không
được dùng làm approval current. PDF owner cung cấp ngày `21/12/2026` xác nhận
việc sử dụng third-party software ở Clauses 4.8–4.9, nhưng đồng thời nhấn mạnh
personal-use Clause 7.2 và incorporate linked/current docs; vì vậy gate hiện
tại đã thu hẹp về **current written confirmation** cho đúng mô hình EA/VPS
thay vì kết luận rộng “EA được phép” từ radar cũ.
