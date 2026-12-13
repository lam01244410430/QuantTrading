# Kết quả nghiên cứu đợt 6: mở grid period [20, 60] cho chân long hedge (chạy thật, 2026-12-11)

Plan đăng ký trước: `docs/research-deflated-sharpe-plan-round6.md`
(commit plan trước khi chạy, commit `b87e032`; code `1982293`). Runner:
`scripts/research_deflated_sharpe.py` (thêm nhánh J1–J4). Kết quả từng run
(JSON + manifest): `research/deflated-sharpe-2026-12/J1.json` …
`J4.json`, cập nhật `summary.json` (**35 records: C0–C10 + R1–R10 + H1–H4 +
I1–I4 + J1–J4**, chuỗi N liên tục 64 → 72 — đã kiểm tra đủ 31 records
C0–I4 trước khi chạy). Nhánh: `research/round6-hedge-period-grid` (từ
`research/round5-hedge-exit` `58e9344`). Không merge main, không deploy,
không tạo bot, không đổi gate, không đổi luật verdict, không đổi code
execution/bot/live, không đọc hay dùng key futures.

Đợt 5 kết thúc ở **N = 64**. Đợt 6 chạy 4 ứng viên, mỗi ứng viên 2 trials,
+8 trials, N cuối **72**.

## Kết luận: CẢ 4 ỨNG VIÊN ĐỀU ĐẬU CẢ BỐN TIÊU CHÍ — lần đầu tiên sau 6 đợt

Tiêu chí đậu đăng ký trước (tất cả phải đạt cùng lúc): verdict "good"
(OOS Sharpe > 0, efficiency ≥ 0.5, ≥ 8/15 fold lãi) VÀ deflated ≥ 0.6 ở N
tích lũy của chính ứng viên, tính bằng **trial variance thật từ grid**
VÀ holdout không thảm hơn R2b (−20.67%) VÀ tiêu chí phụ bắt buộc:
**không fold thắng nào của R2b bị lật thành lỗ**.

- **J1 (hedge 25%, confirm 1) là ứng viên tốt nhất vòng: OOS Sharpe
  1.0427 — cao hơn cả R2b (1.0328) — efficiency 0.7799, 10/15 fold lãi,
  deflated 71.37% ở N=66, holdout −9.59%.** Fold 4 lật lại thành lãi
  (+2.29%) như giả thuyết đăng ký trước.
- **J2 (hedge 25%, confirm 3) gần như đồng nhất với J1** (OOS 1.0436,
  deflated 71.18%, holdout −9.59%) — confirm 1 ≈ 3, lần thứ ba liên tiếp.
- **J3/J4 (hedge 50%) cũng đậu cả bốn tiêu chí, với holdout DƯƠNG
  +2.20%** (như H3/H4 vòng 4) nhưng OOS Sharpe (0.9558/0.9580) và deflated
  (65.48%/65.39%) thấp hơn J1/J2.
- **Không fold thắng nào của R2b bị lật thành lỗ ở bất kỳ ứng viên nào.**
  Fold 4 (+3.49% ở R2b) thành +2.29% (J1/J2) và +1.40% (J3/J4); fold 12
  co lại (15.32% → 11.51% / 7.69%) nhưng vẫn thắng; fold 8 về đúng mức
  R2b (11.08%) thay vì mức period-60 của H1 (27.11%).

**Chẩn đoán confound của vòng 5 đã đúng hoàn toàn:** khóa period 60 là
thứ duy nhất giữ fold 4 ở mức lỗ; mở grid là đủ để chân long chọn period
20 ở fold 4, trong khi hedge 2022 không đổi một fill nào (fold 1–3 giữ
nguyên như H1/H3).

**Chưa có bot mới nào được tạo từ đợt này.** Đậu cả bốn tiêu chí offline
không tự động tạo bot — xem "Hướng tiếp theo": bot paper R2b đang chạy
live không thay đổi cho tới khi Lam quyết.

## Bảng kết quả (số chạy thật, không ước lượng)

