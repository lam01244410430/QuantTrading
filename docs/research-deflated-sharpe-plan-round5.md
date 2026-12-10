# Plan nghiên cứu đợt 5: sửa cơ chế thoát hedge — fold 4 lật (pre-register)

Ngày đăng ký: 2026-12-10. Nhánh: `research/round5-hedge-exit` (tách từ
`feat/short-hedge-backtest`, head `19170a9` — giữ lại code hedge vòng 4,
không làm lại từ main). Lam duyệt 2026-12-10 23:34 CST: **GIỮ tiêu chí phụ,
không nới luật** — hướng kỹ thuật vòng này nhắm đúng cơ chế thoát hedge đã
xác minh ở vòng 4 (xem `docs/research-deflated-sharpe-results-round4.md`
mục "Hướng tiếp theo" điểm 2: (a) đóng sớm hơn khi giá hồi, (b) overlay giữ
long cùng short theo thiết kế §10 đã hoãn sang v2, (c) stop chặt hơn 10%).

Gate: deflated-Sharpe probability ≥ **0.6**
(`RESEARCH_APPROVAL_MIN_DEFLATED_SHARPE` trong `backend/walk_forward.py`).
Verdict "good" cần OOS Sharpe > 0, efficiency ≥ 0.5, VÀ đa số fold có lãi
(≥ 8/15). **Cả hai đều phải đậu, cộng tiêu chí holdout và tiêu chí phụ
fold-by-fold dưới đây.** Không đổi ngưỡng gate, không nới luật verdict,
không merge main, không deploy, không tạo bot, không giao dịch futures thật,
không đọc hay dùng key futures (vòng này chỉ backtest offline).

Đợt 4 kết thúc ở **N = 60** (xem
`docs/research-deflated-sharpe-results-round4.md`). Đợt 5 chạy 4 ứng viên,
+4 trials, N cuối **64**. Quy ước ID: chữ cái tiếp sau H là **I** — các ứng
viên vòng này là **I1…I4** (nối chuỗi C0→R→H→I; xem `summary.json`).

## Phân tích trước — đã xác minh bằng engine thật, KHÔNG phải trial

Trước khi đăng ký ứng viên, mổ lại fold 4 bằng cách chạy lại
`walk_forward_rotation` cho H1 và R2b trên dữ liệu cache thật (script phân
tích `/tmp/r5-fold4.py`, `/tmp/r5-trough.py` trên Oregon — phân tích lại các
run đã có, không tính trial). Kết quả làm rõ cơ chế lật fold 4, và nó khác
một phần với cách diễn đạt gọn trong report vòng 4:

- **Fold 4 (05/12/2022–15/03/2023): H1 −8.79%, R2b +3.49%.** Thay đổi equity
  tuyệt đối trong cửa sổ: H1 −1.199,90 USDT (13.645,82 → 12.445,93), R2b
  +412,97 USDT (11.820,36 → 12.233,33). Khoảng cách cần giải thích:
  **−1.612,87 USDT.**
- **Hedge chỉ đóng góp −158,61 USDT trong cửa sổ (~10% khoảng cách).**
  Short 2022 (mở 03/01/2022, entry 47.262,54, notional 2.919,08) có lãi chưa
  thực hiện +1.862,58 USDT ở đầu fold 4 (BTC close 04/12/2022: 17.105,70);
  đóng 14/01/2023 ở 19.939,98, lãi thực hiện +1.686,91 — tức **nhả lại
  −175,67**, cộng funding trong cửa sổ +17,06. Short vẫn lãi ròng khi đóng;
  nó chỉ nhả lại một phần lãi, không lỗ.
