# Kết quả nghiên cứu đợt 3: nâng cấp bot rotation (chạy thật, 2026-12-10)

Plan đăng ký trước: `docs/research-deflated-sharpe-plan-round3.md`
(commit plan trước khi chạy, commit `27546ea`).
Runner: `scripts/research_deflated_sharpe.py` (chỉ sửa runner — tổng quát hóa
`run_rotation_variant` thêm `feature`/`weighting`/`top_k`/`rebalance_bars`,
không sửa `backend/`). Kết quả từng run (JSON + manifest):
`research/deflated-sharpe-2026-12/R5.json` … `R10.json`, cập nhật
`summary.json` (23 records: C0–C10 + R1–R10).
Nhánh: `research/round3-perfect-bot`. Không merge main, không deploy, không
đổi gate, không đổi luật verdict, không đổi logic giao dịch/bot.

Đợt 2 kết thúc ở **N = 44**. Đợt 3 chạy 6 ứng viên, +12 trials, N cuối **56**.

## Kết luận: KHÔNG ứng viên nào đậu cả ba tiêu chí — báo fail là fail

Tiêu chí đậu đăng ký trước (cả ba phải đạt cùng lúc): verdict "good"
(OOS Sharpe > 0, efficiency ≥ 0.5, ≥ 8/15 fold lãi) VÀ deflated ≥ 0.6 ở N
tích lũy của chính ứng viên VÀ holdout không thảm hơn R2b (−20.67%).

- **R5** (inverse-volatility) là ứng viên gần nhất: deflated **0.6173 — QUA
  0.6**, nhưng verdict vẫn "weak" (**7/15 fold**, vẫn thiếu 1 fold như R2b)
  và holdout **−21.21%**, tệ hơn R2b −20.67% một chút. Fail 2/3 tiêu chí.
- R6/R8 (top_k=3): holdout tốt hẳn (−12.63% / −11.64%) nhưng verdict sụp
  xuống **4/15 fold** — tệ nhất đợt. Fail.
- R7/R9 (ma_gap): trial variance nổ (0.2507 / 0.2726), deflated rớt xuống
  0.2534 / 0.1114; holdout R7 tệ nhất đợt (−27.16%). Fail.
- R10 (ma_gap + top_k=3): 7/15 fold, deflated 0.5361 (gần 0.6 nhưng không
  qua), holdout −23.18%. Fail.

**Không có bot mới nào được tạo từ đợt này.** R2b vẫn là cấu hình tốt nhất
tính đến nay (deflated 0.7456 ở N=38, verdict weak 7/15), và bot paper R2b
đang chạy live không thay đổi.

## Bảng kết quả (số chạy thật, không ước lượng)

Fee 0.001, slippage 5 bps, vốn 10.000 USDT, allocation 100%, objective
`sharpe`, walk-forward train 300 / test 100 bar. OOS Sharpe = Sharpe trên
các cửa sổ test của walk-forward. Holdout chính = 365 ngày cuối
(2025-12-09 → 2026-12-08), tham số đóng băng (mode các fold), chạy 1 lần
duy nhất. Deflated = `robustness.analyse()` trên equity curve OOS với
trials = N tích lũy và trial variance của chính run đó.

| ID | Ứng viên | OOS Sharpe | In-sample | Hiệu quả | Fold có lãi | Fills OOS | Trial var. | N tích lũy | Deflated | Holdout Sharpe | Holdout return | Fills holdout | Đậu cả 3? |
|----|----------|-----------:|----------:|---------:|------------:|----------:|-----------:|-----------:|---------:|---------------:|---------------:|--------------:|:--------:|
| R2b | baseline đợt 2 (momentum, top_k 2, equal) | 1.0328 | 1.3606 | 0.7591 | 7/15 | 351 | 0.1081 | 38 | 74.56% | −0.7331 | −20.67% | 29 | — |
| R5 | + inverse_volatility | 0.9768 | 1.3694 | 0.7133 | 7/15 | 348 | 0.1375 | 46 | **61.73%** | −0.7810 | −21.21% | 29 | KHÔNG |
| R6 | top_k 3 | 0.7743 | 1.3647 | 0.5673 | 4/15 | 483 | 0.1192 | 48 | 49.49% | −0.4355 | −12.63% | 40 | KHÔNG |
| R7 | ma_gap | 0.8170 | 1.2851 | 0.6358 | 6/15 | 363 | 0.2507 | 50 | 25.34% | −1.2562 | −27.16% | 25 | KHÔNG |
| R8 | top_k 3 + inverse_volatility | 0.7608 | 1.3417 | 0.5670 | 4/15 | 483 | 0.1414 | 52 | 41.80% | −0.4104 | −11.64% | 40 | KHÔNG |
| R9 | ma_gap + inverse_volatility | 0.6082 | 1.2605 | 0.4826 | 5/15 | 362 | 0.2726 | 54 | 11.14% | −0.5073 | −15.21% | 28 | KHÔNG |
| R10 | ma_gap + top_k 3 | 0.7344 | 1.1778 | 0.6236 | 7/15 | 500 | 0.0885 | 56 | 53.61% | −1.1833 | −23.18% | 34 | KHÔNG |

