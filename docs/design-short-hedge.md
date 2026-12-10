# Thiết kế: short / hedge khi regime xấu cho bot rotation

- **Trạng thái:** bản nháp chờ Lam duyệt — CHỈ THIẾT KẾ, KHÔNG CODE.
- **Ngày:** 2026-12-10. **Nhánh:** `design/short-hedge` (từ main `e7459e8`).
- **Bối cảnh:** vòng nghiên cứu 3 (`research/round3-perfect-bot`,
  `docs/research-deflated-sharpe-results-round3.md`) không ứng viên nào đậu
  cả verdict "good" + deflated ≥ 0.6. R2b/R5 kẹt ở 7/15 fold lãi, thiếu đúng
  1 fold. Lam duyệt hướng short/hedge 2026-12-10 16:29 CST.
- **Phạm vi bản thiết kế:** cơ chế hedge, thay đổi cần ở backtest layer và
  execution layer, ảnh hưởng tới gate/verdict/trials, rủi ro, và các phương
  án đã loại. Không code, không merge, không deploy, không tạo bot,
  không đổi gate/verdict. Mainnet/live futures nằm NGOÀI phạm vi — xem §11.

Tài liệu liên quan: `docs/research-deflated-sharpe-plan-round3.md`,
`docs/research-deflated-sharpe-results-round3.md` (nhánh
`research/round3-perfect-bot`), ADR 023 (rotation), ADR 028 (Research Lab +
deflated-Sharpe gate), ADR 029 (rotation bots), `docs/api-contract.md`.

## 1. Vấn đề cần giải quyết

R2b (rotation momentum, `absolute_filter`, `regime_sma=200`, period 60,
top_k 2, rebalance 7): OOS Sharpe 1.0328, efficiency 0.7591, deflated
74.56% ở N=38 — qua gate 0.6 — nhưng verdict "weak" vì chỉ **7/15 fold
lãi, cần 8**. 8 fold không lãi chia làm 2 loại (plan vòng 3, đã kiểm chứng
bằng pipeline thật):

- **3 fold PHẲNG (fold 1, 2, 3 — bear 2022):** 0 fills, return đúng 0.00%.
  BTC dưới SMA200 cả 100/100 ngày trong mỗi cửa sổ test. Long-only KHÔNG
  THỂ lãi trong các fold này dù rebalance nhanh đến đâu — đây là giới hạn
  cấu trúc, không phải lỗi tham số.
- **5 fold LỖ:** fold 5 (−14.07%), 6 (−1.82% near-miss), 9 (−24.14%),
  10 (−33.92%), 14 (−14.57%).

**Chỉ cần thắng 1 trong 3 fold phẳng thì R2b đã thành 8/15 và qua
verdict.** Không lever long-only nào ở vòng 3 làm được điều này (top_k,
weighting, feature đều không chạm tới các fold phẳng). Mục tiêu đo được
của thiết kế này:

1. Lật ít nhất 1 trong 3 fold phẳng 2022 thành lãi, **không lật ngược
   bất kỳ fold nào đang thắng** (đặc biệt fold 4, chỉ +3.49% — mong manh
   nhất).
2. Vẫn qua verdict "good" (OOS Sharpe > 0, efficiency ≥ 0.5, ≥ 8/15 fold
   lãi) **và** deflated ≥ 0.6 ở N tích lũy của ứng viên.
3. Holdout 365 ngày không thảm hơn R2b (−20.67%).

## 2. Khảo sát hệ hiện tại — bằng chứng từ code đã đọc

Kết luận trước: **hệ hiện tại là spot long-only hoàn toàn. Không có
futures, không có margin, không có chiều short ở bất kỳ đâu.** Mọi
khẳng định dưới đây đều có file:line trong repo ở main `e7459e8`.

