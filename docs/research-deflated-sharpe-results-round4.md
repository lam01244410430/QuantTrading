# Kết quả nghiên cứu đợt 4: hedge khi regime xấu (chạy thật, 2026-12-10)

Plan đăng ký trước: `docs/research-deflated-sharpe-plan-round4.md`
(commit plan trước khi chạy, commit `276b425`).
Runner: `scripts/research_deflated_sharpe.py` (thêm nhánh H1–H4, funding BTC,
cost scan phí futures). Kết quả từng run (JSON + manifest):
`research/deflated-sharpe-2026-12/H1.json` … `H4.json`, cập nhật
`summary.json` (27 records: C0–C10 + R1–R10 + H1–H4 — xem ghi chú về
R5–R10 ở cuối mục "Dữ liệu").
Nhánh: `feat/short-hedge-backtest` (từ main `e7459e8`). Không merge main,
không deploy, không tạo bot, không đổi gate, không đổi luật verdict, không
đổi code execution/bot/live, không đọc hay dùng key futures.

Đợt 3 kết thúc ở **N = 56**. Đợt 4 chạy 4 ứng viên, +4 trials, N cuối **60**.

## Kết luận: KHÔNG ứng viên nào đậu cả bốn tiêu chí — báo fail là fail

Tiêu chí đậu đăng ký trước (tất cả phải đạt cùng lúc): verdict "good"
(OOS Sharpe > 0, efficiency ≥ 0.5, ≥ 8/15 fold lãi) VÀ deflated ≥ 0.6 ở N
tích lũy của chính ứng viên VÀ holdout không thảm hơn R2b (−20.67%) VÀ
tiêu chí phụ bắt buộc: **không fold thắng nào của R2b bị lật thành lỗ**.

- **Cả 4 ứng viên đều qua 3 tiêu chí đầu — lần đầu tiên trong cả 4 đợt có
  ứng viên qua verdict "good" (9/15 fold, so với 7/15 của R2b).**
  Deflated 67.04–67.54% (với trial variance đã đăng ký trước, xem dưới);
  holdout −9.59% (H1/H2) và **+2.20% (H3/H4)** — holdout dương đầu tiên
  trong toàn bộ nghiên cứu.
- **Nhưng cả 4 đều FAIL tiêu chí phụ: fold 4 (+3.49% ở R2b) bị lật thành lỗ
  ở cả 4 ứng viên (H1/H2 −8.79%, H3/H4 −9.59%).** Đây là fold thắng mong
  manh nhất mà thiết kế đã cảnh báo trước (§5.3), và nó lật đúng như cảnh
  báo. Không có ngoại lệ cho tiêu chí phụ — nó được đăng ký trước chính
  vì lý do này.

**Không có bot mới nào được tạo từ đợt này.** R2b vẫn là cấu hình tốt nhất
tính đến nay theo đúng bộ tiêu chí đã đăng ký, và bot paper R2b đang chạy
live không thay đổi.

## Bảng kết quả (số chạy thật, không ước lượng)

Fee spot 0.001, slippage 5 bps, vốn 10.000 USDT, allocation 100%, objective
`sharpe`, walk-forward train 300 / test 100 bar. Phí futures taker 0.0005
(VIP0 USDⓈ-M thật) cho leg hedge, funding từng print thật. OOS Sharpe =
Sharpe trên các cửa sổ test của walk-forward. Holdout chính = 365 ngày cuối
(2025-12-09 → 2026-12-08), tham số đóng băng (period 60), chạy 1 lần duy
nhất. Deflated = `robustness.analyse()` trên equity curve OOS với
trials = N tích lũy và trial variance đã đăng ký trước (R2b 0.1081 — xem
mục "Trial variance"); số trong ngoặc là upper bound với variance 0.