Khoảng tin cậy bootstrap 5–95% của Sharpe OOS (trong từng file JSON,
`robustness.sharpe_low/high`): R5 0.01…1.86, R6 −0.13…1.64, R7 −0.12…1.71,
R8 −0.12…1.62, R9 −0.33…1.51, R10 −0.20…1.54. Chỉ R5 có khoảng không chứa 0
(trừ R2b đợt 2). Số round trip OOS (`robustness.trades`): R5 98, R6 120,
R7 118, R8 120, R9 118, R10 157 (R2b: 101).

## Dữ liệu thật dùng trong đợt này

- Binance Spot public klines (`data-api.binance.vision`, không key, không
  lệnh thật), chỉ nến đã đóng. Rotation 10 symbol 1d 2021-01-01 → 2026-12-08,
  `data_sha256 86b575eaa9e670f…` — **giống hệt C9/R2b**, nên R5–R10 so sánh
  trực tiếp được với R2b. Dữ liệu thô cache ngoài git
  (`/tmp/quanttrade-deflated-sharpe/` trên Oregon); hash + symbol/interval/
  khoảng ngày trong manifest đủ để fetch lại và tái hiện.
- `code_version` trong manifest các run đợt 3: `27546ea` (commit plan +
  runner tổng quát hóa, nhánh `research/round3-perfect-bot`).
- Cost scan: `cost_scenarios: "not_run"` cho mọi ứng viên (như đợt 1–2 —
  các hàm walk-forward riêng không có cost scan). Không bịa số scan.

## Đọc từng ứng viên (so với giả thuyết đăng ký trước)

- **R5 inverse_volatility: GẦN NHẤT, NHƯNG GIẢ THUYẾT SAI HƯỚNG Ở FOLD 6.**
  Deflated 61.73% — qua 0.6, nhưng đó là tiêu chí duy nhất qua được.
  Verdict vẫn 7/15: fold 5 cải thiện nhẹ (−14.07% → −12.53%), fold 14 cải
  thiện (−14.57% → −10.45%), fold 8 cải thiện (+11.08% → +17.51%) — nhưng
  **fold 6 sụp từ −1.82% (near-miss) xuống −20.59%**: chia vốn theo 1/ATR
  dồn trọng số vào các mã "êm" (ATR thấp), và đúng cửa sổ đó mã êm lại là
  mã thua — cơ chế chống tập trung đổi chỗ mã thống trị chứ không triệt
  tiêu rủi ro. Holdout: AVAX chỉ giảm từ −2010 xuống **−1858** (không phải
  ~−1000 như plan ước tính — ước tính đó sai vì trọng số inv-vol 0.04–0.09
  trong plan là chuẩn hóa trên cả 10 mã, còn engine chuẩn hóa lại trên 2 mã
  được chọn: kiểm chứng lại cho thấy AVAX thực tế chiếm **0.30–0.51** khi
  đi cặp với SOL/LINK/BNB — vì các mã kia cũng có ATR cao — và chiếm
  **1.00 vào 03/11 và 10/11**, khi AVAX là mã duy nhất còn qua được
  absolute filter nên nhận toàn bộ vốn đúng đoạn rơi cuối từ ~$8.7 về
  $7.0); đồng thời BNB (−298 → −413), LINK (−126 → −319), SOL (−240 → −283)
  đều lỗ nặng hơn vì nhận trọng số lớn hơn trong tháng 10. Holdout −21.21%
  tệ hơn R2b một chút. Kết luận: inverse-volatility là cải thiện thật về mặt
  ý tưởng nhưng yếu hơn nhiều so với ước tính, và không lật được fold nào —
  nó không bảo vệ được trường hợp chỉ còn một mã sống sót.