| Khía cạnh | Hiện trạng (bằng chứng) |
|---|---|
| Thị trường | `market.MARKET = "spot"`, `market.EXCHANGE = "binance"` (`backend/market.py:19-21`). Mọi nến, số dư, lệnh đều là spot. |
| Client giao dịch | Chỉ có `BinanceSpotAdapter` (`backend/exchange.py:116`), Spot REST có ký: `GET /api/v3/time`, `/api/v3/exchangeInfo`, `/api/v3/klines`, `POST /api/v3/order`, `/api/v3/openOrders`, `/api/v3/account`, `/api/v3/myTrades`. `place_order` chỉ đặt lệnh LIMIT (IOC ở giá bảo vệ thay cho MARKET). |
| Futures / margin | **Không tồn tại.** Grep toàn bộ `backend/` + `quanttrading/`: không có `/fapi/*` giao dịch, không có `/sapi/*`, không có từ `futures`/`margin` nào ở code giao dịch. Lần duy nhất `fapi` xuất hiện là `market.fetch_funding` (`backend/market.py:117-128`) — GET public `fapi.binance.com/fapi/v1/fundingRate`, **chỉ lấy dữ liệu funding, không key, không đặt lệnh**. Test `backend/tests/test_live.py:218` còn liệt `fapi.binance.com` vào danh sách host live bị cấm. |
| Chiều short | **Không tồn tại.** Không có position âm ở đâu: `_simulate_core` trong `backend/rotation.py` kẹp SELL tối đa bằng vị thế đang giữ (`max(Decimal("0"), previous - quantity)`); `state.positions` chỉ chứa số lượng ≥ 0; intent BUY/SELL và DB check `ck_paper_bot_intents_action` chỉ cho `action IN ('BUY','SELL')` (`backend/database.py:293`). |
| Regime xấu hôm nay | `_select` (`backend/rotation.py`) trả về `[], {}` khi BTC < SMA200 → toàn bộ về tiền mặt. `rotation_selection` (dùng cho bot live) trả về `{}` khi `bearish` → `_decide_rotation` (`backend/bots.py:184`) bán hết vị thế đang giữ, không mở gì mới. |
| Funding (dữ liệu) | Đã có sẵn: bảng `funding_rates`, collector `history.py` fetch từ `market.fetch_funding`, `funding.attach_funding` gắn funding vào bar — nhưng **chỉ dùng cho composite single-coin** (`bots.py` composite path). Bar của rotation không mang funding. Runner offline đã có `fetch_funding` từ archive `data.binance.vision/data/futures/um` + `attach_funding_offline` (`scripts/research_deflated_sharpe.py`). |
| Credentials | Key testnet spot qua env `QT_BINANCE_TESTNET_API_KEY/SECRET` hoặc từng user trong bảng `exchange_credentials` (mã hóa AES-256-GCM, AAD gắn username+sandbox+field, `backend/credentials.py`). `exchange.sandbox()` chỉ biết `testnet` và `demo`. **Không có key futures nào.** |
| Lệnh live | `live.place_order` (`backend/live.py:492`) gửi MARKET dưới dạng LIMIT IOC, có cờ `reduce_only` cho lệnh SELL của bot (số lượng ≤ vị thế long đang giữ). `_holdings` đọc số dư spot — không áp dụng cho futures (margin balance + position là endpoint khác). |
| Research gate | `verdict()` + `research_approval_detail()` (`backend/walk_forward.py`): verdict "good" trước, rồi data gap, folds ≥ 4, fills ≥ 10, fee ≥ 0.001, slippage ≥ 5 bps, freshness 30 ngày, cuối cùng trials ≥ 1 và deflated ≥ 0.6 (`RESEARCH_APPROVAL_MIN_DEFLATED_SHARPE = 0.6`). Grid rotation chỉ cho `period`, `top_k`, `rebalance_bars` (`schemas.rotation_parameter_grid`). |
| Backtest engine | `quanttrading/execution.py`: `FeeModel`/`SlippageModel`/`bar_fill` không phân biệt long/short; chúng chỉ tính fill cho một lệnh BUY/SELL trên một vị thế long. Short cần sổ cái riêng (xem §6). |

## 3. Hedge bằng gì — quyết định trung tâm

### 3.1 Đề xuất: short BTCUSDT USDⓈ-M perpetual, đòn bẩy 1x

Khi regime xấu, mở **một vị thế short BTCUSDT perpetual (USDⓈ-M) duy
nhất, đòn bẩy 1x, isolated margin, notional tối đa 50% vốn**. Không short
altcoin, không short nhiều mã, không dùng đòn bẩy > 1x trong v1.

Vì sao là BTC perpetual, không phải thứ khác:

- **Khớp đúng tín hiệu regime.** Regime filter của hệ là BTC so với
  SMA200; 3 fold phẳng chính là "BTC dưới SMA200 cả cửa sổ". Short BTC
  là hedge trực tiếp của chính rủi ro mà filter đã nhận diện, không thêm
  basis risk của mã khác.
- **Thanh khoản sâu nhất, dữ liệu funding đã có sẵn.** Funding BTC đã
  được cache trong repo (`funding-BTCUSDT-2021-01-01-to-2026-12-10.json`,
  6.480 prints) và runner đã biết fetch funding từ archive Binance —
  backtest có thể tính funding thật, không ước lượng.
- **1x = không có liquidation do đòn bẩy.** Margin = notional; vị thế
  chỉ bị thanh lý khi BTC tăng ~100% (trước đó stop 10% ở §4 đã cắt).
  Isolated margin giới hạn mất mát tối đa ở số margin đã post.

### 3.2 Binance testnet có cho thử loại này không?

**Có — nhưng KHÔNG phải bằng key spot testnet hiện tại, và KHÔNG phải
trên spot testnet.** Đây là điểm quan trọng nhất của bản thiết kế, vì nó
quyết định toàn bộ phần execution (§7):

- **Spot testnet (`testnet.binance.vision`) — nơi hệ đang giao dịch —
  chỉ có spot, long-only.** Không có code margin nào trong hệ, và không
  có bằng chứng margin hoạt động trên spot testnet (ghi chú của bên thứ
  ba về thư viện Binance báo `/sapi/*` không hỗ trợ trên spot testnet —
  xem Phụ lục B; cần xác nhận lại với docs Binance ở lúc implement, và
  thiết kế này không phụ thuộc vào margin). Short bằng margin borrow
  trên spot testnet là đường cụt — không thử.
- **USDⓈ-M Futures Testnet (`https://testnet.binancefuture.com`) là
  môi trường riêng, key riêng.** Key futures testnet được tạo tại
  `testnet.binancefuture.com`, không dùng chung với key spot testnet và
  không dùng được chéo. SELL trên futures testnet mở short thật (tiền
  ảo), khớp đúng cơ chế cần thiết. Đây là đường đề xuất.