Fee spot 0.001, slippage 5 bps, vốn 10.000 USDT, allocation 100%, objective
`sharpe`, walk-forward train 300 / test 100 bar. Phí futures taker 0.0005
(VIP0 USDⓈ-M thật) cho leg hedge, funding từng print thật. OOS Sharpe =
Sharpe trên các cửa sổ test của walk-forward. Holdout chính = 365 ngày cuối
(2025-12-09 → 2026-12-08), tham số đóng băng = mode của các fold (cả 4 ứng
viên J đều freeze period 60 — xem bảng period), chạy 1 lần duy nhất.
Deflated = `robustness.analyse()` trên equity curve OOS với
trials = N tích lũy và **trial variance thật của chính run** (trung bình qua
15 fold của phương sai mẫu Sharpe in-sample giữa period 20 và 60); số
trong ngoặc là upper bound với variance 0.

| ID | Ứng viên | OOS Sharpe | In-sample | Hiệu quả | Fold có lãi | Fills OOS (hedge) | Trial var. dùng | N tích lũy | Deflated (var0) | Holdout Sharpe | Holdout return | Fills holdout | Đậu cả 4? |
|----|----------|-----------:|----------:|---------:|------------:|------------------:|----------------:|-----------:|--------------:|---------------:|---------------:|--------------:|:--------:|
| R2b | baseline đợt 2 (momentum, top_k 2, equal) | 1.0328 | 1.3606 | 0.7591 | 7/15 | 351 (0) | 0.1081 | 38 | 74.56% (—) | −0.7331 | −20.67% | 29 | — |
| H1 | hedge 25%, confirm 1, period freeze 60 | 0.9853 | 1.2912 | 0.7631 | 9/15 | 355 (21) | 0.1081 | 57 | 67.54% (97.89%) | −0.2211 | −9.59% | 32 | KHÔNG |
| J1 | hedge 25%, confirm 1, grid [20, 60] | **1.0427** | 1.3368 | **0.7799** | **10/15** | 372 (21) | **0.1045** | 66 | **71.37%** (98.44%) | −0.2211 | −9.59% | 32 | **ĐẬU** |
| J2 | hedge 25%, confirm 3, grid [20, 60] | **1.0436** | 1.3475 | 0.7745 | **10/15** | 372 (21) | **0.1045** | 68 | **71.18%** (98.45%) | −0.2211 | −9.59% | 32 | **ĐẬU** |
| J3 | hedge 50%, confirm 1, grid [20, 60] | 0.9558 | 1.2708 | 0.7521 | **10/15** | 369 (21) | **0.1007** | 70 | **65.48%** (97.54%) | **+0.2258** | **+2.20%** | 32 | **ĐẬU** |
| J4 | hedge 50%, confirm 3, grid [20, 60] | 0.9580 | 1.2922 | 0.7414 | **10/15** | 369 (21) | **0.1007** | 72 | **65.39%** (97.57%) | **+0.2258** | **+2.20%** | 32 | **ĐẬU** |

Khoảng tin cậy bootstrap 5–95% của Sharpe OOS (trong từng file JSON,
`robustness.sharpe_low/high`): J1 0.13…1.97, J2 0.13…1.97, J3 0.03…1.89,
J4 0.02…1.89 (R2b: 0.13…1.95; H1: 0.15…1.84). Số round trip OOS
(`robustness.trades`, chỉ tính long — fills hedge tách riêng): **101 cho
J1/J2 (bằng đúng R2b), 98 cho J3/J4** (H1: 77). OOS return toàn kỳ (từ
equity curve): R2b 502.25%, H1 449.36%, **J1 520.32%, J2 521.45%**,
J3 403.65%, J4 405.50% — **J1/J2 là những ứng viên hedge đầu tiên vượt
R2b cả về OOS Sharpe lẫn tổng return OOS**.