- **R6 top_k=3: HOLDOUT TỐT, VERDICT SỤP — BÀI HỌC NGƯỢC TRỰC GIÁC.**
  Holdout −12.63% (tốt hơn R2b gần 8 điểm %) vì mã crash chỉ chiếm 1/3 vốn.
  Nhưng verdict chỉ **4/15**: mã thứ ba — thường là mã trung bình — kéo
  các fold thắng mong manh xuống dưới 0: fold 0 +18.20% → −5.16%,
  fold 4 +3.49% → −2.68%, fold 12 +15.32% → −2.84%; fold 6 tệ hơn
  (−1.82% → −9.01%). Fold 9 cải thiện mạnh (−24.14% → −2.97%) nhưng không
  đủ bù. Verdict đếm fold (nhị phân), không đếm độ lớn — nên đa dạng hóa
  giúp holdout nhưng hại verdict. Đây là xung đột thật giữa hai thước đo,
  không phải nhiễu.
- **R7 ma_gap: CƠ CHẾ THOÁT SỚM LÀ THẬT, FEATURE LÀ THẤT BẠI.**
  Kiểm chứng bước 1 đúng là ma_gap(60) của AVAX lật âm 27/10, sớm hơn
  momentum(60) 3 tuần. Nhưng đổi cả feature sang ma_gap thì: trial variance
  nổ lên **0.2507** (R2b: 0.1081) — ma_gap period 20 và 60 hành xử rất khác
  nhau in-sample nên benchmark skill-less vọt lên, deflated rớt còn 25.34%;
  frozen period chuyển sang 20 (nhiễu hơn); holdout tệ nhất đợt (−27.16%,
  25 fills). Thoát sớm một mã không bù được việc chọn mã khác hẳn ở mọi
  nơi khác. Giả thuyết "mượt hơn, ít whipsaw hơn" sai: ma_gap bất ổn hơn
  momentum theo đúng thước đo trial variance.
- **R8 top_k=3 + inverse_volatility: HAI CÁCH CHỐNG TẬP TRUNG KHÔNG CỘNG
  HƯỞNG.** Holdout tốt nhất đợt (−11.64%) nhưng verdict vẫn 4/15 như R6 —
  top_k=3 chi phối verdict, inverse-vol không cứu được các fold mong manh.
  OOS Sharpe 0.7608, deflated 41.80%.
- **R9 ma_gap + inverse_volatility: TỆ NHẤT ĐỢT VỀ EDGE.** OOS Sharpe
  0.6082, efficiency **0.4826 — dưới 0.5** (không đạt cả tiêu chí efficiency
  của verdict), deflated 11.14%. Sự bất ổn của ma_gap (trial var 0.2726)
  chi phối toàn bộ; inverse-vol không bù được.
- **R10 ma_gap + top_k=3: GẦN VỀ DEFLATED NHỜ TRIAL VARIANCE THẤP.**
  Trial variance thấp nhất đợt (0.0885) kéo deflated lên 53.61% dù OOS
  Sharpe chỉ 0.7344; verdict 7/15 (bằng R2b/R5); holdout −23.18% tệ hơn
  R2b. Fail cả deflated lẫn holdout.

## So sánh với R2b (baseline đợt 2)

| | R2b (đợt 2) | Tốt nhất đợt 3 theo từng thước đo |
|---|---|---|
| OOS Sharpe | **1.0328** | R5 0.9768 (không ứng viên nào vượt) |
| Fold lãi | 7/15 | 7/15 (R5, R10 — bằng, không vượt) |
| Trial variance | 0.1081 | R10 0.0885 (thấp hơn) |
| Deflated (N) | 74.56% (N=38) | R5 61.73% (N=46) |
| Holdout return | −20.67% | R8 −11.64% (tốt hơn rõ) |
| Holdout Sharpe | −0.7331 | R8 −0.4104 (tốt hơn rõ) |

Không ứng viên nào cải thiện OOS Sharpe hay số fold lãi so với R2b. Chỉ
holdout (chống crash) là cải thiện thật — nhờ top_k=3 — nhưng đúng các ứng
viên đó lại xa verdict nhất. Ba đợt đã thử 56 trials: chưa có cấu hình nào
vừa qua verdict "good" vừa qua deflated 0.6.

## Kiểm chứng lại từng con số