- **Phương án thay thế cần kiểm chứng: Binance Demo (`demo.binance.com`,
  ra mắt 11/2025).** Demo là môi trường hợp nhất spot + USDT-M futures
  với MỘT key cho cả hai, nhưng margin vẫn KHÔNG có trong demo. Repo đã
  có sandbox `demo` (`SANDBOX_URLS` trong `exchange.py`) nhưng URL đó
  hiện là spot demo (`demo-api.binance.com`); futures trên demo đi qua
  hạ tầng testnet. Demo chỉ là phương án dự phòng — cần kiểm chứng thực
  tế trước khi chọn, không quyết trong bản thiết kế này. Xem quyết định
  D7 (§10).
- **Funding:** perpetual trả funding mỗi 8 giờ (00:00 / 08:00 / 16:00
  UTC); funding > 0 thì long trả short, funding < 0 thì short trả long;
  Binance không thu phí funding. Số đo thực tế ở §5 cho thấy funding là
  **tailwind nhỏ cho short** trong các cửa sổ cần hedge — nhưng vẫn phải
  mô hình hóa bằng dữ liệu thật trong backtest vì funding có thể đảo
  chiều âm trong squeeze.

**Cần thêm gì (so với hệ hiện tại):** client futures mới (adapter riêng,
xem §7), key/scope mới (key futures testnet, quyền futures — tách biệt
key spot), sandbox/mode mới trong `exchange.py`, và quy trình vận hành
key riêng. Không dùng lại key spot cho futures, không "mở rộng" adapter
spot thành futures — hai adapter tách biệt để một lỗi ở futures không bao
giờ chạm tới tiền spot.

## 4. Cơ chế chi tiết

### 4.1 Khi nào mở hedge

Tất cả điều kiện phải đúng cùng lúc, xét trên nến ngày đã đóng (cùng
clock 1d với rotation):

1. `regime_sma` đã bật và **BTC close < SMA200 trong
   `hedge_confirm_bars` phiên liên tiếp** (đề xuất: 3; xem lưới ứng viên
   §8). Xác nhận nhiều phiên là để tránh whipsaw quanh SMA200 — mở ngay
   phiên đầu tiên BTC chạm dưới SMA sẽ giao dịch liên tục ở các fold
   sideway.
2. **Không còn vị thế long nào đang mở.** Ở regime xấu, `_select` đã
   trả về rỗng nên longs đã bán hết; điều kiện này là assert an toàn,
   không phải logic mới — hedge v1 không bao giờ nắm giữ cùng lúc long
   và short (xem §9 về phương án overlay đã loại).
3. Chưa có hedge nào đang mở (tối đa 1 hedge/bot; không pyramiding,
   không mở lại cho tới khi có một lần xác nhận mới sau lần đóng trước).

### 4.2 Hedge cái gì, bao nhiêu

- **Mã duy nhất:** BTCUSDT perpetual. V1 không hedge altcoin.
- **Quy mô:** `hedge_pct` × equity tại thời điểm mở (đề xuất lưới
  {25%, 50%}, xem §8). Notional cố định lúc mở; không tăng quy mô khi
  equity biến động, chỉ đóng/mở lại theo tín hiệu.
- **Đòn bẩy:** 1x, cố định bằng hằng số trong code, **không phải tham
  số grid** (không dò đòn bẩy). Isolated margin.
- **Giới hạn cứng:** notional hedge ≤ 50% equity; không có ngoại lệ.

### 4.3 Khi nào đóng hedge

Đóng toàn bộ khi **bất kỳ** điều kiện nào xảy ra trước (đóng theo thứ tự
ưu tiên: stop → reclaim → dừng bot):

1. **Hedge stop — cắt lỗ short:** mark price ≥ entry × (1 +
   `hedge_stop_pct`), đề xuất `hedge_stop_pct` = 10%. Đây là phòng vệ
   short squeeze: short thua khi BTC tăng, và BTC có thể tăng 10% trong
   vài ngày ngay trong bear market. Trong backtest, stop được kiểm tra ở
   mỗi bar và khớp ở open của bar sau (cùng execution model `next_open`
   hiện tại — ghi rõ đây là xấp xỉ: live sẽ dùng mark price intra-day,
   xem §7).
2. **Regime reclaim — thoát nhanh, không cần xác nhận:** BTC daily close
   ≥ SMA200 → đóng ngay phiên đó. Bất đối xứng cố ý: vào chậm (3 phiên
   xác nhận), ra nhanh (1 phiên) — vì phía short chịu rủi ro squeeze,
   còn phía long khi reclaim thì rotation sẽ tự mở lại longs ở kỳ
   rebalance sau.
3. **Bot dừng / relink research / đóng tay:** đóng hedge như một phần
   của quy trình dừng bot (không để hedge mồ côi chạy sau khi bot đã
   dừng).

### 4.4 Ví dụ chạy qua lịch sử (minh họa, chưa phải backtest)

Fold 1 (08/02–18/05/2022): BTC dưới SMA200 100/100 ngày → hedge mở sau
3 phiên xác nhận, giữ suốt cửa sổ, đóng khi reclaim (ngoài cửa sổ). Fold
4 (05/12/2022–14/03/2023): BTC dưới SMA200 39/100 ngày đầu cửa sổ rồi
reclaim → hedge chỉ mở ở đoạn đầu, đóng khi reclaim; phần còn lại của
fold chạy long như R2b. Chính đoạn này là rủi ro lớn nhất của thiết kế
(xem §5.3 và §9).

## 5. Đo lường cơ hội — số thật, tính trên cùng dữ liệu với R2b