Deflated của J1 (71.37%) thấp hơn R2b (74.56%) dù OOS Sharpe cao hơn —
đúng như lý thuyết: N đã tăng 38 → 66 (benchmark skill-less cao hơn) và
variance thật 0.1045 gần bằng 0.1081 của R2b. Không có gì bất thường;
đây là giá của việc đếm trials trung thực.

## Bảng fold-by-fold J so với R2b, H1, H3 (tiêu chí phụ)

Return từng fold (%), cửa sổ test 100 bar. Fold thắng của R2b in đậm.
**Không fold thắng nào của R2b bị lật thành lỗ ở bất kỳ ứng viên J nào
— tiêu chí phụ đậu cho cả 4.** J1/J2 chỉ khác H1 ở các fold mà period
chọn khác 60 (4, 5, 6, 8, 9, 10, 13, 14); J3/J4 chỉ khác H3 ở fold 4,
5, 9, 10, 14.

| Fold | Cửa sổ test | **R2b** | H1 | H3 | J1 | J2 | J3 | J4 |
|-----:|-------------|--------:|----:|----:|----:|----:|----:|----:|
| 0 | 31/10/2021–08/02/2022 | **+18.20** | +19.01 | +19.76 | +19.01 | +19.01 | +19.76 | +19.76 |
| 1 | 08/02–19/05/2022 | 0.00 | **+8.14** | **+15.97** | **+8.14** | **+8.14** | **+15.97** | **+15.97** |
| 2 | 19/05–27/08/2022 | 0.00 | **+4.37** | **+8.01** | **+4.37** | **+4.37** | **+8.01** | **+8.01** |
| 3 | 27/08–05/12/2022 | 0.00 | **+1.59** | **+2.82** | **+1.59** | **+1.59** | **+2.82** | **+2.82** |
| 4 | 05/12/2022–15/03/2023 | **+3.49** | **−8.79** | **−9.59** | **+2.29** | **+2.29** | **+1.40** | **+1.40** |
| 5 | 15/03–23/06/2023 | −14.07 | −16.89 | −16.89 | −14.07 | −14.07 | −14.07 | −14.07 |
| 6 | 23/06–01/10/2023 | −1.82 | −23.04 | −25.19 | −4.52 | −4.52 | −25.19 | −25.18 |
| 7 | 01/10/2023–09/01/2024 | **+188.40** | +185.24 | +182.07 | +185.24 | +185.24 | +182.07 | +182.07 |
| 8 | 09/01–18/04/2024 | **+11.08** | +27.11 | +27.11 | +11.08 | +11.08 | +11.08 | +11.08 |
| 9 | 18/04–27/07/2024 | −24.14 | −22.30 | −23.04 | −24.86 | −24.79 | −25.57 | −25.44 |
| 10 | 27/07–04/11/2024 | −33.92 | −26.57 | −30.51 | −37.39 | −37.34 | −40.74 | −40.64 |
| 11 | 04/11/2024–12/02/2025 | **+194.65** | +194.65 | +194.65 | +194.65 | +194.65 | +194.65 | +194.65 |
| 12 | 12/02–23/05/2025 | **+15.32** | +11.51 | +7.69 | +11.51 | +11.51 | +7.69 | +7.69 |
| 13 | 23/05–31/08/2025 | **+25.17** | +14.21 | +14.21 | +25.17 | +25.17 | +25.17 | +25.17 |
| 14 | 31/08–08/12/2025 | −14.57 | −11.10 | −8.16 | −11.64 | −11.64 | −8.72 | −8.72 |

Đọc đúng bảng này:

- **Fold 4 lật lại thành lãi ở cả 4 ứng viên** — đây là thay đổi duy nhất
  mang tính quyết định của vòng, và nó đến từ chân long, không phải từ
  hedge (xem phân rã dưới đây).
- **Fold 6 cải thiện mạnh ở J1/J2 (−4.52% so với −23.04% của H1)** vì
  fold 6 chọn period 20 — cùng một hiệu ứng "period đúng" như fold 4,
  nhưng ở chiều ngược lại với kỳ vọng vòng 4 (whipsaw hedge ở fold 6
  được long period 20 bù lại phần lớn). Ở J3/J4 fold 6 chọn period 60
  nên giữ nguyên −25.19%/−25.18% như H3/H4.