| ID | Ứng viên | OOS Sharpe | In-sample | Hiệu quả | Fold có lãi | Fills OOS (hedge) | Trial var. dùng | N tích lũy | Deflated (var0) | Holdout Sharpe | Holdout return | Fills holdout | Đậu cả 4? |
|----|----------|-----------:|----------:|---------:|------------:|------------------:|----------------:|-----------:|--------------:|---------------:|---------------:|--------------:|:--------:|
| R2b | baseline đợt 2 (momentum, top_k 2, equal) | 1.0328 | 1.3606 | 0.7591 | 7/15 | 351 (0) | 0.1081 | 38 | 74.56% (—) | −0.7331 | −20.67% | 29 | — |
| H1 | hedge 25%, confirm 1 | 0.9853 | 1.2912 | 0.7631 | **9/15** | 355 (21) | 0.1081 | 57 | **67.54%** (97.89%) | −0.2211 | −9.59% | 32 | KHÔNG |
| H2 | hedge 25%, confirm 3 | 0.9863 | 1.3017 | 0.7577 | **9/15** | 355 (21) | 0.1081 | 58 | **67.45%** (97.90%) | −0.2211 | −9.59% | 32 | KHÔNG |
| H3 | hedge 50%, confirm 1 | 0.9831 | 1.2262 | 0.8017 | **9/15** | 355 (21) | 0.1081 | 59 | **67.04%** (97.86%) | **+0.2258** | **+2.20%** | 32 | KHÔNG |
| H4 | hedge 50%, confirm 3 | 0.9852 | 1.2473 | 0.7898 | **9/15** | 355 (21) | 0.1081 | 60 | **67.04%** (97.88%) | **+0.2258** | **+2.20%** | 32 | KHÔNG |

Khoảng tin cậy bootstrap 5–95% của Sharpe OOS (trong từng file JSON,
`robustness.sharpe_low/high`): H1 0.15…1.84, H2 0.15…1.84, H3 0.16…1.85,
H4 0.16…1.85 (R2b: 0.13…1.95). Số round trip OOS (`robustness.trades`,
chỉ tính long — fills hedge tách riêng): 77 cho cả 4 ứng viên H (R2b: 101).
OOS return toàn kỳ (từ equity curve): R2b 502.25%, H1 449.36%, H2 450.36%,
H3 453.35%, H4 455.38% — hedge làm **giảm** tổng return OOS dù tăng số
fold lãi (xem "Đọc từng ứng viên").

## Bảng fold-by-fold H so với R2b (tiêu chí phụ)

Return từng fold (%), cửa sổ test 100 bar. Fold thắng của R2b in đậm.
**Chỉ fold 4 lật từ thắng thành lỗ — nhưng một fold là đủ để fail tiêu chí
phụ.** Không fold thắng nào khác lật; fold 12 và 13 co lại nhưng vẫn thắng.

| Fold | Cửa sổ test | **R2b** | H1 | H2 | H3 | H4 |
|-----:|-------------|--------:|----:|----:|----:|----:|
| 0 | 31/10/2021–08/02/2022 | **+18.20** | +19.01 | +19.01 | +19.76 | +19.76 |
| 1 | 08/02–19/05/2022 | 0.00 | **+8.14** | **+8.14** | **+15.97** | **+15.97** |
| 2 | 19/05–27/08/2022 | 0.00 | **+4.37** | **+4.37** | **+8.01** | **+8.01** |
| 3 | 27/08–05/12/2022 | 0.00 | **+1.59** | **+1.59** | **+2.82** | **+2.82** |
| 4 | 05/12/2022–15/03/2023 | **+3.49** | **−8.79** | **−8.79** | **−9.59** | **−9.59** |
| 5 | 15/03–23/06/2023 | −14.07 | −16.89 | −16.89 | −16.89 | −16.89 |
| 6 | 23/06–01/10/2023 | −1.82 | −23.04 | −23.03 | −25.19 | −25.18 |
| 7 | 01/10/2023–09/01/2024 | **+188.40** | +185.24 | +185.24 | +182.07 | +182.07 |
| 8 | 09/01–18/04/2024 | **+11.08** | +27.11 | +27.11 | +27.11 | +27.11 |
| 9 | 18/04–27/07/2024 | −24.14 | −22.30 | −22.23 | −23.04 | −22.90 |
| 10 | 27/07–04/11/2024 | −33.92 | −26.57 | −26.51 | −30.51 | −30.39 |
| 11 | 04/11/2024–12/02/2025 | **+194.65** | +194.65 | +194.65 | +194.65 | +194.65 |
| 12 | 12/02–23/05/2025 | **+15.32** | +11.51 | +11.51 | +7.69 | +7.69 |
| 13 | 23/05–31/08/2025 | **+25.17** | +14.21 | +14.21 | +14.21 | +14.21 |
| 14 | 31/08–08/12/2025 | −14.57 | −11.10 | −11.10 | −8.16 | −8.16 |