- **Tính toán độc lập R5/R6:** chạy lại WF + holdout bằng cách gọi trực
  tiếp `backend.rotation` (không qua runner), so OOS Sharpe, efficiency,
  fold lãi, holdout Sharpe/return/fills và P&L từng mã ở holdout — tất cả
  khớp chính xác với JSON runner đã ghi (R5: OOS 0.9768, 7/15, holdout
  −21.21%, AVAX −1858.10; R6: OOS 0.7743, 4/15). Fold table R2b ở bước 1
  cũng khớp R2b.json (OOS 1.0328, 7/15, fills 351).
- **Dữ liệu:** `data_sha256` các run đợt 3 giống hệt R2b
  (`86b575eaa9e670f…`), cache Binance trên Oregon dùng lại từ đợt 2, không
  fetch mới — không có drift dữ liệu giữa các đợt.
- Chạy lại:

```bash
cd ~/QuantTrading   # nhánh research/round3-perfect-bot
.venv/bin/python scripts/research_deflated_sharpe.py \
  --out-dir research/deflated-sharpe-2026-12 --trials-start 44 \
  --candidates R5,R6,R7,R8,R9,R10
```

## Chưa chạy / chưa thử — ghi rõ, không giấu

- Không có ứng viên nào "chưa chạy": cả 6 lượt R5–R10 đều chạy xong bằng
  pipeline thật. Không dùng dữ liệu SYNTH/giả ở bất kỳ hàng nào.
- Cost scan không có cho ứng viên nào (ghi `cost_scenarios: "not_run"`),
  giống đợt 1–2. Không bịa số scan.
- Test: targeted walk_forward/robustness/research_lab/rotation/manifest/
  features/composite/logistic **188 passed, 1 skipped**; `tests/` 163
  passed; full `backend/tests` 374 passed, 213 skipped, 14 errors — 14
  errors đều ở `test_credentials.py`, do thiếu `QT_DATABASE_URL` (fixture
  Postgres live) trên host Oregon, **giống hệt khi chạy trên main sạch
  (đã kiểm chứng bằng stash)** — lỗi môi trường có sẵn, không do thay đổi
  đợt này. Ruff trên runner: sạch.

## Hướng tiếp theo (N tiếp tục từ 56 — không reset)

Đợt này đã đóng: không thử thêm gì ngoài plan. Nếu Lam muốn đi tiếp, theo
thứ tự ưu tiên từ dữ liệu đợt 3:

1. **Shorting / hedge khi regime xấu (cần đổi `backend/`, cần Lam duyệt
   thiết kế riêng).** Đây là hướng duy nhất có thể thắng 3 fold phẳng 2022
   (fold 1–3: BTC dưới SMA200 cả 100/100 ngày, long-only không thể lãi).
   Chỉ cần thắng 1 trong 3 fold đó thì R2b/R5 (7/15) đã thành 8/15 và qua
   verdict. Không có lever long-only nào ở đợt 3 làm được điều này — top_k,
   weighting, feature đều không chạm tới các fold phẳng. Thiết kế short/
   hedge trong rotation engine là việc lớn, không làm lén trong một đợt
   research.
2. **Nếu ở lại long-only: một đợt đăng ký riêng về tốc độ regime filter,
   với giả thuyết rõ ràng (không dò mù).** Giả thuyết: SMA200 chậm tới mức
   cả cửa sổ bear 100 bar đều phẳng; regime SMA nhanh hơn (ví dụ 50/100)
   sẽ cho chiến lược giao dịch các nhịp hồi trong bear và có cơ hội thắng
   fold phẳng. Đây là giả thuyết mới từ dữ liệu đợt 3 (khác với "dò
   regime_sma để tối ưu" mà đợt 2 đã cấm — phải đăng ký giá trị + lý do
   trước, và chấp nhận rủi ro whipsaw/thoát muộn hơn).
3. **Không nên** tiếp tục vặn top_k / weighting / feature momentum: đợt 3
   cho thấy các lever này chỉ đổi holdout (chống crash) chứ không tăng số
   fold lãi — ma_gap và top_k=3 còn làm verdict tệ đi. Vặn thêm là đốt
   trials (mỗi trial kéo benchmark deflated lên cho mọi ứng viên sau).
4. **Xung đột thước đo cần Lam quyết:** holdout tốt nhất đợt 3 (R8,
   −11.64%) lại có verdict tệ nhất (4/15). Nếu Lam coi chống crash
   (holdout) quan trọng hơn đếm fold, thì luật approval hiện tại
   (verdict trước, deflated sau) sẽ luôn loại đúng các cấu hình chống crash
   tốt nhất — đó là quyết định về luật, không phải về số liệu, và không
   được tự ý nới trong một đợt research.