- **Fold 10 tệ đi ở mọi ứng viên J** (−37.39%/−40.74% so với −26.57%/
  −30.51% của H1/H3) vì fold 10 chọn period 20 — period 20 thua ở fold
  này (R2b cũng −33.92% ở period 20). Đây là giá phải trả của việc mở
  grid: period 20 không thắng mọi fold. Fold 10 vốn đã lỗ ở cả R2b lẫn
  H nên không vi phạm tiêu chí phụ.
- **Fold 5 về đúng mức R2b (−14.07%) ở cả 4 ứng viên J** dù cùng chọn
  period 60 như H1 (−16.89%): hiệu ứng carry-over — OOS là một
  simulation liên tục, J vào fold 5 với vị thế cuối fold 4 của period 20
  (BTC mua 28/02, ETH mua 14/03) thay vì SOL/AVAX của period 60 như H1.
  Fold return không độc lập giữa các fold — plan đã ghi trước điều này.
- **Fold 8 và 13 về đúng mức R2b** (11.08% / 25.17%) vì chọn period 20:
  J đánh đổi lợi thế period-60 của H1 ở fold 8 (27.11%) để lấy lại fold
  4 và fold 6. Ròng vẫn lãi: 10/15 so với 9/15.

## Bảng period từng fold của mỗi ứng viên J (và R2b)

Period từng fold chọn theo in-sample Sharpe của cửa sổ train. J1/J2 có
bản đồ period **đồng nhất từng fold với R2b** — hedge 25% không làm lệch
lựa chọn period in-sample; J3/J4 chỉ khác ở fold 6 (chọn 60 thay vì 20
vì hedge 50% làm lệch Sharpe in-sample của cửa sổ train đó).

| Fold | 0 | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 | 11 | 12 | 13 | 14 |
|------|---|---|---|---|---|---|---|---|---|---|----|----|----|----|----|
| R2b | 60 | 60 | 20 | 60 | **20** | 60 | 20 | 60 | 20 | 60 | 20 | 60 | 60 | 20 | 60 |
| J1 | 60 | 60 | 20 | 60 | **20** | 60 | 20 | 60 | 20 | 60 | 20 | 60 | 60 | 20 | 60 |
| J2 | 60 | 60 | 20 | 60 | **20** | 60 | 20 | 60 | 20 | 60 | 20 | 60 | 60 | 20 | 60 |
| J3 | 60 | 60 | 20 | 60 | **20** | 60 | **60** | 60 | 20 | 60 | 20 | 60 | 60 | 20 | 60 |
| J4 | 60 | 60 | 20 | 60 | **20** | 60 | **60** | 60 | 20 | 60 | 20 | 60 | 60 | 20 | 60 |

Frozen period cho holdout (mode của các fold — 60 xuất hiện 9 lần,
20 xuất hiện 6 lần): **60 cho cả 4 ứng viên J**. Vì vậy holdout của
J1/J2 đồng nhất từng con số với H1 (−9.5944%), và của J3/J4 đồng nhất
với H3 (+2.2033%) — kiểm chứng độc lập, không phải trùng hợp.

## Phân rã fold 4 — vì sao nó lật lại (đã xác minh bằng fills)

Chạy lại engine trên dữ liệu cache thật (script `/tmp/r6-fold4.py` trên
Oregon — phân tích lại, không phải trial). J1, fold 4
(05/12/2022–15/03/2023):

- **Equity đầu fold 4 của J1 là 13.645,82 — đồng nhất từng xu với H1.**
  Folds 0–3 của J1 và H1 đồng nhất (cùng period được chọn ở các fold đó
  và cùng một short 2022), nên hai run bước vào fold 4 từ đúng một
  trạng thái. Đây là phép so sánh sạch nhất có thể: mọi khác biệt trong
  fold 4 chỉ đến từ period của fold 4.
