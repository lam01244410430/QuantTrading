# Kết quả nghiên cứu đợt 5: sửa cơ chế thoát hedge (chạy thật, 2026-12-10)

Plan đăng ký trước: `docs/research-deflated-sharpe-plan-round5.md`
(commit plan trước khi chạy, commit `dc91bb8`; code `749d123`, fix reserve
`030898f`). Runner: `scripts/research_deflated_sharpe.py` (thêm nhánh I1–I4).
Kết quả từng run (JSON + manifest):
`research/deflated-sharpe-2026-12/I1.json` … `I4.json`, cập nhật
`summary.json` (**31 records: C0–C10 + R1–R10 + H1–H4 + I1–I4**, chuỗi N
liên tục 60 → 64 — đã kiểm tra đủ 27 records C0–H4 trước khi chạy).
Nhánh: `research/round5-hedge-exit` (từ `feat/short-hedge-backtest`
`19170a9`). Không merge main, không deploy, không tạo bot, không đổi gate,
không đổi luật verdict, không đổi code execution/bot/live, không đọc hay
dùng key futures.

Đợt 4 kết thúc ở **N = 60**. Đợt 5 chạy 4 ứng viên, +4 trials, N cuối **64**.

## Kết luận: KHÔNG ứng viên nào đậu cả bốn tiêu chí — báo fail là fail

Tiêu chí đậu đăng ký trước (tất cả phải đạt cùng lúc): verdict "good"
(OOS Sharpe > 0, efficiency ≥ 0.5, ≥ 8/15 fold lãi) VÀ deflated ≥ 0.6 ở N
tích lũy của chính ứng viên VÀ holdout không thảm hơn R2b (−20.67%) VÀ
tiêu chí phụ bắt buộc: **không fold thắng nào của R2b bị lật thành lỗ**.

- **I1, I2, I4 qua 3 tiêu chí đầu** (verdict 9/15, deflated 66.27–66.90%,
  holdout −11.44% … −11.97%) **nhưng đều FAIL tiêu chí phụ: fold 4
  (+3.49% ở R2b) vẫn lật thành lỗ ở cả ba** (I1 −11.96%, I2 −8.29%,
  I4 −8.79%). I1 còn làm fold 4 TỆ HƠN H1 (−11.96% so với −8.79%).
- **I3 (overlay) fail cả 3 tiêu chí đầu lẫn tiêu chí phụ** — tệ nhất vòng:
  verdict "weak" (6/15 fold), deflated **57.49% < 0.6**, fold 4 −14.13%,
  và 3 fold phẳng 2022 mà hedge đã lật được ở vòng 4 thì lật NGƯỢC lại
  thành lỗ sâu (−15.40% / −14.36% / −5.44%).
- Dự đoán đăng ký trước trong plan đã đúng: sửa riêng cơ chế thoát chỉ di
  chuyển fold 4 ~±1–3 điểm %, vì phần nhả lại của hedge trong fold 4 chỉ
  −158,61 USDT trên tổng khoảng cách −1.612,87 USDT so với R2b; số hạng
  chi phối là chân long period 60. Vòng 5 đo được chính xác điều đó thay
  vì đoán.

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
trials = N tích lũy và trial variance đã đăng ký trước (R2b 0.1081); số
trong ngoặc là upper bound với variance 0.

