# Plan nghiên cứu đợt 4: hedge khi regime xấu (pre-register)

Ngày đăng ký: 2026-12-10. Nhánh: `feat/short-hedge-backtest` (từ main `e7459e8`).
Lam duyệt thiết kế 2026-12-10 23:00 CST, chốt D5: **giữ period 60 cố định,
4 trial** (xem `docs/design-short-hedge.md` + `.adr/030-short-hedge-design.md`,
nhánh `design/short-hedge`, commit `ffdd29e`).

Gate: deflated-Sharpe probability ≥ **0.6**
(`RESEARCH_APPROVAL_MIN_DEFLATED_SHARPE` trong `backend/walk_forward.py`).
Verdict "good" cần OOS Sharpe > 0, efficiency ≥ 0.5, VÀ đa số fold có lãi
(≥ 8/15). **Cả hai đều phải đậu, cộng tiêu chí holdout và tiêu chí phụ
fold-by-fold dưới đây.** Không đổi ngưỡng gate, không nới luật verdict,
không merge main, không deploy, không tạo bot, không giao dịch futures thật,
không đọc hay dùng key futures (vòng này chỉ backtest offline).

Đợt 3 kết thúc ở **N = 56** (xem `docs/research-deflated-sharpe-results-round3.md`).
Đợt 4 chạy 4 ứng viên, +4 trials, N cuối **60**.

## Vì sao R2b cần hedge (mổ xẻ đã có từ thiết kế §1, §5)

R2b (rotation momentum + `absolute_filter` + `regime_sma=200`, period 60,
top_k 2, rebalance 7): OOS Sharpe 1.0328, efficiency 0.7591, deflated 74.56%
(N=38) — qua gate 0.6 nhưng verdict "weak" vì chỉ **7/15 fold lãi (cần 8)**,
holdout 2026 lỗ **−20.67%**. 8 fold không lãi chia làm 2 loại:

- **3 fold PHẲNG (fold 1, 2, 3 — bear 2022):** 0 fills, return đúng 0.00%.
  BTC dưới SMA200 cả 100/100 ngày trong mỗi cửa sổ test — long-only KHÔNG
  THỂ lãi trong các fold này dù rebalance nhanh đến đâu. Đây là giới hạn
  cấu trúc, không phải lỗi tham số. Thiết kế §5.1 ước lượng thô
  close-to-close (chưa trừ phí/funding/slippage, chưa tính độ trễ xác nhận
  và stop): short BTC 25% vốn đã đủ lật cả 3 fold thành lãi gross
  (+8.63% / +7.38% / +3.87% vốn); short 50% thì +17.25% / +14.76% / +7.75%.
- **5 fold LỖ:** fold 5 (−14.07%), 6 (−1.82% near-miss), 9 (−24.14%),
  10 (−33.92%), 14 (−14.57%).

**Chỉ cần thắng 1 trong 3 fold phẳng thì R2b đã thành 8/15 và qua verdict.**
Rủi ro lớn nhất (thiết kế §5.3): hedge có thể "ăn" mất fold đang thắng —
đặc biệt **fold 4 (+3.49%, 39/100 ngày dưới SMA200, BTC cả cửa sổ +44.22%)**
và fold 12 (+15.32%, 35/100 ngày dưới SMA200). Vì vậy vòng này có thêm
**tiêu chí phụ bắt buộc: không fold thắng nào của R2b được lật thành lỗ** —
báo cáo fold-by-fold so với R2b (fold returns của R2b lấy lại bằng script
phân tích ngoài runner — tái tính breakdown của ứng viên đã đếm ở N=38,
không phải trial mới, như cách vòng 3 mổ xẻ R2b).

## Cơ chế hedge (theo thiết kế §4, đã duyệt)

- Short **BTCUSDT USDⓈ-M perpetual duy nhất, đòn bẩy 1x, isolated margin**,
  notional = `hedge_pct` × equity lúc mở, tối đa 1 hedge, không pyramiding,
  không nắm cùng long (hedge chỉ mở khi không còn vị thế long nào).
- **Mở:** BTC close < SMA200 trong `hedge_confirm_bars` phiên liên tiếp
  (xét ở bar rebalance, khớp ở open bar sau).
- **Đóng (bất kỳ điều kiện nào trước):** stop — giá ≥ entry × (1 + 10%),
  kiểm tra ở mọi bar bằng giá cao nhất trong ngày (proxy cho mark price
  intra-day, vì backtest chỉ có nến ngày), khớp ở open bar sau; hoặc
  reclaim — BTC daily close ≥ SMA200 → đóng ngay phiên đó, không cần xác
  nhận (vào chậm / ra nhanh, bất đối xứng có chủ ý).