Các số dưới đây do Peter tính ngày 2026-12-10 trên Oregon, từ cache
Binance spot 1d (`/tmp/quanttrade-deflated-sharpe/BTCUSDT-1d-2021-01-01-2026-12-09.json`,
cùng `data_sha256` với R2b) và cache funding BTC (`funding-BTCUSDT-2021-01-01-to-2026-12-10.json`,
6.480 prints). Cửa sổ fold được tái tạo bằng đúng công thức
`fold_starts` của `walk_forward.py` (train 300 / test 100, trừ 365 bar
holdout) — tái tạo cho ra đúng 15 fold và đúng 100/100 ngày dưới SMA200
ở fold 1–3 như plan vòng 3 đã kiểm chứng, nên cửa sổ là đáng tin.
**Đây là ước lượng thô close-to-close, chưa trừ phí/funding/slippage,
chưa tính độ trễ xác nhận 3 phiên và stop — backtest thật ở §6 mới là
số quyết định.**

### 5.1 Ba fold phẳng: short BTC lãi bao nhiêu?

| Fold | Cửa sổ test | BTC close-to-close | Ngày dưới SMA200 | Short 50% notional (1x, gross) | Short 25% (gross) |
|---|---|---|---|---|---|
| 1 | 08/02 → 18/05/2022 | −34.50% | 100/100 | **+17.25%** vốn | +8.63% |
| 2 | 19/05 → 26/08/2022 | −29.51% | 100/100 | **+14.76%** | +7.38% |
| 3 | 27/08 → 04/12/2022 | −15.49% | 100/100 | **+7.75%** | +3.87% |

Đọc: **chỉ cần hedge 25% vốn cũng đủ lật cả 3 fold phẳng thành lãi
(gross), trước cả phí.** Không cần hedge 50% để đạt mục tiêu 1 — 50%
chỉ tăng biên an toàn và tăng cả rủi ro ở các fold khác (§5.3).

### 5.2 Funding: tailwind nhỏ, không phải chi phí chính

Tổng funding rate 8h trong mỗi cửa sổ fold (300 prints/cửa sổ):

| Fold | Σ funding rate / 100 ngày | Short nhận về ở notional 50% | Ghi chú |
|---|---|---|---|
| 1 | +1.16% | **+0.58%** vốn | funding dương → short được trả |
| 2 | +1.37% | **+0.68%** | |
| 3 | +0.71% | **+0.36%** | |
| Toàn bộ 2021–2026 | trung bình +0.0097%/8h; 86.1% prints dương | | funding thường dương |

Kết luận: trong các cửa sổ cần hedge, funding **cộng thêm** ~+0.4–0.7%
vốn ở notional 50%, không trừ đi. Nhưng đây là trung bình — funding có
thể âm mạnh trong squeeze ngắn hạn, nên backtest vẫn phải tính funding
từng print thật (§6), không được bỏ qua hay lấy trung bình.

### 5.3 Rủi ro lớn nhất của cơ chế: hedge "ăn" mất fold đang thắng

Hedge chỉ mở khi BTC < SMA200 — nhưng nhiều fold đang thắng cũng có
những đoạn BTC dưới SMA200:

| Fold | Kết quả R2b | BTC cả cửa sổ | Ngày dưới SMA200 | Nguy cơ |
|---|---|---|---|---|
| 0 | thắng +18.20% | −29.13% | 47/100 | hedge mở ở nửa đầu, có thể ăn lãi |
| **4** | **thắng +3.49% (mong manh nhất)** | **+44.22%** | **39/100** | **hedge mở đúng đoạn đáy rồi BTC hồi +44% — nếu stop 10% không kịp cắt hoặc hedge giữ quá lâu, fold 4 lật thành lỗ** |
| 7 | thắng +188% | +74.13% | 15/100 | ít ngày dưới SMA → ít ảnh hưởng |
| 10 | lỗ −33.92% | +1.28% | 64/100 | hedge có thể cứu một phần |
| 12 | thắng +15.32% | +16.62% | 35/100 | hedge có thể ăn lãi |
| 14 | lỗ −14.57% | −16.71% | 40/100 | hedge có thể cứu một phần |

**Đây là lý do bản thiết kế có xác nhận 3 phiên + stop 10% + thoát
nhanh khi reclaim:** cả ba đều nhằm giảm thời gian hedge sống trong các
fold hồi phục như fold 4. Nhưng không có lập luận nào thay được backtest:
vòng nghiên cứu 4 phải báo cáo **return từng fold của ứng viên hedge so
với R2b, fold-by-fold** — đặc biệt fold 4 và fold 12 — và ứng viên nào
lật ngược một fold đang thắng thì fail, dù tổng Sharpe có cao hơn.

### 5.4 Holdout 2026

12/2025–07/2026 bot đứng ngoài tiền mặt 8 tháng (BTC dưới SMA200) —
đó chính là đoạn hedge sẽ mở. Plan vòng 3 không ghi BTC return đoạn này
nên bản thiết kế **không ước lượng** holdout của hedge; backtest vòng 4
sẽ đo. Tiêu chí holdout giữ nguyên như vòng 3: không thảm hơn R2b
(−20.67%).

## 6. Thay đổi cần ở backtest layer

Nguyên tắc: **hedge là một vị thế riêng, sổ cái riêng, không trộn vào
sổ cái long.** Mọi thay đổi dưới đây đều nằm trong `backend/` + runner
offline; không đổi `walk_forward.verdict` hay gate (xem §8).