| ID | Ứng viên | OOS Sharpe | In-sample | Hiệu quả | Fold có lãi | Fills OOS (hedge) | Trial var. dùng | N tích lũy | Deflated (var0) | Holdout Sharpe | Holdout return | Fills holdout | Đậu cả 4? |
|----|----------|-----------:|----------:|---------:|------------:|------------------:|----------------:|-----------:|--------------:|---------------:|---------------:|--------------:|:--------:|
| R2b | baseline đợt 2 (momentum, top_k 2, equal) | 1.0328 | 1.3606 | 0.7591 | 7/15 | 351 (0) | 0.1081 | 38 | 74.56% (—) | −0.7331 | −20.67% | 29 | — |
| H1 | hedge 25%, confirm 1 (base vòng 5) | 0.9853 | 1.2912 | 0.7631 | **9/15** | 355 (21) | 0.1081 | 57 | **67.54%** (97.89%) | −0.2211 | −9.59% | 32 | KHÔNG |
| I1 | trailing stop 10%, đóng toàn bộ | 0.9772 | 1.2058 | 0.8104 | **9/15** | 393 (59) | 0.1081 | 61 | **66.30%** (97.80%) | −0.3068 | −11.85% | 45 | KHÔNG |
| I2 | trailing 5%, đóng một phần 50% | 0.9787 | 1.2902 | 0.7585 | **9/15** | 365 (31) | 0.1081 | 62 | **66.27%** (97.82%) | −0.3295 | −11.97% | 34 | KHÔNG |
| I3 | overlay: long được chọn khi hedge mở | 0.8690 | 1.0326 | 0.8416 | 6/15 | 467 (21) | 0.1081 | 63 | 57.49% (96.29%) | −0.5093 | −18.37% | 79 | KHÔNG |
| I4 | stop chặt 10% → 5% | 0.9910 | 1.3035 | 0.7603 | **9/15** | 359 (25) | 0.1081 | 64 | **66.90%** (97.95%) | −0.2941 | −11.44% | 34 | KHÔNG |

Khoảng tin cậy bootstrap 5–95% của Sharpe OOS (trong từng file JSON,
`robustness.sharpe_low/high`): I1 0.14…1.82, I2 0.14…1.84, I3 0.00…1.72,
I4 0.17…1.85 (H1: 0.15…1.84). Số round trip OOS (`robustness.trades`,
chỉ tính long — fills hedge tách riêng): 77 cho I1/I2/I4, **110 cho I3**
(H1: 77). OOS return toàn kỳ (từ equity curve): R2b 502.25%, H1 449.36%,
I1 439.68%, I2 439.02%, **I3 322.19%**, I4 457.07%.

## Bảng fold-by-fold I so với R2b và H1 (tiêu chí phụ)

Return từng fold (%), cửa sổ test 100 bar. Fold thắng của R2b in đậm.
**Chỉ fold 4 lật từ thắng thành lỗ ở I1/I2/I4 — nhưng một fold là đủ để
fail tiêu chí phụ.** I3 cũng chỉ lật fold 4 trong số các fold thắng của
R2b, nhưng nó phá thêm 3 fold phẳng (1–3) mà hedge đã lật được ở vòng 4.

| Fold | Cửa sổ test | **R2b** | H1 | I1 | I2 | I3 | I4 |
|-----:|-------------|--------:|----:|----:|----:|----:|----:|
| 0 | 31/10/2021–08/02/2022 | **+18.20** | +19.01 | +21.06 | +18.94 | +20.74 | +19.01 |
| 1 | 08/02–19/05/2022 | 0.00 | **+8.14** | **+6.83** | **+4.08** | −15.40 | **+8.14** |
| 2 | 19/05–27/08/2022 | 0.00 | **+4.37** | **+7.68** | **+2.28** | −14.36 | **+4.37** |
| 3 | 27/08–05/12/2022 | 0.00 | **+1.59** | **+1.89** | **+0.85** | −5.44 | **+1.59** |
| 4 | 05/12/2022–15/03/2023 | **+3.49** | **−8.79** | **−11.96** | **−8.29** | **−14.13** | **−8.79** |
| 5 | 15/03–23/06/2023 | −14.07 | −16.89 | −16.89 | −16.89 | −16.89 | −16.89 |
| 6 | 23/06–01/10/2023 | −1.82 | −23.04 | −23.04 | −22.88 | −23.04 | −23.20 |
| 7 | 01/10/2023–09/01/2024 | **+188.40** | +185.24 | +184.05 | +186.03 | +210.80 | +184.16 |
| 8 | 09/01–18/04/2024 | **+11.08** | +27.11 | +27.11 | +27.11 | +27.11 | +27.11 |
| 9 | 18/04–27/07/2024 | −24.14 | −22.30 | −22.30 | −22.30 | −18.21 | −22.30 |
| 10 | 27/07–04/11/2024 | −33.92 | −26.57 | −27.00 | −25.06 | −15.22 | −26.46 |
| 11 | 04/11/2024–12/02/2025 | **+194.65** | +194.65 | +194.65 | +194.65 | +194.65 | +194.65 |
| 12 | 12/02–23/05/2025 | **+15.32** | +11.51 | +11.08 | +13.38 | +13.39 | +13.58 |
| 13 | 23/05–31/08/2025 | **+25.17** | +14.21 | +14.21 | +14.21 | +14.21 | +14.21 |
| 14 | 31/08–08/12/2025 | −14.57 | −11.10 | −11.78 | −11.10 | −11.10 | −11.10 |