- **Chân long đóng góp −1.041,29 USDT ở H1, so với +412,97 USDT ở R2b
  (~90% khoảng cách).** Nguyên nhân đã xác minh: **fold 4 của R2b chọn
  period 20, còn H1 bị freeze period 60** (grid vòng 4 chỉ có `[60]`).
  Long của R2b (period 20) xoay SOL/AVAX → ADA → TRX → LINK → BTC và lãi;
  long của H1 (period 60) mua SOL 23,59 + ETH 1.577,73 ngày 16/01/2023 rồi
  giữ SOL/AVAX rơi vào tháng 3 (SOL 23,59 → 20,41; AVAX 17,98 → 16,46).
- **Hedge KHÔNG chặn lệnh long trong code.** Lệnh BUY long đầu tiên của H1
  là 16/01/2023, cùng ngày với R2b — cả hai đều bị regime filter
  (`_select` trả về rỗng khi BTC close < SMA200) chặn cho tới khi reclaim
  13/01/2023, không phải bị hedge chặn. Cái hedge làm trong fold 4 chỉ là
  nhả lại −175,67 USDT lãi trong khi BTC hồi 17,1k → 19,9k.
- **Hệ quả trung thực, đăng ký trước khi chạy số: sửa riêng cơ chế thoát
  hedge chỉ di chuyển được ~±1–2 điểm % ở fold 4** (toàn bộ phần nhả lại
  từ đáy tới reclaim chỉ ~+268 USDT nếu đóng đúng đáy; xem dưới). **Cả 4
  ứng viên vòng này đều CÓ THỂ vẫn fail tiêu chí phụ**, vì số hạng chi phối
  là chân long period 60 — một confound của việc freeze period, không phải
  của cơ chế thoát. Vòng 5 vẫn chạy đúng như đã duyệt: nó đo chính xác mỗi
  cơ chế thoát di chuyển fold 4 (và các fold khác) bao nhiêu, thay vì đoán.
  **Câu hỏi về confound period (bỏ freeze period cho ứng viên hedge để
  chân long chọn tham số như R2b) là việc của vòng 6, cần Lam duyệt riêng —
  KHÔNG lén đưa vào vòng này.**
- **Đáy và nhịp hồi của short 2022 (đã xác minh):** close thấp nhất kể từ
  khi mở: **15.781,29 ngày 21/11/2022**. Close đầu tiên ≥ đáy × 1,05
  (16.570,35): **23/11/2022 (16.603,11)** — trước cả khi fold 4 bắt đầu.
  ≥ đáy × 1,10 (17.359,42): **13/12/2022 (17.774,70)**. ≥ đáy × 1,15:
  12/01/2023 (18.846,62). ≥ đáy × 1,20: 13/01/2023 (19.930,01) — chính là
  phiên reclaim. Đóng ở đáy × 1,10 thay vì reclaim tiết kiệm ~+134 USDT
  trên vị thế này; đóng ở đáy × 1,05 tiết kiệm ~+206 USDT — nhưng sau khi
  đóng sớm, short MỚI có thể mở lại ở bar rebalance tiếp theo (BTC vẫn
  dưới SMA200, không còn long), nên hiệu ứng ròng phải đo bằng engine,
  không tính tay.
- **Stop 10% không bao giờ chạm tới short 2022: MAE của vị thế này chỉ
  +1,96%** (high cao nhất kể từ khi mở: 48.189,84 so với entry 47.262,54).
  Vì vậy stop chặt hơn (5%) cũng KHÔNG đổi gì ở short 2022 — nó chỉ tác
  động tới các short whipsaw: 2 short ở fold 6 (mở ~26.041/25.792, đóng
  ~27.730/27.508 — đi ngược +6,5%/+6,7%) đều vượt ngưỡng 5%.
- **Overlay có dữ liệu để thử:** khi BTC dưới SMA200 trong tháng 12/2022,
  vẫn có mã momentum 60 ngày dương — DOGE +59,95% và BNB +0,49% ngày
  05/12/2022; DOGE +20,04% ngày 19/12/2022; ETH +1,62% ngày 09/01/2023.
  Tức là nếu regime gate được nới khi hedge đang mở, hệ ĐÃ có mã để mua
  (hedged long) ngay trong tháng 12, thay vì ngồi cash. Hướng của hiệu ứng
  thì chưa rõ — DOGE đã qua đỉnh momentum (giá rơi từ tháng 12 tới tháng
  3) — nên đây là phép thử thật, không phải sửa chắc chắn.