## Dữ liệu thật dùng trong đợt này

- Binance Spot public klines (`data-api.binance.vision`, không key, không
  lệnh thật), chỉ nến đã đóng. Rotation 10 symbol 1d 2021-01-01 → 2026-12-08,
  `data_sha256 86b575eaa9e670f…` — **giống hệt R2b**, nên H1–H4 so sánh trực
  tiếp được với R2b. Dữ liệu thô cache ngoài git
  (`/tmp/quanttrade-deflated-sharpe/` trên Oregon); hash + symbol/interval/
  khoảng ngày trong manifest đủ để fetch lại và tái hiện.
- Funding BTCUSDT thật: 6.480 prints 8h từ archive công khai của Binance
  (`data.binance.vision/data/futures/um`), `funding_sha256
  91633865b6166e91…`, khớp đúng con số thiết kế §5.2 đã nêu. Funding
  từng print cộng/trừ vào cash trong lúc short mở (rate > 0 → short nhận).
- `code_version` trong manifest các run đợt 4: `52fe78c` (commit code hedge
  + test, nhánh `feat/short-hedge-backtest`).
- **Ghi chú về `summary.json`:** nhánh này cắt từ main `e7459e8`, mà main
  chưa có kết quả đợt 3 (nhánh `research/round3-perfect-bot` chưa merge).
  Để `summary.json` giữ đúng vai trò bản ghi tích lũy, đợt này đã đưa
  6 file `R5.json` … `R10.json` từ nhánh đợt 3 vào (checkout nguyên vẹn,
  không sửa số) rồi mới merge summary — tổng 27 records, chuỗi N liên tục
  R10:56 → H1:57 → H4:60. Việc này chỉ bổ sung file dữ liệu đợt 3 còn
  thiếu trên nhánh, không thay đổi kết quả đợt 3.

## Trial variance — như đã đăng ký trước, không đổi sau khi thấy số

Grid mỗi ứng viên H là `{"period": [60]}` (1 combination) nên
`sharpe_variance` riêng của run bằng **0** theo định nghĩa (ghi đúng "0"
trong từng JSON, không sửa). Deflated chính dùng trial variance đã đăng ký
trước trong plan: **R2b 0.1081** (cùng họ chiến lược, cùng dữ liệu, cùng
giao thức walk-forward; các trial period đã được đếm trong N). Số upper
bound với variance 0 cũng ghi trong từng JSON (`robustness_variance0`):
97.86–97.90% — cao hơn nhiều, đúng như plan đã cảnh báo (benchmark = 0
thì gate vô nghĩa). **Phán quyết đậu/fail dùng số chính 67.04–67.54%,
không dùng upper bound.** Giới hạn đã nêu trong plan vẫn đúng: nếu overlay
hedge làm thay đổi thật sự phương sai Sharpe qua các cấu hình đã thử thì
proxy có thể lệch; đó là hạn chế của vòng này, không giấu.

## Đọc từng ứng viên (so với giả thuyết đăng ký trước)

- **Cả 4 ứng viên: LẬT ĐƯỢC CẢ 3 FOLD PHẲNG — GIẢ THUYẾT CỐT LÕI ĐÚNG.**
  Fold 1–3 từ 0.00% thành +8.14/+4.37/+1.59% (hedge 25%) và
  +15.97/+8.01/+2.82% (hedge 50%). Đây là lần đầu tiên trong 4 đợt có ứng
  viên thắng các fold phẳng 2022, và là lý do verdict lên 9/15. Nhưng cả 3
  fold này thắng nhờ **cùng một vị thế short duy nhất** mở 02/01/2022
  (entry 47.262,54 USDT) và giữ suốt cả năm bear — không phải 3 lần thắng
  độc lập. Đọc đúng bản chất: hedge thắng 1 trend bear lớn, chia ra 3 fold.