- **Phí futures thật:** taker **0.0005** (0.05% — phí USDⓈ-M VIP0/Regular
  của Binance, xác nhận ngày 2026-12-10 từ bảng phí Binance qua nhiều nguồn
  độc lập; không dùng BNB discount, không dùng phí spot 0.001 cho leg
  hedge). Slippage giữ 5 bps như leg spot. Phí tính trên notional.
- **Funding thật:** từng print funding 8h của BTCUSDT từ archive công khai
  của Binance (`data.binance.vision/data/futures/um`, cùng nguồn với
  `fetch_funding` trong runner); short nhận funding khi rate > 0 (long trả
  short), trả khi rate < 0. Không lấy trung bình, không ước lượng.
  `funding_sha256` ghi vào manifest từng run.

## Kỷ luật (kế thừa đợt 1–3)

- Chỉ thử đúng các ứng viên đăng ký trước dưới đây (tối đa 4 ứng viên,
  4 trials mới). Không thêm ứng viên giữa chừng; muốn thêm thì ghi thêm
  hàng, cộng trial, nêu lý do — không giấu.
- Mọi ứng viên đều tính vào N, kể cả ứng viên thất bại, kể cả ứng viên chỉ
  chạy một phần. Không reset N. Không cherry-pick: báo cáo đủ cả ứng viên
  qua và không qua. Số nào chưa chạy được thì ghi "chưa chạy + lý do",
  không điền số ước lượng, không dùng dữ liệu SYNTH.
- Không dò thêm `period` (freeze 60), `regime_sma` (giữ 200), `top_k`,
  `weighting`, `feature`, hay `hedge_stop_pct` (freeze 10%). Mỗi giá trị
  dò thêm là trial mới — không dò lén.

## Giao thức chung (giống đợt 2–3)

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

## Trial variance — đăng ký trước (điểm phương pháp quan trọng nhất vòng này)

Grid của mỗi ứng viên H là `{"period": [60]}` — **1 combination** (D5 freeze
period để tiết kiệm trial). Hệ quả trực tiếp, đã kiểm chứng từ code:
`walk_forward_rotation` tính `sharpe_variance` là phương sai Sharpe qua các
parameter set đã thử trong mỗi fold; với 1 set thì phương sai bằng **0 theo
định nghĩa**. Mà `robustness.deflated_sharpe` chỉ dùng benchmark skill-less
khi `trials > 1 and trial_variance > 0`; với variance = 0 thì benchmark = 0
và deflated trở thành probabilistic Sharpe ratio — **một upper bound, không
so sánh được với các ứng viên walk-forward khác** (đúng tiền lệ C10 trong
đợt 1: trial variance 0 → deflated được ghi rõ là upper bound, không dùng
làm gate). Dùng số đó làm gate cho vòng 4 sẽ là tự lừa mình: mọi ứng viên
có OOS Sharpe dương đều "đậu" gate một cách vô nghĩa.

Vì vậy, đăng ký trước khi chạy bất kỳ số H nào:

- **Trial variance chính cho H1–H4 = `sharpe_variance` của R2b = 0.1081.**
  Lý do: H là R2b + overlay hedge; không gian tham số đã dò để ra chiến lược
  này là period [20, 60] trên cùng dữ liệu, cùng giao thức walk-forward —
  và chính các trial period đó ĐÃ được đếm trong N tích lũy (56 → 60).
  Freeze period không xóa được việc search đã xảy ra; variance 0 chỉ là
  hệ quả kỹ thuật của việc grid vòng này có 1 ô, không phải bằng chứng rằng
  không có search. Dùng variance của họ chiến lược (R2b) là proxy trung
  thực nhất có sẵn, và nó là lựa chọn bảo thủ so với variance 0 (benchmark
  cao hơn → deflated thấp hơn).
- **Mỗi JSON H ghi cả hai số:** `robustness` (chính, dùng trial variance
  0.1081, dùng để xét gate) và `robustness_variance0` (upper bound với
  variance 0, để đối chiếu). Trường `sharpe_variance` trong JSON vẫn ghi
  đúng variance riêng của run đó ("0") — không sửa số gốc — và thêm trường
  `trial_variance_used: "0.1081"` + lý do.
- Giới hạn ghi rõ: nếu overlay hedge làm thay đổi thật sự phương sai Sharpe
  qua các cấu hình đã thử thì proxy có thể lệch; đó là hạn chế của vòng này,
  không được giấu. Vòng sau nếu dò lại hedge params thì variance phải tính
  lại từ grid thật của vòng đó.