## Cơ chế hedge hiện tại (vòng 4, giữ nguyên trừ phần thoát)

- Short **BTCUSDT USDⓈ-M perpetual duy nhất, đòn bẩy 1x, isolated margin**,
  notional = `hedge_pct` × equity lúc mở, tối đa 1 hedge, không pyramiding.
- **Mở:** BTC close < SMA200 trong `hedge_confirm_bars` phiên liên tiếp
  (xét ở bar rebalance, khớp ở open bar sau), chỉ khi không còn vị thế long.
- **Đóng (hiện tại):** stop — giá cao nhất trong ngày ≥ entry ×
  (1 + `hedge_stop_pct`), kiểm tra ở mọi bar, khớp ở open bar sau; hoặc
  reclaim — BTC daily close ≥ SMA200 → đóng ngay phiên đó.
- **Phí futures thật:** taker **0.0005**. Slippage 5 bps như leg spot.
  **Funding thật:** từng print funding 8h của BTCUSDT từ archive công khai
  của Binance; short nhận funding khi rate > 0, trả khi rate < 0.

## Kỷ luật (kế thừa đợt 1–4)

- Chỉ thử đúng các ứng viên đăng ký trước dưới đây (tối đa 4 ứng viên,
  4 trials mới). Không thêm ứng viên giữa chừng; muốn thêm thì ghi thêm
  hàng, cộng trial, nêu lý do — không giấu.
- Mọi ứng viên đều tính vào N, kể cả ứng viên thất bại, kể cả ứng viên chỉ
  chạy một phần. Không reset N. Không cherry-pick: báo cáo đủ cả ứng viên
  qua và không qua. Số nào chưa chạy được thì ghi "chưa chạy + lý do",
  không điền số ước lượng, không dùng dữ liệu SYNTH.
- Không dò thêm `period` (freeze 60), `regime_sma` (giữ 200), `top_k`,
  `weighting`, `feature`, `hedge_pct` (giữ 25%), `hedge_confirm_bars`
  (giữ 1). Vòng 4 đã chứng minh confirm 1 ≈ 3 và 25% vs 50% gần như không
  đổi kết quả — không vặn tiếp hai cần gạt đó. Mỗi giá trị dò thêm là trial
  mới — không dò lén.

## Giao thức chung (giống đợt 2–4)

- Nguồn: Binance Spot public klines `https://data-api.binance.vision/api/v3/klines`
  (không cần key, không lệnh thật), chỉ nến đã đóng. Rotation 10 symbol như
  C9/R2b (BTC/ETH/BNB/SOL/XRP/DOGE/ADA/TRX/LINK/AVAX, 1d, 2021-01-01 →
  2026-12-08). `data_sha256` phải giống hệt R2b để so sánh trực tiếp được.
- Chi phí leg spot: fee 0.001, slippage 5 bps, vốn 10.000 USDT, allocation
  100%, objective `sharpe`. Walk-forward: train 300 bar, test 100 bar.
- Holdout chính: 365 ngày cuối (2025-12-09 → 2026-12-08), tham số đóng băng
  = mode của các fold (hòa thì lấy fold muộn nhất) — với grid 1 giá trị thì
  frozen period luôn là 60 — chạy 1 lần duy nhất.
- Deflated Sharpe: `robustness.analyse()` trên equity curve OOS của
  walk-forward, với `trials = N tích lũy` và trial variance theo mục
  "Trial variance" dưới đây.
- Mỗi run lưu manifest: `config_sha256`, `data_sha256`, `funding_sha256`,
  `code_version` (xem `backend/manifest.py`); dữ liệu thô cache ngoài git.

## Trial variance — đăng ký trước (giữ nguyên vòng 4)