- **Fold 4 lật ngược — cơ chế đã xác minh bằng fills (không phải đoán):**
  vị thế short 2022 đó vẫn còn mở khi fold 4 bắt đầu (05/12/2022), và chỉ
  đóng ngày 13/01/2023 ở 19.939,98 (reclaim, BTC lấy lại SMA200). Trong
  fold 4, lệnh hedge_close là fill đầu tiên của cửa sổ; **lệnh BUY long
  đầu tiên chỉ xuất hiện ngày 16/01/2023, sau khi hedge đã đóng — không
  có bất kỳ lệnh BUY long nào trước đó.** Trong 5 tuần đầu của fold 4
  (đúng đoạn đáy thị trường), H chỉ nắm short trong khi R2b mua SOL/ETH
  ở đáy và ăn nhịp hồi +44% của BTC. Short vừa mất tiền khi BTC hồi từ
  ~17k lên ~19,9k trước khi đóng, vừa chặn các lệnh long bắt đáy — hai
  tác động cộng lại thành −8.79% (H1/H2) / −9.59% (H3/H4) so với +3.49%
  của R2b. Đây chính là rủi ro R2 trong thiết kế §9, xảy ra đúng như
  cảnh báo.
- **Leg hedge tự nó LỖ ròng OOS — dù verdict qua.** Realized P&L hedge
  OOS: H1 −1.605, H2 −1.559, H3 −3.483, H4 −3.393 USDT (funding nhận về
  +222 / +210 / +444 / +418 USDT, đã tính riêng). 10 round trip short đã
  đóng + 1 vị thế còn mở cuối OOS (mở 11/2025). Vị thế thắng lớn duy nhất
  là short 2022 (+~1.688 USDT); 9 round trip còn lại đều lỗ: 2 lần ở
  fold 6 (mở ~26.041/25.792, đóng ~27.730/27.508 — short đúng đoạn BTC
  sideway đi lên, lỗ ~133 USDT mỗi lần), 4 lần trong 2024 (mở ~57k–62k,
  đóng ~59k–66k), 1 lần 2025 (mở 82.475, đóng 93.489, lỗ ~1.576). Mẫu số chung: cứ BTC dip dưới SMA200
  rồi hồi là hedge mở rồi cắt lỗ — stop 10% không cứu được vì giá đóng
  cửa đã cao hơn entry nhưng chưa chạm stop intra-day, hoặc reclaim đến
  sau khi giá đã lên. Funding (+0,4–0,7% vốn như thiết kế ước lượng) là
  tailwind thật nhưng quá nhỏ so với các khoản lỗ whipsaw.
- **H1 ≈ H2, H3 ≈ H4 — confirm 1 hay 3 phiên gần như không khác nhau.**
  Fold 1–4 giống hệt nhau (vào chậm 2 ngày trong một bear 100 ngày thì
  không đáng kể); chỉ khác nhỏ ở fold 6/9/10 (vài phần trăm). Bars hedge
  mở: 538 (confirm 1) vs 517 (confirm 3). Kết luận: xác nhận 3 phiên
  không phải cần gạt chống whipsaw — whipsaw xảy ra ở các lần mở LẠI sau
  reclaim, không phải ở lần mở đầu tiên.
- **50% vs 25%: nhân đôi cả lãi lẫn lỗ, và cứu được holdout.** Fold
  phẳng lãi gấp đôi, nhưng fold 4 lỗ sâu hơn (−9.59% vs −8.79%) và fold 6
  tệ hơn (−25.19% vs −23.04%). Bù lại, holdout của H3/H4 là **+2.20%**
  (hedge realized +1.253,79 USDT, funding +96,55) so với −9.59% của
  H1/H2 (hedge +626,89) — đoạn bear 12/2025–07/2026 dài 8 tháng là nơi
  hedge 50% phát huy: nó kiếm tiền đúng đoạn R2b đứng ngoài tiền mặt.
  Đây là điểm sáng thật duy nhất của notional lớn, nhưng không đủ bù
  tiêu chí phụ đã fail.
- **OOS Sharpe và tổng return đều giảm nhẹ so với R2b** (0.983–0.986 vs
  1.0328; return 449–455% vs 502.25%): hai fold khổng lồ 7 và 11
  (+188%/+195%) bị hedge làm nhỏ đi chút ít (fold 7: 188.40% → 182–185%),
  trong khi các fold lỗ do whipsaw (6, 5) nặng thêm. Verdict đếm fold
  nên 9/15 trông đẹp hơn 7/15, nhưng tiền thật thì R2b vẫn hơn.