## Phân rã fold 4 — vì sao mỗi cơ chế thoát làm đúng những gì nó làm

Phân tích bằng cách chạy lại engine trên dữ liệu cache thật (script
`/tmp/r5-dissect.py` trên Oregon — phân tích lại, không phải trial).

- **I1 (trailing 10%): fold 4 TỆ HƠN H1 (−11.96% vs −8.79%).** Cơ chế đã
  xác minh bằng fills: trailing đóng short gốc 2022 từ rất sớm — mở
  03/01/2022 @ 47.262,54, đóng **02/02/2022 @ 38.713,94** (BTC hồi 10% từ
  đáy ~35k), chỉ lãi ~+528 USDT thay vì ~+1.687 nếu giữ tới 14/01/2023
  như H1 — rồi biến cả năm 2022 thành **~12 round trip** (59 fills hedge
  OOS so với 21 của H1): đóng 01/03 @ 43.181,58 (lỗ), đóng 10/03 @
  41.962,67 (lãi), đóng 23/03 @ 42.385 (lỗ), mở lại cùng ngày @ 42.343
  rồi đóng 28/03 @ 46.851 (lỗ); đóng 24/06 @ 21.121 (lãi), mở lại cùng
  ngày @ 21.100 rồi đóng 08/07 @ 21.636 (lỗ); đóng 29/07 @ 23.857 (lỗ);
  đóng 11/11 @ 17.611 (lãi).
  Vị thế đóng ngày 14/12/2022 @ 17.784,71 (qty 0,21205 — gấp 3,4 lần vị
  thế duy nhất 0,06176 của H1) là một vị thế mở lại ngày 13/11 @
  16.804,75, không phải short gốc. Rồi short MỚI mở 20/12 @ 16.430,66
  (qty 0,21373, notional ~3.511) đóng 13/01/2023 @ 18.856,04 — **lỗ
  ~−520 USDT**. Equity fold 4: I1 14.190,40 → 12.492,99 (−1.697,41) so
  với H1 13.645,82 → 12.445,93 (−1.199,90): chênh lệch −497,5 ≈ đúng
  khoản lỗ short mở lại này. Trailing giảm tổng lỗ ròng của leg hedge
  OOS (−415,09 so với −1.605,16 của H1 — chủ yếu nhờ cắt sớm short 2025)
  nhưng đánh đổi bằng việc không bao giờ giữ được vị thế bear lớn, và
  short mở lại thua đúng nhịp hồi tháng 1. Đây là bài học của vòng: thoát
  sớm + mở lại tự do = churn, không phải bảo vệ lãi.
- **I2 (partial 50% @ +5%): fold 4 −8.29%, tốt hơn H1 có 0,5 điểm %.**
  Fills xác minh: trong cửa sổ fold 4 chỉ có ĐÚNG MỘT fill hedge — đóng
  nửa còn lại ngày 14/01/2023 @ 19.939,98 (qty 0,03088 = đúng một nửa
  0,06176 của H1). Nửa đầu đã đóng trước fold 4 (trigger +5% chạm lần
  đầu 23/11/2022 @ 16.603,11, như plan tính). Nhưng giá phải trả nằm ở
  fold 1–3: +4.08/+2.28/+0.85 so với +8.14/+4.37/+1.59 của H1 — gần như
  đúng một nửa, vì nửa đã đóng không bao giờ mở lại (vị thế còn mở chặn
  luật mở mới), nên nửa short đó bỏ lỡ phần còn lại của bear 2022. Hedge
  realized OOS −174,85 (tốt nhất vòng) nhưng OOS return 439,02% vẫn thấp
  hơn H1 449,36%.