## Tiêu chí đậu (đăng ký trước — tất cả phải đạt cùng lúc)

1. Verdict **"good"**: OOS Sharpe > 0, efficiency ≥ 0.5, số fold lãi > một nửa
   (với 15 fold: ≥ 8 fold lãi).
2. Deflated Sharpe ≥ **0.6** ở N tích lũy của chính ứng viên đó, tính bằng
   trial variance đã đăng ký ở trên (0.1081).
3. Holdout **không thảm hơn R2b**: return ≥ −20.67% (và báo cả holdout Sharpe).
4. **Tiêu chí phụ bắt buộc:** không fold nào đang thắng ở R2b bị lật thành
   lỗ ở ứng viên hedge (so fold-by-fold; đặc biệt fold 4 và fold 12).
   Ứng viên nào lật ngược một fold thắng thì FAIL, dù 3 tiêu chí trên có đạt.

Ứng viên chỉ qua gate deflated mà verdict vẫn "weak" thì vẫn là FAIL — như
R2b. Không có ngoại lệ.

## Các ứng viên đã đăng ký

Base chung mọi ứng viên: R2b (rotation 10 symbol, momentum, period freeze
**60**, `absolute_filter=True`, `regime_sma=200`, top_k 2, equal weight,
rebalance 7 ngày) + hedge short BTCUSDT 1x, stop 10% cố định, phí futures
taker 0.0005, funding thật từng print.

| ID | Ứng viên (khác base) | Giả thuyết (từ mổ xẻ thiết kế §5) | Trials mới | N tích lũy |
|----|----------------------|-------------------------------------|-----------|------------|
| H1 | hedge 25%, confirm 1 phiên | Vào nhanh nhất: bắt trọn cả 3 fold phẳng 2022 (BTC dưới SMA200 100/100 ngày) với notional nhỏ; rủi ro whipsaw quanh SMA200 cao nhất, nhưng stop 10% + thoát nhanh khi reclaim hạn chế thiệt hại ở fold hồi phục. | 1 | 57 |
| H2 | hedge 25%, confirm 3 phiên | Vào chậm (theo thiết kế đề xuất): tránh whipsaw, vẫn đủ lật 3 fold phẳng vì các fold đó bearish suốt 100 ngày; notional 25% ít xâm lấn fold thắng nhất (thiết kế §5.1: 25% đã đủ lật cả 3 fold phẳng). | 1 | 58 |
| H3 | hedge 50%, confirm 1 phiên | Notional tối đa + vào nhanh: biên an toàn lớn nhất cho 3 fold phẳng; rủi ro lớn nhất ở fold 4 (BTC hồi +44% trong cửa sổ) — stop 10% là tuyến phòng thủ duy nhất. | 1 | 59 |
| H4 | hedge 50%, confirm 3 phiên | Notional tối đa + vào chậm (tổ hợp "mạnh nhất" theo thiết kế): kỳ vọng lật cả 3 fold phẳng với biên lớn, đồng thời giảm whipsaw so với H3. | 1 | 60 |

Tổng trials mới tối đa: 4. N tích lũy cuối: **60**.

Thứ tự chạy là thứ tự đăng ký (H1 → H4): notional nhỏ trước, confirm ngắn
trước. Không đổi thứ tự sau khi thấy kết quả.

## Cost scan (bắt buộc vòng này — thiết kế §6)

Đợt 1–3 ghi `cost_scenarios: "not_run"`. Vòng 4 không được bỏ qua với leg
mới: mỗi ứng viên H chạy thêm cost scan với **phí futures taker {0,
0.0005, 0.001}** (giữ phí spot 0.001 và slippage 5 bps), báo OOS Sharpe /
return cho từng mức. Cost scan là chạy lại cùng cấu hình, **không tính
trial mới** (đúng như cost scenarios của `research_lab` ở đợt 1–2).

## Thay đổi code (backtest layer, theo thiết kế §6)

Nhánh `feat/short-hedge-backtest` từ main `e7459e8`. Phạm vi:

1. **Schema (`backend/schemas.py`)** — `RotationRequest` thêm block `hedge`
   (optional, mặc định tắt): `enabled`, `hedge_pct` (0 < pct ≤ 0.5, giới hạn
   cứng), `hedge_confirm_bars` (≥ 1), `hedge_stop_pct` (mặc định 0.10),
   `hedge_symbol` (cố định `"BTCUSDT"`), `futures_fee_rate` (mặc định
   0.0005 — taker USDⓈ-M VIP0 thật, xem trên). Validator: hedge bật thì bắt
   buộc `regime_sma`; `hedge_symbol` phải nằm trong `symbols`.