## Cost scan phí futures (bắt buộc vòng này — đã chạy, không phải "not_run")

Mỗi ứng viên chạy lại walk-forward + holdout với phí futures taker
{0, 0.0005, 0.001} (giữ phí spot 0.001, slippage 5 bps). Cost scan là
chạy lại cùng cấu hình, **không tính trial mới**.

| ID | Phí 0 | Phí 0.0005 (chính) | Phí 0.001 |
|----|-------|--------------------|-----------|
| H1 | OOS Sharpe 0.9864, return 450.81%, holdout −9.57% | 0.9853, 449.36%, −9.59% | 0.9843, 447.91%, −9.62% |
| H2 | 0.9873, 451.81%, −9.57% | 0.9863, 450.36%, −9.59% | 0.9852, 448.91%, −9.62% |
| H3 | 0.9852, 456.29%, +2.27% | 0.9831, 453.35%, +2.20% | 0.9810, 450.41%, +2.14% |
| H4 | 0.9873, 458.33%, +2.27% | 0.9852, 455.38%, +2.20% | 0.9831, 452.44%, +2.14% |

Kết luận: phí futures gần như không ảnh hưởng kết quả (chênh lệch < 0,5
điểm % return giữa phí 0 và phí gấp đôi) — vì leg hedge ít round trip
(10 lần đóng OOS) và notional nhỏ so với vốn. Phí không phải là thứ quyết
định vòng này; whipsaw và việc chặn long mới là thứ quyết định.

## Kiểm chứng lại từng con số

- **Tính toán độc lập H1/H3:** chạy lại WF + holdout bằng cách gọi trực
  tiếp `backend.rotation` (không qua runner), so OOS Sharpe, efficiency,
  fold lãi, fills, hedge realized/funding, holdout Sharpe/return và từng
  fold return — tất cả khớp chính xác với JSON runner đã ghi (H1: OOS
  0.9853, 9/15, holdout −9.5944%, hedge realized −1605.16; H3: OOS
  0.9831, 9/15, holdout +2.2033%, hedge realized −3483.10).
- **Cơ chế fold 4:** liệt kê toàn bộ fills trong cửa sổ fold 4 của H1 —
  hedge_close 13/01/2023 là fill đầu tiên, BUY long đầu tiên 16/01/2023,
  không có BUY long nào trước khi hedge đóng (xem script `/tmp/r4-fold4.py`
  trên Oregon; không phải trial).
- **R2b tái tính:** chạy lại WF R2b bằng engine hiện tại cho đúng OOS
  1.0328, efficiency 0.7591, 7/15, fills 351, variance 0.1081 và đúng
  bảng fold đã công bố — engine không-hedge không đổi sau khi thêm code
  hedge (xem `/tmp/r4-dissect.py`; không phải trial).
- **Dữ liệu:** `data_sha256` các run đợt 4 giống hệt R2b
  (`86b575eaa9e670f…`); funding cache 6.480 prints dùng lại từ thiết kế,
  không fetch mới.
- Chạy lại:

```bash
cd ~/QuantTrading   # nhánh feat/short-hedge-backtest
.venv/bin/python scripts/research_deflated_sharpe.py \
  --out-dir research/deflated-sharpe-2026-12 --trials-start 56 \
  --candidates H1,H2,H3,H4
```

## Test (code vòng này)

- Mới: `backend/tests/test_rotation_hedge.py` — 12 test (mở sau đủ xác
  nhận, không mở khi thiếu 1 phiên, đóng khi reclaim, cắt khi stop,
  funding cộng/trừ đúng dấu, hedge không bao giờ nắm cùng long, notional
  không vượt 50%, phí futures 0.0005 không phải phí spot, schema từ chối
  pct > 0.5 và hedge thiếu regime, hedge bắt buộc phải có funding,
  walk-forward fold phẳng lật lãi + fold thắng giữ nguyên trên dữ liệu
  nhỏ) — **12 passed**.