- **I3 (overlay): fold 4 −14.13%, tệ nhất vòng; fold 1–3 lật ngược thành
  lỗ sâu.** Fills xác minh: overlay mua long ngay trong bear 2022 — fold
  1 mua XRP @ 0,877 + AVAX @ 86,39 ngày 09/02/2022, rồi SOL @ 103,26 +
  ETH @ 3.029,16 ngày 13/04/2022, DOGE @ 0,138 ngày 27/04/2022 (đúng mã
  momentum đã qua đỉnh như plan cảnh báo); fold 2 mua LINK @ 7,22, BNB @
  312,06, SOL @ 38,85, AVAX @ 28,54; fold 3 mua LINK @ 8,10, XRP @
  0,49, DOGE @ 0,122/0,085. Toàn bộ đều mua gần đỉnh momentum rồi rơi
  tiếp trong bear. Hedge fills vẫn 21 như H1 (leg short không đổi); fills
  long OOS tăng 355 → 467, round trip 77 → 110. Overlay còn làm OOS
  Sharpe rơi xuống 0,8690 và deflated 57,49% — dưới gate. Điểm sáng duy
  nhất: fold 7 +210,80% (so với 185,24% của H1) — nhưng không bù được
  thiệt hại ở bear. Kết luận dữ liệu: §10 của thiết kế đã đúng khi loại
  overlay — long ở regime xấu không có edge, hedge không cứu được chúng.
- **I4 (stop 5%): fold 4 −8.79%, GIỐNG HỆT H1 — đúng như dự đoán đăng ký
  trước.** Fills xác minh: trong fold 4 chỉ có đúng một fill hedge, đóng
  14/01/2023 @ 19.939,98, qty 0,06176 — đồng nhất với H1; equity đầu/cuối
  fold 4 đồng nhất (13.645,82 → 12.445,93). MAE short 2022 chỉ +1,96% <
  5% nên stop chặt không chạm tới nó. Ở fold 6, stop 5% có tác động thật
  nhưng ròng bằng không: short thứ hai (mở 02/09 @ 25.792,14) bị cắt
  19/09 @ 26.775,88 (high trong ngày chạm ngưỡng 5% 27.081,75) thay vì
  ~27.508 như H1 — tiết kiệm ~57 USDT — nhưng short MỚI mở lại 23/09 @
  26.566,85 rồi thua tiếp, nên fold 6 ròng còn tệ hơn H1 chút ít
  (−23,20% so với −23,04%). Stop chặt không sửa được whipsaw vì luật mở
  lại đưa vị thế mới vào ngay sau đó.

## Sự cố khi chạy I3 — và cách sửa (ghi rõ, không giấu)

Lần chạy đầu (log `/tmp/r5-run.log`): I1/I2 chạy xong, **I3 crash** trong
walk-forward với `ValidationError: EquityPoint.cash = '-0.0707...'` —
cash âm. Nguyên nhân đã xác minh bằng debug chạy lại (`/tmp/r5-debug-i3.py`,
`/tmp/r5-debug-i3b.py`): overlay cho phép long đầu tư gần hết cash trong
khi short đang mở; một print funding âm đẩy cash qua 0, rồi một lần đóng
short lỗ đẩy cash tới −58,96. Đây là lỗi mô hình do chính overlay tạo ra:
short 1x isolated margin phải ký quỹ toàn bộ notional, nhưng engine vòng 4
chỉ trừ phí khi mở short (không sao khi long và short không bao giờ cùng
tồn tại).

Sửa (commit `030898f`, **sửa bug trong code mới — không đổi định nghĩa ứng
viên, không đổi trial**): khi short đang mở, ngân sách mua long bị trừ đi
`hedge_notional` đang mở (reserve = ký quỹ isolated). Reserve không bao giờ
ràng buộc khi không có short mở, nên H1–H4 và I1/I2/I4 không bị ảnh hưởng
— kiểm chứng: chạy lại I1/I2 sau fix cho số **đồng nhất từng con số**
(I1 0,9772 / −0,3068 / 0,6630; I2 0,9787 / −0,3295 / 0,6627, cả hai lần
chạy). Kèm test hồi quy `test_overlay_never_drives_cash_negative` — test
này FAIL với đúng `ValidationError` khi tắt reserve, và xanh khi bật.
I1/I2 trong lần chạy đầu đã bị ghi đè bằng kết quả chạy lại đồng nhất;
JSON cuối ghi `code_version 030898f`.