Grid của mỗi ứng viên I là `{"period": [60]}` — **1 combination** nên
`sharpe_variance` riêng của run bằng **0 theo định nghĩa** (ghi đúng "0"
trong từng JSON, không sửa). Deflated chính dùng trial variance đã đăng ký
trước: **R2b 0.1081** (cùng họ chiến lược, cùng dữ liệu, cùng giao thức
walk-forward; các trial period đã được đếm trong N). Số upper bound với
variance 0 cũng ghi trong từng JSON (`robustness_variance0`): phán quyết
đậu/fail dùng số chính, không dùng upper bound.

## Tiêu chí đậu (đăng ký trước — tất cả phải đạt cùng lúc; giữ nguyên vòng 4)

1. Verdict **"good"**: OOS Sharpe > 0, efficiency ≥ 0.5, số fold lãi > một nửa
   (với 15 fold: ≥ 8 fold lãi).
2. Deflated Sharpe ≥ **0.6** ở N tích lũy của chính ứng viên đó, tính bằng
   trial variance đã đăng ký ở trên (0.1081).
3. Holdout **không thảm hơn R2b**: return ≥ −20.67% (và báo cả holdout Sharpe).
4. **Tiêu chí phụ bắt buộc:** không fold nào đang thắng ở R2b bị lật thành
   lỗ ở ứng viên (so fold-by-fold; đặc biệt fold 4 và fold 12).
   Ứng viên nào lật ngược một fold thắng thì FAIL, dù 3 tiêu chí trên có đạt.

Ứng viên chỉ qua gate deflated mà verdict vẫn "weak" thì vẫn là FAIL — như
R2b. Không có ngoại lệ.

## Các ứng viên đã đăng ký

Base chung mọi ứng viên: R2b (rotation 10 symbol, momentum, period freeze
**60**, `absolute_filter=True`, `regime_sma=200`, top_k 2, equal weight,
rebalance 7 ngày) + hedge short BTCUSDT 1x, **hedge_pct 25%, confirm 1
phiên** (base H1 — comparator gần nhất), stop 10% trừ khi ghi khác, phí
futures taker 0.0005, funding thật từng print. Chỉ cơ chế THOÁT hedge thay
đổi theo từng ứng viên; thứ tự ưu tiên khi nhiều điều kiện cùng bar:
**stop > trailing > reclaim** (stop là giới hạn rủi ro cứng).