1. **Schema (`backend/schemas.py`) — `RotationRequest` thêm block
   `hedge` (optional, mặc định tắt):**
   - `enabled: bool = False`; `hedge_pct: Decimal` (0 < pct ≤ 0.5);
     `hedge_confirm_bars: int` (≥ 1); `hedge_stop_pct: Decimal`
     (đề xuất 0.10); `hedge_symbol: Literal["BTCUSDT"]` (v1 cố định
     BTCUSDT).
   - Validator: hedge bật thì bắt buộc `regime_sma` (hedge chỉ có nghĩa
     khi có regime); `hedge_symbol` phải nằm trong `symbols`;
     `hedge_pct` ≤ 0.5 là giới hạn cứng ở schema, không chỉ ở doc.
   - `rotation_parameter_grid`: cho thêm key `hedge_pct`,
     `hedge_confirm_bars` (vẫn giữ cap 24 combinations).
2. **Engine (`backend/rotation.py`):**
   - `_simulate_core` thêm máy trạng thái hedge: `hedge_notional`,
     `hedge_entry_price`, `hedge_open_index`, funding tích lũy.
     Hedge chỉ được xét ở các bar rebalance (cùng nhịp với `_select`)
     để giữ nhịp quyết định nhất quán; stop được kiểm tra ở mọi bar
     (khớp ở open bar sau, như execution model hiện tại).
   - Mở: regime bearish đủ `hedge_confirm_bars` phiên liên tiếp + không
     còn long + chưa có hedge → SELL mở short ở open bar sau, notional =
     `hedge_pct` × equity lúc mở, đòn bẩy 1x (margin = notional).
   - Đóng: reclaim (close ≥ SMA200) hoặc stop (giá ≥ entry × 1.10)
     → BUY đóng short ở open bar sau.
   - Equity curve = cash + giá trị longs + P&L short chưa thực hiện +
     funding đã nhận/trả. Funding: cộng/trừ `notional × rate` ở mỗi
     print funding 8h trong lúc short mở, dùng dữ liệu funding thật
     (runner đã fetch được; `rotation._prepare` cần nhận thêm funding
     series của BTC — hiện bar rotation không mang funding, phải
     plumbing thêm).
   - Fills: ghi fill hedge với `side` SELL (mở) / BUY (đóng) và marker
     riêng (ví dụ `kind="hedge_open"` / `"hedge_close"`) để tách khỏi
     fills long khi tính `trade_returns`/win rate.
   - Phí: **không dùng lại fee spot 0.001 một cách mù quáng.** Thêm
     tham số `futures_fee_rate` (taker) cho leg hedge; giá trị mặc định
     lấy từ biểu phí futures thật của Binance và được xác nhận ở thời
     điểm implement. Slippage giữ 5 bps như hiện tại. Cost scan vòng 4
     phải chạy cả với phí futures (vòng 1–3 ghi `cost_scenarios:
     "not_run"` — vòng 4 không được bỏ qua với leg mới).
   - `RotationReport`: thêm trường hedge (`hedge_fills`,
     `hedge_realized_pnl`, `hedge_funding_pnl`,
     `hedge_max_adverse_excursion_pct`, `hedge_bars_open`) để report
     vòng 4 đọc được.
   - `walk_forward_rotation`: không đổi logic chọn tham số theo fold;
     tham số hedge được freeze theo mode (hòa thì lấy fold muộn nhất)
     như `period` hôm nay. Train-bars tối thiểu: hedge không thêm
     warm-up ngoài `regime_sma` (đã có quy tắc train ≥ 2× indicator dài
     nhất).
3. **Runner offline (`scripts/research_deflated_sharpe.py`):**
   `run_rotation_variant` nhận thêm cấu hình hedge; fetch funding BTC
   cho toàn bộ khoảng nghiên cứu (đã có `fetch_funding`); manifest ghi
   thêm `hedge` config + `funding_sha256` (hash dữ liệu funding) để tái
   hiện được.
4. **Test (viết cùng code, sau khi duyệt):** unit test cho mở hedge
   (đủ xác nhận), không mở (thiếu 1 phiên), đóng khi reclaim, cắt khi
   stop, funding cộng/trừ đúng dấu, hedge không bao giờ mở cùng long,
   notional không vượt 50%; walk-forward test trên dữ liệu nhỏ cho thấy
   fold phẳng lật lãi và fold thắng giữ nguyên.

## 7. Thay đổi cần ở execution layer

Thứ tự bắt buộc: **backtest trước (§6) → paper bot → futures testnet
bot.** Không bỏ qua bước nào. Mỗi bước chỉ làm sau khi bước trước đạt
tiêu chí của nó.

### 7.1 Paper bot (không cần key futures)

- `bots._decide_rotation`: thêm nhánh hedge. Khi bearish-đủ-xác-nhận →
  tạo intent SELL với `detail="hedge_open"`; khi reclaim/stop → intent
  BUY `detail="hedge_close"`. Intent vẫn dùng action BUY/SELL (DB
  check constraint không đổi) nhưng phân biệt bằng `market="futures"`
  (cột `market` đã có trên intents) + `detail`.
- State bot: thêm `state.hedge = {symbol, side: "SHORT", notional,
  entry_price, opened_at, margin}` — **tách khỏi `state.positions`**
  (positions vẫn chỉ là long). `position_qty` vẫn giữ 0 với rotation.