- **Hedge trong fold 4 của J1 đồng nhất với H1:** fill duy nhất là
  hedge_close 14/01/2023 @ 19.939,98, qty 0,06176 — đúng vị thế short
  2022 của H1, đóng ở reclaim như H1. Hedge không đổi gì ở fold 4.
- **Chân long của J1 xoay đúng như R2b:** BUY đầu tiên 17/01/2023 —
  SOL @ 23,59 + AVAX @ 16,75 — rồi ADA → TRX → LINK → BTC → ETH, đúng
  chuỗi rotation mà plan vòng 5 đã ghi cho R2b period 20. Equity cuối
  fold 4: **13.958,94 (+313,12 USDT, +2,29%)** so với H1 12.445,93
  (−1.199,90 USDT).
- J3 fold 4: equity 15.422,69 → 15.638,30 (+215,61 USDT, +1,40%).
  Hedge_close cùng ngày, cùng giá, qty 0,12200 (gấp đôi — hedge 50%);
  long mua cùng các mã, notional lớn hơn theo equity. Hedge 50% nhả lại
  nhiều hơn nên fold 4 chỉ còn +1,40% thay vì +2,29%, nhưng vẫn lãi.

Kết luận: **fold 4 lật lại hoàn toàn nhờ chân long period 20, hedge
không đóng góp gì thêm và cũng không cản gì thêm.** Confound đã gỡ sạch.

## Leg hedge — vẫn lỗ ròng OOS, nhưng không còn là thứ quyết định verdict

| ID | Hedge realized OOS | Funding OOS | Bars mở | Fills hedge | Holdout realized | Holdout funding |
|----|-------------------:|------------:|--------:|------------:|-----------------:|----------------:|
| H1 | −1.605,16 | +222 | 538 | 21 | +626,89 | +48,05 |
| J1 | −1.915,72 | +234,07 | 538 | 21 | +626,89 | +48,05 |
| J2 | −1.860,88 | +219,30 | 517 | 21 | +626,89 | +48,05 |
| J3 | −2.756,57 | +425,40 | 538 | 21 | +1.253,79 | +96,55 |
| J4 | −2.669,21 | +400,05 | 517 | 21 | +1.253,79 | +96,55 |

Leg hedge tự nó vẫn lỗ ròng OOS ở cả 4 ứng viên (như vòng 4–5: 9/10
round trip whipsaw lỗ, chỉ short 2022 lãi lớn). Điểm khác của vòng này:
**lỗ hedge không còn đủ để kéo verdict xuống**, vì chân long period 20
bù lại ở fold 4 và fold 6. Funding vẫn là tailwind nhỏ (+219…+425 USDT)
nhưng không phải thứ quyết định.

## Trial variance thật — đúng như plan đăng ký, gần R2b

Variance thật từ grid [20, 60] của từng run: **J1/J2 0.1045, J3/J4
0.1007** — gần 0.1081 của R2b như plan dự đoán (kiểm chứng cơ chế cho
0.1045 ở H1-shape). Không cần proxy nữa, và cũng không có gì bất thường
để giấu: variance thật thấp hơn R2b một chút vì hedge làm phẳng bớt
chênh lệch Sharpe in-sample giữa hai period. Số upper bound variance-0
(97.54–98.45%) vẫn ghi trong từng JSON để đối chiếu; phán quyết dùng số
chính 65.39–71.37%.

## Cost scan phí futures (bắt buộc — đã chạy, không phải "not_run")

Mỗi ứng viên chạy lại walk-forward + holdout với phí futures taker {0,
0.0005, 0.001} (giữ phí spot 0.001, slippage 5 bps). Cost scan là chạy lại
cùng cấu hình, **không tính trial mới**.