## Cost scan phí futures (bắt buộc — đã chạy, không phải "not_run")

Mỗi ứng viên chạy lại walk-forward + holdout với phí futures taker {0,
0.0005, 0.001} (giữ phí spot 0.001, slippage 5 bps). Cost scan là chạy lại
cùng cấu hình, **không tính trial mới**.

| ID | Phí 0 | Phí 0.0005 (chính) | Phí 0.001 |
|----|-------|--------------------|-----------|
| I1 | OOS Sharpe 0.9801, return 443.68%, holdout −11.68% | 0.9772, 439.68%, −11.85% | 0.9742, 435.72%, −12.02% |
| I2 | 0.9798, 440.48%, −11.93% | 0.9787, 439.02%, −11.97% | 0.9776, 437.57%, −12.00% |
| I3 | 0.8701, 323.30%, −18.34% | 0.8690, 322.19%, −18.37% | 0.8680, 321.09%, −18.39% |
| I4 | 0.9923, 458.81%, −11.39% | 0.9910, 457.07%, −11.44% | 0.9898, 455.33%, −11.50% |

Kết luận: phí futures gần như không ảnh hưởng kết quả (chênh lệch < 1,5
điểm % return giữa phí 0 và phí gấp đôi) — như vòng 4. Phí không phải là
thứ quyết định vòng này; churn sau thoát sớm và long mua đỉnh momentum
mới là thứ quyết định.

## Kiểm chứng lại từng con số

- **I1/I2 đồng nhất sau fix reserve:** chạy hai lần (trước và sau commit
  `030898f`), headline OOS Sharpe / holdout Sharpe / deflated giống hệt
  nhau — fix không chạm tới ứng viên không-overlay.
- **Phân rã fold 4:** chạy lại WF bằng cách gọi trực tiếp
  `backend.rotation` (không qua runner) cho H1/I1/I2/I3/I4 — OOS Sharpe,
  fold lãi, fold 4, hedge realized/funding đều khớp chính xác với JSON
  runner đã ghi; equity đầu/cuối fold 4 của H1 và I4 đồng nhất từng xu.
- **Cơ chế I1:** liệt kê toàn bộ fills hedge 2022 của I1 — 12 round trip,
  vị thế đóng 14/12 @ 17.784,71 (qty 0,21205) và short mở lại 20/12 @
  16.430,66 đóng 13/01 @ 18.856,04 (lỗ ~−520) — khớp chênh lệch equity
  fold 4 I1 vs H1 (−497,5).
- **Cơ chế I3:** liệt kê long BUY fills trong fold 1–3 — XRP/AVAX/SOL/
  ETH/DOGE/LINK/BNB mua trong bear, đúng các mã momentum dương mà plan
  đã nêu trước.
- **Cơ chế I4:** fills hedge fold 6 của I4 so với H1 — short đầu đồng
  nhất, short thứ hai cắt sớm 19/09 @ 26.775,88, short thứ ba mở lại
  23/09 @ 26.566,85.
- **Dữ liệu:** `data_sha256` các run đợt 5 giống hệt R2b
  (`86b575eaa9e670f…`); funding cache 6.480 prints dùng lại, `funding_sha256`
  giống hệt vòng 4 (`91633865b6166e91…`); `code_version` trong manifest các
  run đợt 5: `030898f`.
- Chạy lại:

```bash
cd ~/QuantTrading   # nhánh research/round5-hedge-exit
.venv/bin/python scripts/research_deflated_sharpe.py \
  --out-dir research/deflated-sharpe-2026-12 --trials-start 60 \
  --candidates I1,I2,I3,I4
```

## Test (code vòng này)