- Paper ledger mô phỏng short: P&L theo giá đóng cửa + funding 8h từ
  bảng `funding_rates` (đã có dữ liệu). Paper là nơi kiểm chứng logic
  đóng/mở + stop trước khi chạm tới sàn thật.
- `_execute` (paper): leg hedge không đi qua `trading._place_order`
  spot; cần nhánh paper riêng cho market=futures (không sửa đường spot).

### 7.2 Futures testnet bot (cần key mới, Lam tạo)

- **Adapter mới, tách biệt:** `BinanceFuturesAdapter` (module mới,
  không sửa `BinanceSpotAdapter`): base
  `https://testnet.binancefuture.com`, HMAC signing theo cùng pattern,
  endpoints `/fapi/v1/exchangeInfo`, `/fapi/v1/order`,
  `/fapi/v2/account`, `/fapi/v2/positionRisk`, `/fapi/v1/leverage`
  (set 1x lúc mở). Constructor phải từ chối `fapi.binance.com` khi
  không ở chế độ live-futures — và **chế độ live-futures không tồn tại
  trong thiết kế này** (xem §11).
- **Credentials mới, tách biệt:** env
  `QT_BINANCE_FUTURES_TESTNET_API_KEY/SECRET` + entry Secrets Manager
  mới + hàng `exchange_credentials` mới dưới sandbox value mới (ví dụ
  `futures-testnet`); `exchange.sandbox()`/`sandbox_url()` mở rộng.
  Key futures **chỉ có quyền futures, không rút tiền, giới hạn IP**;
  không bao giờ dùng key spot để gọi futures.
- **`live.place_order` thêm đường futures:** mở short = SELL (không
  `reduce_only`), đóng short = BUY với `reduceOnly=true`; `positionSide`
  một chiều (one-way mode — không dùng hedge mode hai chiều của Binance
  để tránh nhầm lẫn). `reduce_only` hiện tại (SELL ≤ vị thế long) không
  áp dụng cho leg hedge — cần nhánh riêng, không sửa logic spot.
- **Đối soát vị thế:** sau mỗi lệnh hedge, poll
  `/fapi/v2/positionRisk` để xác nhận vị thế thật trên sàn khớp với
  `state.hedge`; lệch → dừng hedge + halt theo cơ chế halt đã có trong
  `live.py`. Số dư futures (margin balance) đọc từ `/fapi/v2/account`,
  không dùng `_holdings` spot.
- **Stop:** stop 10% được thực thi bằng lệnh điều kiện trên sàn
  (STOP_MARKET đóng short) thay vì chỉ kiểm tra ở tick phút — vì bot
  tick theo nến 1d, một cú squeeze trong ngày có thể vượt stop trước khi
  bot kịp quyết định. Chi tiết loại lệnh + `workingType` (mark price)
  quyết ở lúc implement.
- **Rủi ro vận hành mới:** hai adapter, hai số dư, hai loại vị thế —
  mọi log/event phải ghi rõ `market=spot|futures` để không bao giờ nhầm
  một lệnh futures thành lệnh spot khi đọc lại.

### 7.3 Không làm

- Không mainnet/live futures: không code path, không env, không ack.
  Venue `live` vẫn bị chặn với rotation (ADR 029).
- Không margin spot, không short altcoin, không đòn bẩy > 1x (v1).
- Không đổi `BinanceSpotAdapter`, `trading._place_order` spot, hay
  đường SELL long hiện tại.

## 8. Ảnh hưởng tới research gate, verdict, trials

- **Không đổi luật.** Verdict "good" (OOS Sharpe > 0, efficiency ≥ 0.5,
  đa số fold lãi), ngưỡng deflated 0.6, thứ tự kiểm tra trong
  `research_approval_detail` — tất cả giữ nguyên. Hedge chỉ là một cấu
  hình rotation mới, không phải luật mới. Việc nới luật để "chống crash
  được ưu tiên hơn đếm fold" (xung đột thước đo đã nêu ở vòng 3, mục 4)
  vẫn là quyết định riêng của Lam, không nằm trong thiết kế này.
- **Trials tiếp tục từ N=56, không reset.** Vòng nghiên cứu 4 (plan
  riêng, viết sau khi duyệt thiết kế) đăng ký trước các ứng viên hedge.
  Bản phác thảo — chưa phải đăng ký chính thức:
  | ID | Ứng viên (base = R2b) | Trials mới | N tích lũy |
  |---|---|---|---|
  | H1 | hedge 25%, confirm 1 phiên | 1 | 57 |
  | H2 | hedge 25%, confirm 3 phiên | 1 | 58 |
  | H3 | hedge 50%, confirm 1 phiên | 1 | 59 |
  | H4 | hedge 50%, confirm 3 phiên | 1 | 60 |
  `period` freeze ở 60 (giá trị frozen của R2b offline) để mỗi ứng viên
  chỉ tốn 1 trial — đây là lựa chọn tiết kiệm trials có chủ ý, phải ghi
  rõ trong plan vòng 4; phương án dò lại `period` [20, 60] sẽ tốn 8
  trials (N→64), xem quyết định D5 (§10). `hedge_stop_pct` = 10% cố
  định trong cả 4 ứng viên (không dò stop — mỗi giá trị stop thêm là
  trial mới).