2. **Engine (`backend/rotation.py`)** — `_simulate_core` thêm máy trạng thái
   hedge (sổ cái riêng, không trộn vào sổ cái long): mở chỉ ở bar rebalance
   (bearish đủ số phiên xác nhận + không còn long + chưa có hedge), notional
   = `hedge_pct` × equity lúc mở; đóng khi stop (giá cao nhất trong ngày ≥
   entry × 1.10) hoặc reclaim (close ≥ SMA200), khớp ở open bar sau; funding
   từng print thật cộng/trừ vào cash trong lúc short mở (rate > 0 → short
   nhận); equity curve cộng P&L short chưa thực hiện; fills hedge ghi
   `kind="hedge_open"` / `"hedge_close"` để tách khỏi fills long khi tính
   `trade_returns`/win rate; `RotationReport` thêm `hedge_fills`,
   `hedge_realized_pnl`, `hedge_funding_pnl`,
   `hedge_max_adverse_excursion_pct`, `hedge_bars_open`.
3. **Runner (`scripts/research_deflated_sharpe.py`)** — `run_rotation_variant`
   nhận thêm cấu hình hedge + funding BTC (fetch từ archive, đã có
   `fetch_funding`); manifest ghi thêm `hedge` config + `funding_sha256`;
   record thêm `fold_returns` (từng fold, cho tiêu chí phụ), `trial_variance_used`,
   `robustness_variance0`, `cost_scenarios` phí futures; thêm nhánh H1–H4
   trong `main()` và cập nhật `CANDIDATES`.
4. **Test** — unit test cho mở hedge (đủ xác nhận), không mở (thiếu 1 phiên),
   đóng khi reclaim, cắt khi stop, funding cộng/trừ đúng dấu, hedge không bao
   giờ mở cùng long, notional không vượt 50%, phí futures 0.0005 (không phải
   phí spot 0.001); walk-forward test trên dữ liệu nhỏ cho thấy fold phẳng
   lật lãi và fold thắng giữ nguyên. Test hiện có + mới phải xanh, lint xanh.

**Lệch khỏi thiết kế §6, đăng ký trước tại đây (không làm lén):**

- (a) Grid keys `hedge_pct` / `hedge_confirm_bars` trong
  `rotation_parameter_grid`: KHÔNG thêm trong vòng này. Hedge params là
  frozen config ở request level (D5); grid vòng này chỉ có `period: [60]`.
  Thêm grid keys cho hedge là việc của vòng sau, nếu Lam muốn dò hedge.
- (b) Stop dùng **giá cao nhất trong ngày** làm proxy cho mark price
  intra-day (backtest chỉ có nến ngày; thiết kế §4.3 nói mark price, §6 nói
  kiểm tra ở mỗi bar — high là proxy gần nhất có trong dữ liệu, và là lựa
  chọn bảo thủ: stop kích hoạt sớm hơn so với chỉ dùng close).
- (c) Reclaim kiểm tra ở **mọi bar** (không chỉ bar rebalance) — thiết kế
  §4.3: "đóng ngay phiên đó". Mở hedge vẫn chỉ xét ở bar rebalance (§6).

**Không làm trong vòng này:** execution/bot/paper/futures adapter/live
(`backend/bots.py`, `backend/live.py`, `backend/exchange.py` không đổi);
không đổi `walk_forward.verdict` hay gate 0.6; không đổi luật tính trial
nào khác ngoài proxy đã đăng ký ở trên.

## Báo cáo

`docs/research-deflated-sharpe-results-round4.md`: một bảng duy nhất gồm mọi
ứng viên H1–H4 với OOS Sharpe, efficiency, fold lãi, fills (tách fills
hedge), N tích lũy, trial variance dùng, deflated prob (cả hai số: chính và
upper bound variance-0), holdout Sharpe/return, qua cả bốn tiêu chí hay
không; kèm **bảng fold-by-fold H vs R2b** (đặc biệt fold 1–4, 12) và cost
scan phí futures. Kết quả từng run (JSON + manifest):
`research/deflated-sharpe-2026-12/H1.json` … `H4.json`, cập nhật
`summary.json`. Nếu không ứng viên nào đậu cả bốn tiêu chí thì kết luận đúng
như vậy — không ép số.

## Kiểm chứng

Chạy lại (nhánh `feat/short-hedge-backtest`):

```bash
cd ~/QuantTrading
.venv/bin/python scripts/research_deflated_sharpe.py --out-dir research/deflated-sharpe-2026-12 --trials-start 56 --candidates H1,H2,H3,H4
```

Test trước khi push code: offline core pytest phải xanh; ruff xanh.