| ID | Ứng viên (khác base H1) | Giả thuyết (từ fills đã xác minh) | Kỳ vọng đăng ký trước | Trials mới | N tích lũy |
|----|--------------------------|-------------------------------------|------------------------|-----------|------------|
| I1 | Trailing stop 10%: đóng TOÀN BỘ short khi BTC daily close ≥ close thấp nhất kể từ khi mở vị thế này (trough) × 1,10; trough cập nhật mỗi bar khi short mở, reset khi mở mới | Short 2022 nhả lại −175,67 USDT vì chờ reclaim sau khi BTC đã hồi 17,1k → 19,9k; close ≥ đáy 15.781,29 × 1,10 lần đầu 13/12/2022 (17.774,70), tiết kiệm ~+134 USDT trên vị thế đó so với đóng ở reclaim | Fold 4 cải thiện ~+1 điểm % (và có thể tệ đi nếu short mở lại rồi lỗ trên nhịp hồi — phải đo bằng engine); KHÔNG kỳ vọng một mình nó lật lại fold 4 | 1 | 61 |
| I2 | Đóng MỘT PHẦN 50% khi close ≥ trough × 1,05 (one-shot: chỉ kích hoạt lần đầu cho mỗi vị thế), nửa còn lại đóng theo reclaim/stop cũ | Đáy × 1,05 chạm lần đầu 23/11/2022 (16.603,11), trước cả fold 4 — chốt một nửa lãi bear sớm, giữ nửa còn lại phòng trường hợp bear tiếp diễn; cân bằng giữa I1 (đóng hết, mất bảo vệ) và H1 (giữ hết, nhả lại hết) | Fold 4 cải thiện ~+103 USDT (~+0,8 điểm %) trên vị thế 2022 nhưng giữ được một nửa hedge nếu bear kéo dài; vẫn KHÔNG kỳ vọng lật lại fold 4 | 1 | 62 |
| I3 | Overlay: khi hedge ĐANG MỞ, cho phép chọn long (bỏ regime gate trong `_select`, giữ nguyên absolute filter + xếp hạng momentum); hedge vẫn chỉ mở khi không còn long; khi hedge đóng vì stop mà BTC vẫn dưới SMA200 thì rebalance sau bán long theo luật thường | Thiết kế §10 đã hoãn overlay sang v2; vòng 4 chứng minh ngồi cash trong bear làm hệ bỏ lỡ nhịp hồi đáy (long đầu tiên chỉ xuất hiện sau reclaim). Tháng 12/2022 đã có DOGE/BNB momentum dương — overlay cho phép giữ long được hedge bởi short, thay vì long = 0 trong cả bear | Hướng hiệu ứng CHƯA RÕ (DOGE đã qua đỉnh momentum, giá rơi Dec→Mar) — đây là phép thử thật; nếu overlay mua đúng mã hồi thì fold 4 và các fold phẳng cải thiện, nếu mua DOGE đỉnh thì tệ đi. Báo đúng số đo được | 1 | 63 |
| I4 | Stop chặt 10% → **5%** (còn lại như H1) | MAE short 2022 chỉ +1,96% nên stop 5% KHÔNG chạm tới vị thế đó — không kỳ vọng đổi gì ở fold 4. Mục tiêu là 2 short whipsaw ở fold 6 (đi ngược +6,5%/+6,7%: mở ~26.041/25.792, đóng ~27.730/27.508), mà stop 5% sẽ cắt sớm hơn | Fold 6 cải thiện, fold 4 gần như giữ nguyên −8,79% → **dự kiến FAIL tiêu chí phụ**; ứng viên này đo riêng giá trị của stop chặt, không phải ứng viên "cứu fold 4" | 1 | 64 |

Tổng trials mới tối đa: 4. N tích lũy cuối: **64**.

Thứ tự chạy là thứ tự đăng ký (I1 → I4). Không đổi thứ tự sau khi thấy
kết quả.

## Cost scan (bắt buộc — như vòng 4)

Mỗi ứng viên chạy thêm cost scan với **phí futures taker {0, 0.0005,
0.001}** (giữ phí spot 0.001 và slippage 5 bps), báo OOS Sharpe / return
cho từng mức. Cost scan là chạy lại cùng cấu hình, **không tính trial mới**.

## Thay đổi code (backtest layer, trên nhánh `research/round5-hedge-exit`)

1. **Schema (`backend/schemas.py`)** — `HedgeConfig` thêm 3 field optional
   (mặc định tắt, để H1–H4 và mọi cấu hình cũ chạy y hệt):
   `hedge_trailing_pct` (Decimal > 0, None = tắt — ngưỡng close ≥ trough ×
   (1 + pct) thì thoát); `hedge_partial_pct` (0 < pct < 1, None = đóng toàn
   bộ khi trailing kích hoạt — chỉ có nghĩa khi `hedge_trailing_pct` được
   đặt, validator từ chối partial mà không có trailing); `hedge_allow_longs`
   (StrictBool, mặc định False — overlay: cho phép chọn long khi hedge đang
   mở). `hedge_stop_pct` giữ nguyên, I4 chỉ đặt giá trị 0.05.