- **Tiêu chí đậu vòng 4 (giữ như vòng 3):** verdict "good" + deflated
  ≥ 0.6 ở N tích lũy của chính ứng viên + holdout ≥ −20.67% (không thảm
  hơn R2b). Thêm tiêu chí phụ bắt buộc từ §5.3: **không fold nào đang
  thắng bị lật thành lỗ** — báo cáo fold-by-fold so với R2b.
- **Lưu ý về deflated:** leg short thêm một dòng return mới nên
  `sharpe_variance` (trial variance) sẽ thay đổi; deflated phải tính lại
  ở N mới, không so trực tiếp 74.56% của R2b ở N=38 với số của H ở
  N=57–60. Runner đã tính đúng theo N tích lũy; chỉ cần không ai "quên"
  cộng trials.

## 9. Rủi ro lớn nhất + cách giảm

| # | Rủi ro | Mức độ | Giảm thiểu trong thiết kế |
|---|---|---|---|
| R1 | **Short squeeze** — BTC tăng mạnh trong lúc short mở (ví dụ +20% trong vài ngày ngay trong bear) | Cao | Đòn bẩy 1x; notional ≤ 50%; stop 10% bằng lệnh điều kiện trên sàn (mark price); thoát nhanh khi reclaim; chỉ 1 hedge tại một thời điểm. |
| R2 | **Hedge ăn mất fold đang thắng** — đặc biệt fold 4 (+3.49%, 39/100 ngày dưới SMA200) | Cao | Xác nhận 3 phiên (vào chậm); thoát ngay khi reclaim; tiêu chí phụ vòng 4: không lật ngược fold thắng nào; lưới hedge_pct có cả 25% (ít xâm lấn hơn 50%). |
| R3 | **Funding đảo chiều âm** — short phải trả funding trong squeeze | Trung bình | Mô hình hóa funding thật từng print trong backtest (§6); số đo §5.2 cho thấy funding thường dương, nhưng backtest là bằng chứng duy nhất được chấp nhận. |
| R4 | **Whipsaw quanh SMA200** — mở/đóng liên tục, phí ăn hết lãi | Trung bình | Xác nhận 3 phiên khi vào; thoát 1 phiên khi ra (bất đối xứng có chủ ý); backtest báo số fills hedge — ứng viên nào fills bùng nổ thì fail. |
| R5 | **Basis mark/spot** — backtest dùng close spot, live dùng mark price của perp | Trung bình | Ghi rõ là xấp xỉ trong doc; stop dùng mark price; paper bot chạy trước để đo độ lệch thực tế trước khi lên testnet. |
| R6 | **Lỗi đối soát hai venue** — vị thế futures trên sàn lệch với `state.hedge` | Trung bình | Poll `positionRisk` sau mỗi lệnh; lệch → halt hedge; log ghi rõ market; adapter tách biệt, không chia sẻ state với spot. |
| R7 | **Key/scope mới** — key futures có quyền giao dịch phái sinh | Trung bình | Key testnet riêng, chỉ quyền futures, không rút tiền, giới hạn IP; không dùng chung key spot; mainnet futures không tồn tại trong thiết kế. |
| R8 | **Testnet ≠ mainnet** — thanh khoản, funding, trượt giá trên testnet khác mainnet | Thấp (v1) | V1 chỉ tới testnet; không suy luận từ testnet sang mainnet; live futures cần quyết định + thiết kế riêng sau. |
| R9 | **Gap qua stop** — BTC tăng > 10% qua đêm, stop khớp tệ hơn 10% | Thấp | 1x + isolated margin: mất mát tối đa vẫn bị chặn ở margin đã post + notional 50%; không dùng đòn bẩy nên không có cascade liquidation. |

## 10. Các phương án đã cân nhắc và loại

| Phương án | Vì sao loại (lý do từ dữ liệu/code, không phải cảm tính) |
|---|---|
| **Short bằng spot margin (borrow rồi bán)** | Không có trên spot testnet (`/sapi/*` không dùng được; hệ không có code margin nào). Borrow còn thêm lãi vay chưa có dữ liệu trong repo. Đường cụt — không thử. |
| **Short mã yếu nhất thay vì BTC** | Tín hiệu regime là BTC; short alt thêm basis risk (alt có thể tăng trong khi BTC rơi) và nhân 10 lần bề mặt vận hành (funding từng mã, filters từng mã). Nếu hedge BTC đã đủ lật fold thì không cần phức tạp hơn. Ghi lại làm hướng v2, chỉ sau khi v1 chạy. |
| **Giữ nguyên cash (status quo)** | Chính là thứ làm 3 fold phẳng bằng 0 theo cấu trúc. Vòng 3 đã chứng minh không lever long-only nào chạm được tới chúng. |
| **Regime SMA nhanh hơn (50/100), long-only** | Hướng 2 trong report vòng 3 — vẫn long-only nên vẫn 0 ở các fold mà BTC dưới SMA nhanh cả cửa sổ; chỉ đổi *khi nào* được giao dịch trong bear, không tạo ra lãi trong bear. Có thể thử ở vòng sau, không phải thay thế hedge. |
| **Inverse token (BTCDOWN)** | Không có trong universe 10 mã, không có dữ liệu backtest trong repo, decay theo thời gian nắm giữ, không khớp với cơ chế rebalance 7 ngày. |
| **Options / put** | Không có venue, không có dữ liệu giá options trong hệ, không có code định giá. Ngoài phạm vi hoàn toàn. |
| **Overlay: giữ long + short BTC cùng lúc** | Longs ở regime xấu đã bị chính filter kết luận là không có edge; giữ chúng chỉ để "đa dạng hóa" là chống lại logic của filter. Thêm netting long/short vào cả backtest lẫn execution trong v1. Hoãn sang v2 nếu v1 chứng minh hedge đơn lẻ hoạt động. |
| **Đòn bẩy > 1x cho hedge** | Tăng lãi nhưng tăng đúng thứ giết short: liquidation + squeeze. Mục tiêu chỉ là lật 1 fold (cần +~4–9% ở 25% notional), không cần đòn bẩy. 1x là giới hạn thiết kế, không phải tham số. |