| ID | Phí 0 | Phí 0.0005 (chính) | Phí 0.001 |
|----|-------|--------------------|-----------|
| J1 | OOS Sharpe 1.0437, return 521.96%, holdout −9.57% | 1.0427, 520.32%, −9.59% | 1.0416, 518.69%, −9.62% |
| J2 | 1.0447, 523.09%, −9.57% | 1.0436, 521.45%, −9.59% | 1.0425, 519.81%, −9.62% |
| J3 | 0.9580, 406.34%, +2.27% | 0.9558, 403.65%, +2.20% | 0.9536, 400.99%, +2.14% |
| J4 | 0.9602, 408.19%, +2.27% | 0.9580, 405.50%, +2.20% | 0.9558, 402.83%, +2.14% |

Kết luận: phí futures gần như không ảnh hưởng kết quả (chênh lệch < 0,7
điểm % return giữa phí 0 và phí gấp đôi) — như vòng 4–5. Phí không phải
là thứ quyết định vòng này; period của chân long mới là thứ quyết định.

## Kiểm chứng lại từng con số

- **Tính toán độc lập J1–J4:** chạy lại WF bằng cách gọi trực tiếp
  `backend.rotation` (không qua runner, script `/tmp/r6-verify.py` trên
  Oregon), so OOS Sharpe, efficiency, fold lãi, trial variance, fold 4,
  hedge realized/funding/fills/bars — **tất cả khớp chính xác với JSON
  runner đã ghi cho cả 4 ứng viên**; `verdict()` trả về `"good"` cho cả
  4 (kiểm chứng bằng hàm verdict thật, không tính tay).
- **Bản đồ period:** chạy lại WF cho R2b và J1–J4, lấy period từng fold
  từ `report.folds` — J1/J2 đồng nhất với R2b từng fold; J3/J4 chỉ khác
  fold 6. Frozen period 60 cho cả 4 (mode 9 vs 6).
- **Cơ chế fold 4:** liệt kê toàn bộ fills trong cửa sổ fold 4 của J1
  và J3 — hedge_close 14/01/2023 @ 19.939,98 đồng nhất với H1 (J1 qty
  0,06176; J3 qty 0,12200), BUY long đầu tiên 17/01/2023 SOL @ 23,59 +
  AVAX @ 16,75, đúng chuỗi rotation period 20 của R2b; equity đầu/cuối
  fold 4 của J1 (13.645,82 → 13.958,94) và J3 (15.422,69 → 15.638,30).
- **Holdout đồng nhất với H1/H3:** J1/J2 holdout Sharpe/return/fills
  (−0,2211 / −9,5944% / 32) giống hệt H1; J3/J4 (+0,2258 / +2,2033% /
  32) giống hệt H3 — đúng như kỳ vọng vì frozen period đều là 60 và
  hedge config đều như nhau.
- **Long fills J1/J2 = 351, bằng đúng R2b** (372 fills OOS trừ 21 fills
  hedge) — vì bản đồ period đồng nhất với R2b nên chân long giao dịch
  đúng các lệnh của R2b, chỉ thêm leg hedge.
- **Dữ liệu:** `data_sha256` các run đợt 6 giống hệt R2b
  (`86b575eaa9e670f…`); funding cache 6.480 prints dùng lại,
  `funding_sha256` giống hệt vòng 4–5 (`91633865b6166e91…`);
  `code_version` trong manifest các run đợt 6: `1982293`.
- Chạy lại:

```bash
cd ~/QuantTrading   # nhánh research/round6-hedge-period-grid
.venv/bin/python scripts/research_deflated_sharpe.py \
  --out-dir research/deflated-sharpe-2026-12 --trials-start 64 \
  --candidates J1,J2,J3,J4
```

## Test (code vòng này)

- Mới: `backend/tests/test_rotation_hedge.py` — 3 test (walk-forward
  hedge + grid period 2 giá trị: `combinations == 2`, `sharpe_variance`
  thật > 0, từng fold chỉ chọn period trong grid, hedge vẫn mở khi
  grid được dò; control grid freeze [60] có variance 0 theo định nghĩa;
  đổi period giữa chừng khi hedge đang mở: sổ cái hedge + cash không
  hỏng, và switch có hiệu lực thật — equity/fills khác với chạy period
  cố định) — **3 passed**.