- Mới: `backend/tests/test_rotation_hedge.py` — 7 test (trailing đóng toàn
  bộ khi hồi 10% từ đáy, không đóng khi hồi chưa tới ngưỡng, partial 50%
  (nửa còn lại đóng khi reclaim, không kích hoạt lại trigger đã dùng),
  overlay (long được chọn khi hedge đang mở; control không-overlay không
  có long nào), stop 5% cắt khi stop 10% không cắt, schema từ chối partial
  không trailing / trailing ≤ 0 / partial ngoài (0, 1), và regression test
  overlay không bao giờ đẩy cash âm) — **7 passed**.
- Hồi quy: bộ test đích (rotation / rotation-bots / walk-forward /
  robustness / research-lab / manifest / features / composite / logistic)
  **218 passed, 6 skipped** (vòng 4: 211 — đúng +7 test mới); offline core
  `pytest` (theo CI) **163 passed**; full `backend/tests` **398 passed,
  131 skipped, 90 errors** — baseline không có code mới cũng **392 passed,
  131 skipped, 90 errors** (đúng −6 test mới), nên 90 errors đều là lỗi
  môi trường có sẵn (fixture cần Postgres live, `CREATE DATABASE` trên
  localhost không có DB — cùng loại với 14 errors `test_credentials.py`
  của vòng 4; 0 error ở rotation/hedge/research). Ruff trên `backend` +
  `scripts`: sạch (`ruff check`; `ruff format` vốn đã không sạch từ trước
  trên cả code cũ, không phải chuẩn của repo).
- `backend/openapi.json` tái sinh bằng `python -m backend.export_openapi`
  theo đúng quy trình trong `docs/api-contract.md` (thêm 3 field mới của
  `HedgeConfig`).

## Chưa chạy / chưa thử — ghi rõ, không giấu

- Không có ứng viên nào "chưa chạy": cả 4 lượt I1–I4 đều chạy xong bằng
  pipeline thật (I3 cần một lần sửa bug engine giữa chừng — xem mục sự cố;
  I1/I2 đã chạy lại sau fix và cho số đồng nhất). Không dùng dữ liệu
  SYNTH/giả ở bất kỳ hàng nào.
- Không code execution/bot/paper/futures adapter trong vòng này — chỉ
  backtest để đo, đúng phạm vi đã duyệt. Không giao dịch futures thật,
  không tạo bot, không đọc key futures.
- Đĩa Oregon chỉ còn **~603M free (99%)** cuối vòng (đầu vòng 5 là ~2.6G)
  — phình ra do các bundle video/remotion trong `/tmp` của task khác,
  không phải do vòng này (vòng này chỉ ghi 4 JSON nhỏ + log). Vòng sau
  nên dọn `/tmp` hoặc mở rộng đĩa trước khi build nặng.

## Hướng tiếp theo (N tiếp tục từ 64 — không reset)

Đợt này đã đóng: không thử thêm gì ngoài plan. Ba kết luận đặt ra cho Lam:

1. **Cơ chế thoát không cứu được fold 4 — đã đo xong.** Trailing/partial/
   stop đều chỉ di chuyển fold 4 trong khoảng −11.96% … −8.29%, và trailing
   còn làm tệ hơn vì churn + mở lại. Overlay thì phá cả 3 fold phẳng.
   Không nên vặn tiếp bất kỳ cần gạt thoát hedge nào trong khung hiện tại.
2. **Confound period — câu hỏi của vòng 6, cần Lam duyệt riêng.** Phân
   tích trước của vòng 5 (đã xác minh): fold 4 lật chủ yếu vì chân long
   period 60 của ứng viên hedge (−1.041,29 USDT) so với period 20 mà R2b
   chọn ở fold 4 (+412,97 USDT) — hedge chỉ đóng góp −158,61 USDT. Ứng
   viên vòng 6 cần thử: hedge overlay trên grid period [20, 60] (để chân
   long chọn tham số như R2b, mỗi ứng viên tốn 2 trials, variance tính
   lại từ grid thật thay vì proxy R2b) — nhưng đó là thay đổi thiết kế
   nghiên cứu, không tự làm trong một đợt.
3. **Không tạo bot từ đợt này.** Cả 4 ứng viên đều fail tiêu chí đã đăng
   ký; I3 còn fail cả gate deflated. Tạo bot paper/futures testnet từ một
   ứng viên fail sẽ là phá vỡ kỷ luật pre-register của cả 5 đợt.