## 11. Quyết định cần Lam chốt (trước khi viết code)

| # | Quyết định | Đề xuất trong bản này | Phương án khác |
|---|---|---|---|
| D1 | Hedge bằng gì | Short BTCUSDT perpetual 1x | Short mã yếu nhất (v2) |
| D2 | Đòn bẩy | 1x cố định, không dò | — (không đề xuất > 1x) |
| D3 | Quy mô hedge | Lưới {25%, 50%} vốn | Chỉ 25% (an toàn hơn, 4 → 2 ứng viên) |
| D4 | Xác nhận mở | Lưới {1, 3} phiên | Chỉ 3 phiên |
| D5 | `period` vòng 4 | Freeze 60 (4 trials, N→60) | Dò lại [20, 60] (8 trials, N→64) |
| D6 | Stop | 10% adverse, lệnh điều kiện trên sàn | 15% (chịu whipsaw hơn) / 5% (cắt sớm hơn) |
| D7 | Môi trường testnet | Futures Testnet riêng + key riêng | Demo hợp nhất (cần kiểm chứng trước) |
| D8 | Phạm vi | Paper → futures testnet; **live futures ngoài phạm vi** | — (live cần quyết định riêng sau) |

## 12. Lộ trình sau khi duyệt (không làm trong task này)

1. **Vòng 4 (research, plan riêng):** đăng ký trước H1–H4 (§8), chạy
   backtest + holdout + cost scan với phí futures, báo cáo fold-by-fold
   so với R2b. Chỉ đi tiếp khi có ứng viên đậu cả 3 tiêu chí + không lật
   fold thắng.
2. **Code backtest (§6)** trên nhánh riêng, test xanh, merge sau khi
   Lam duyệt kết quả vòng 4.
3. **Paper bot hedge:** chạy paper trước, kiểm chứng logic mở/đóng/stop
   và funding ledger.
4. **Futures testnet:** Lam tạo tài khoản + key futures testnet (việc
   tay, không ai khác làm thay được); code adapter + credentials; kiểm
   chứng kết nối từ Oregon; bot testnet với notional nhỏ.
5. **Live futures:** không nằm trong lộ trình này — cần quyết định riêng
   của Lam sau khi testnet chạy ổn, kèm thiết kế rủi ro riêng.

## Phụ lục A — Bằng chứng code (main `e7459e8`)

- `backend/exchange.py:116` — `BinanceSpotAdapter`, chỉ `/api/v3/*`.
- `backend/market.py:19-21` — `MARKET = "spot"`; `:117-128` —
  `fetch_funding` public fapi, chỉ dữ liệu.
- `backend/rotation.py` — `_select` về cash khi BTC < SMA200;
  `_simulate_core` kẹp SELL ở 0 (long-only).
- `backend/bots.py:184-209` — `_decide_rotation`; `:293` DB check
  intents BUY/SELL (`backend/database.py:293`).
- `backend/walk_forward.py` — `verdict()`,
  `RESEARCH_APPROVAL_MIN_DEFLATED_SHARPE = 0.6`,
  `research_approval_detail()`.
- `backend/schemas.py:884` — `rotation_parameter_grid` (chỉ
  period/top_k/rebalance_bars); `:795` — `RotationRequest`.
- `backend/live.py:492` — `place_order` MARKET-dưới-dạng-LIMIT-IOC;
  `:38` — `MAX_PRICE_DEVIATION_PCT = 5`.
- `backend/credentials.py` — key per-user AES-256-GCM, sandbox testnet/demo.
- `.adr/029-rotation-bots.md` — rotation bots, testnet mode, research gate.
- `.adr/028-research-lab-manifest-deflated-sharpe.md` — gate 0.6, trials.
- `scripts/research_deflated_sharpe.py` — runner vòng 1–3, `fetch_funding`,
  N tích lũy 56 sau vòng 3.

## Phụ lục B — Nguồn ngoài (kiểm chứng 2026-12-10)

- Binance Futures Testnet base URL `https://testnet.binancefuture.com`,
  key riêng với spot testnet:
  <https://pkg.go.dev/github.com/cploutarchou/crypto-sdk-suite/binance/futures/constants>
- Binance Demo (11/2025): một key cho spot + USDT-M futures, margin
  KHÔNG có trong demo; legacy testnets tách riêng:
  <https://docs.cadenza.algo724.com/docs/guide/venues/binance/demo/>
- Funding Binance: mặc định mỗi 8 giờ (00:00/08:00/16:00 UTC), long trả
  short khi rate dương, Binance không thu phí funding:
  <https://www.binance.com/en-AE/support/faq/detail/360033525031>
- Spot testnet `/sapi/*` được ghi chú là không hỗ trợ (bên thứ ba, cần
  xác nhận lại với docs Binance ở lúc implement):
  <https://cljdoc.org/d/io.github.ugurbay/binance-clj/1.0.3/doc/known-limitations>