- Hồi quy: bộ test đích (rotation / rotation-bots / walk-forward /
  robustness / research-lab / manifest / features / composite / logistic)
  **221 passed, 6 skipped** (vòng 5: 218 — đúng +3 test mới); offline
  core `pytest` (theo CI) **163 passed**; full `backend/tests` **402
  passed, 131 skipped, 90 errors** — baseline không có code mới cũng
  **399 passed, 131 skipped, 90 errors** (đúng +3 test mới), nên 90
  errors đều là lỗi môi trường có sẵn (67 `test_live.py` + 14
  `test_credentials.py` + 9 `test_training.py`, đều cần Postgres/Redis
  live; 0 error ở rotation/hedge/research). Ruff trên `backend` +
  `scripts`: sạch (`ruff check`; `ruff format` vốn đã không sạch từ trước
  trên cả code cũ — các dòng mới giữ đúng style của file, không phải
  chuẩn của repo).
- Không cần sửa test cũ nào cho vòng này; `backend/openapi.json` không
  đổi (không đổi schema).

## Chưa chạy / chưa thử — ghi rõ, không giấu

- Không có ứng viên nào "chưa chạy": cả 4 lượt J1–J4 đều chạy xong bằng
  pipeline thật. Không dùng dữ liệu SYNTH/giả ở bất kỳ hàng nào.
- Không code execution/bot/paper/futures adapter trong vòng này — chỉ
  backtest để đo, đúng phạm vi đã duyệt. Không giao dịch futures thật,
  không tạo bot, không đọc key futures.
- Đĩa Oregon cuối vòng **~5.4G free (86%)** — không cần dọn (đầu vòng
  4.8G; vòng này chỉ ghi 4 JSON nhỏ + log).
- Số kiểm chứng cơ chế ở plan (H1-shape: OOS 1.0427, 10/15, variance
  0.1045, fold 4 +2.29%) được J1 tái hiện **đúng từng con số** qua
  runner — kiểm chứng và run chính thức đồng nhất, không có lệch nào
  phải giải thích.

## Hướng tiếp theo (N tiếp tục từ 72 — không reset)

Đợt này đã mở khóa: lần đầu tiên sau 6 đợt có ứng viên đậu cả bốn tiêu
chí — và cả 4 đều đậu. Ba việc đặt ra cho Lam (không tự quyết):

1. **Chọn cấu hình để đi tiếp: J1 hay J3?** J1 tốt nhất toàn diện
   (OOS Sharpe cao nhất 1.0427, deflated cao nhất 71.37%, return OOS
   cao nhất 520.32%), J3/J4 có holdout dương (+2.20%) nhưng OOS Sharpe
   và deflated thấp hơn (0.9558 / 65.48%). J2 gần như trùng J1 — không
   cần chọn riêng. Đây là quyết định về khẩu vị rủi ro (hedge 25% vs
   50%), không phải về số liệu nữa.
2. **Số offline không tự động thành bot.** Muốn tạo bot (paper trước,
   rồi mới xét testnet) thì cấu hình đã chọn phải chạy lại qua Research
   Lab API live — đường đó dùng train_bars 400 (17 folds, khác protocol
   offline 300 bar / 15 folds) và verdict + deflated được tính lại ở đó.
   Không được lấy số offline này gắn thẳng vào `research_approval` để
   mở bot. Bot paper R2b vẫn chạy không đổi cho tới khi Lam quyết.
3. **Không nên vặn thêm grid period trong khung hiện tại.** Grid [20, 60]
   đã là grid của R2b; thêm giá trị period mới là trial mới và là dò
   tham số, không phải gỡ confound. Nếu Lam muốn đi tiếp về nghiên cứu,
   hướng còn lại là fold 10 (−37…−41% ở mọi ứng viên J — fold lỗ sâu
   nhất, period 20 thua ở đó) hoặc leg hedge vẫn lỗ ròng OOS — cả hai
   đều cần thiết kế + duyệt riêng, không làm lén trong một đợt.