2. **Engine (`backend/rotation.py`)** — `_simulate_core`:
   - Theo dõi `hedge_trough` (close BTC thấp nhất kể từ khi mở vị thế hiện
     tại, cập nhật mỗi bar khi short mở, reset khi mở mới) và cờ
     `hedge_partial_done` (trailing partial chỉ kích hoạt một lần mỗi vị thế).
   - Trong block kiểm tra hedge mỗi bar, sau stop và trước reclaim:
     trailing kích hoạt → đóng toàn bộ (I1) hoặc đóng một phần
     `hedge_partial_pct` (I2, cập nhật qty/notional còn lại theo tỷ lệ,
     funding tiếp tục tính trên notional còn lại, fill `hedge_close` ghi
     đúng qty đã đóng).
   - `_select` nhận thêm cờ `regime_bypass` (mặc định False — hành vi cũ
     không đổi): khi True thì bỏ gate `BTC close < SMA200` nhưng giữ
     absolute filter + xếp hạng; `_simulate_core` truyền True chỉ khi
     `hedge_allow_longs` bật VÀ `hedge_qty > 0` (I3).
   - Không đổi logic mở hedge, không đổi sổ cái long, không đổi funding.
3. **Runner (`scripts/research_deflated_sharpe.py`)** — thêm nhánh I1–I4
   trong `main()` và cập nhật `CANDIDATES`; `run_rotation_variant` đã xử lý
   hedge generic (funding, trial variance proxy, cost scan) nên không cần
   đổi logic tính — chỉ thêm config. Kiểm tra `summary.json` chứa đủ 27
   records C0–H4 TRƯỚC khi ghi đè (runner tự merge từ các file JSON trong
   out-dir, nhưng vẫn kiểm chứng bằng tay sau khi chạy).
4. **Test** — unit test cho trailing đóng toàn bộ khi hồi 10% từ đáy,
   không đóng khi hồi chưa tới ngưỡng, partial 50% (nửa còn lại vẫn mở,
   funding tính trên nửa còn lại, nửa còn lại đóng khi reclaim), overlay
   (long được chọn khi hedge đang mở trong regime xấu; hedge không mở khi
   đã có long), stop 5% cắt whipsaw, schema từ chối partial không trailing
   / trailing ≤ 0 / partial ngoài (0, 1). Test hiện có + mới phải xanh,
   lint xanh. `backend/openapi.json` tái sinh nếu schema đổi làm contract
   đổi (theo `docs/api-contract.md`).

**Không làm trong vòng này:** execution/bot/paper/futures adapter/live
(`backend/bots.py`, `backend/live.py`, `backend/exchange.py` không đổi);
không đổi `walk_forward.verdict` hay gate 0.6; không bỏ freeze period 60
(xem mục phân tích trước — đó là câu hỏi vòng 6); không đổi luật tính trial
nào khác ngoài proxy đã đăng ký ở trên.

## Báo cáo

`docs/research-deflated-sharpe-results-round5.md`: một bảng duy nhất gồm
mọi ứng viên I1–I4 với OOS Sharpe, efficiency, fold lãi, fills (tách fills
hedge), N tích lũy, trial variance dùng, deflated prob (cả hai số: chính và
upper bound variance-0), holdout Sharpe/return, qua cả bốn tiêu chí hay
không; kèm **bảng fold-by-fold I vs R2b** (đặc biệt fold 1–4, 6, 12), bảng
phân rã fold 4 (hedge vs long, theo mục phân tích trước), và cost scan phí
futures. Kết quả từng run (JSON + manifest):
`research/deflated-sharpe-2026-12/I1.json` … `I4.json`, cập nhật
`summary.json` (giữ đủ chuỗi C0→H4→I4, 31 records). Nếu không ứng viên nào
đậu cả bốn tiêu chí thì kết luận đúng như vậy — không ép số — và nêu bước
tiếp theo (câu hỏi confound period cho vòng 6) để Lam quyết.

## Kiểm chứng

Chạy lại (nhánh `research/round5-hedge-exit`):

```bash
cd ~/QuantTrading
.venv/bin/python scripts/research_deflated_sharpe.py --out-dir research/deflated-sharpe-2026-12 --trials-start 60 --candidates I1,I2,I3,I4
```

Test trước khi push code: offline core pytest phải xanh; ruff xanh.