- Hồi quy: bộ test đích (rotation / rotation-bots / walk-forward /
  robustness / research-lab / manifest / features / composite / logistic)
  **211 passed, 6 skipped**; offline core `pytest` (theo CI) **163 passed**;
  full `backend/tests` **385 passed, 213 skipped, 14 errors** — 14 errors
  đều ở `test_credentials.py`, do thiếu `QT_DATABASE_URL` (fixture
  Postgres live) trên host Oregon, **giống hệt vòng 3** — lỗi môi trường
  có sẵn, không do thay đổi đợt này. Ruff trên `backend` + `scripts`: sạch.
- Một test cũ phải sửa theo code mới (không phải sửa để pass lén):
  `test_rotation_bot_accepts_r2b_request` so sánh `model_dump` với dict
  cứng thiếu key `hedge` mới — đã thêm `"hedge": None` vào expectation;
  và `backend/openapi.json` tái sinh bằng `python -m backend.export_openapi`
  theo đúng quy trình trong `docs/api-contract.md` (thêm schema
  `HedgeConfig`), test contract OpenAPI xanh trở lại.

## Chưa chạy / chưa thử — ghi rõ, không giấu

- Không có ứng viên nào "chưa chạy": cả 4 lượt H1–H4 đều chạy xong bằng
  pipeline thật. Không dùng dữ liệu SYNTH/giả ở bất kỳ hàng nào.
- Không code execution/bot/paper/futures adapter trong vòng này — chỉ
  backtest để đo, đúng phạm vi đã duyệt. Không giao dịch futures thật,
  không tạo bot, không đọc key futures.
- Đĩa Oregon vẫn ~2.6G free cuối vòng (như đầu vòng) — không cần dọn thêm;
  vòng này không build Docker.

## Hướng tiếp theo (N tiếp tục từ 60 — không reset)

Đợt này đã đóng: không thử thêm gì ngoài plan. Kết quả đặt ra một câu hỏi
về luật, không phải về số liệu — và câu hỏi đó là của Lam, không tự quyết:

1. **Xung đột thước đo, lần thứ hai.** Vòng 3 đã thấy holdout tốt nhất
   (R8, −11.64%) lại có verdict tệ nhất (4/15). Vòng 4 lặp lại mẫu đó
   theo chiều ngược lại: cả 4 ứng viên hedge đều qua verdict + deflated +
   holdout, nhưng fail đúng tiêu chí phụ "không lật fold thắng". Nếu Lam
   coi việc lật 3 fold phẳng + holdout dương (H3/H4) quan trọng hơn việc
   fold 4 (+3.49%, mong manh nhất) lật thành lỗ, thì đó là quyết định về
   luật — nới hay bỏ tiêu chí phụ — không phải quyết định về số liệu, và
   không được tự ý nới trong một đợt research.
2. **Nếu giữ nguyên tiêu chí phụ** thì hướng kỹ thuật tiếp theo phải nhắm
   đúng cơ chế đã xác minh: hedge chặn long ở đáy (fold 4). Các hướng cần
   thiết kế riêng + duyệt trước, không làm lén trong một đợt research:
   (a) hedge đóng sớm hơn khi giá hồi (ví dụ trailing stop / đóng một
   phần) thay vì chờ reclaim sau khi giá đã lên; (b) overlay — giữ long
   cùng short, phương án đã loại ở thiết kế §10 và hoãn sang v2;
   (c) stop chặt hơn 10% cho đoạn hồi phục nhanh. Mỗi hướng là trial mới,
   N tiếp tục từ 60.
3. **Không nên** tiếp tục vặn `hedge_pct` / `confirm` trong khung hiện tại:
   H1≈H2 và H3≈H4 cho thấy hai cần gạt này gần như không đổi được kết quả
   — whipsaw nằm ở các lần mở LẠI sau reclaim, không phải ở lần mở đầu.
   Vặn thêm là đốt trials (mỗi trial kéo benchmark deflated lên cho mọi
   ứng viên sau).
4. **Không tạo bot từ đợt này.** Dù H3/H4 có holdout dương, cả 4 đều fail
   tiêu chí đã đăng ký; tạo bot paper/futures testnet từ một ứng viên fail
   sẽ là phá vỡ kỷ luật pre-register của cả 4 đợt.
