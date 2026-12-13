# Kết quả nghiên cứu đợt 2: deflated Sharpe (chạy thật, 2026-12-10)

Plan đăng ký trước: `docs/research-deflated-sharpe-plan-round2.md`
(commit plan trước khi chạy; sửa đổi duy nhất: nguồn funding đổi từ
`fapi.binance.com` sang public data archive — xem mục dữ liệu).
Runner: `scripts/research_deflated_sharpe.py` (chỉ sửa runner, không sửa
`backend/`). Kết quả từng run (JSON + manifest):
`research/deflated-sharpe-2026-12/R1.json`, `R2a.json`, `R2b.json`,
`R3.json`, `R4-2024.json`, `R4-2025.json`.
Nhánh: `feat/research-lab-manifest-deflated-sharpe`. Không merge main, không
deploy, không đổi gate, không đổi logic giao dịch/bot.

Đợt 1 (`docs/research-deflated-sharpe-results.md`): 11 ứng viên C0–C10,
N tích lũy 32, không ứng viên nào qua gate 0.6. Đợt 2 tiếp tục từ **N = 32**.

## Kết luận: 4/6 lượt đánh giá QUA gate 0.6 — lần đầu tiên có ứng viên qua

Gate: deflated-Sharpe probability ≥ **0.6**. Sau 44 trials tích lũy:

- **R2b rotation momentum + `absolute_filter` + `regime_sma=200`: 74.56% —
  QUA GATE**, tốt nhất đợt 2 trên giao thức chính (OOS Sharpe 1.0328,
  holdout −20.67%).
- **R2a rotation + `regime_sma=200`: 69.43% — QUA GATE** (OOS Sharpe 1.0085,
  holdout −27.63%).
- R4 (holdout nhiều cửa sổ, biến thể R2b): cửa sổ 2024 **77.06%**, cửa sổ
  2025 **63.38%** — cả hai đều qua 0.6 trên giao thức cửa sổ của chúng.
- R1 (chỉ `absolute_filter`): 27.94% — KHÔNG QUA. R3 (logistic + feature
  phi giá): 4.30% — KHÔNG QUA.

**Đọc kỹ kết luận này:** qua gate là qua bài kiểm tra thống kê đã đăng ký
trước (deflated Sharpe trên equity OOS của walk-forward) — nó gỡ được chặn
`research_deflated_sharpe_low` cho việc tạo bot testnet/live theo ADR. Nó
KHÔNG phải là "chiến lược đã chứng minh có lãi": năm holdout 2026 (bear,
BTC −48.9%) cả R2a và R2b vẫn lỗ (−27.63% / −20.67%), chỉ là lỗ ít hơn nhiều
so với C9 (−70.94%). Không có lệnh deploy hay merge nào trong đợt này; quyết
định tiếp theo là của Lam.

## Bảng kết quả (số chạy thật, không ước lượng)

Fee 0.001, slippage 5 bps, vốn 10.000 USDT, allocation 100%, objective
`sharpe`, walk-forward train 300 / test 100 bar. OOS Sharpe = Sharpe trên
các cửa sổ test của walk-forward. Holdout chính = 365 ngày cuối
(2025-12-09 → 2026-12-08), tham số đóng băng (mode các fold), chạy 1 lần
duy nhất. Deflated = `robustness.analyse()` trên equity curve OOS với
trials = N tích lũy và trial variance của chính run đó.

| ID | Ứng viên | OOS Sharpe | In-sample | Hiệu quả | Fold có lãi | Fills OOS | Trial var. | N tích lũy | Deflated | Holdout Sharpe | Holdout return | Fills holdout | Qua 0.6? |
|----|----------|-----------:|----------:|---------:|------------:|----------:|-----------:|-----------:|---------:|---------------:|---------------:|--------------:|:--------:|
| R1 | Rotation + absolute_filter | 0.6351 | 1.1930 | 0.5324 | 7/15 | 468 | 0.1882 | 34 | 27.94% | −0.7955 | −29.93% | 81 | KHÔNG |
| R2a | Rotation + regime_sma=200 | 1.0085 | 1.3958 | 0.7226 | 7/15 | 383 | 0.1262 | 36 | 69.43% | −0.9767 | −27.63% | 32 | **CÓ** |
| R2b | Rotation + absolute + regime | 1.0328 | 1.3606 | 0.7591 | 7/15 | 351 | 0.1081 | 38 | 74.56% | −0.7331 | −20.67% | 29 | **CÓ** |
| R3 | Logistic + taker-buy + funding | 0.4270 | 1.7069 | 0.2502 | 5/15 | 29 | 0.3354 | 40 | 4.30% | −0.0868 | −6.82% | 8 | KHÔNG |
| R4-2024 | R2b, holdout năm kết thúc 2024-12-08 | 1.2002 | 0.7362 | 1.6304 | 1/7 | 98 | 0.0968 | 42 | 77.06% | +1.6784 | +152.40% | 111 | **CÓ** † |
| R4-2025 | R2b, holdout năm kết thúc 2025-12-08 | 0.9899 | 1.3567 | 0.7297 | 4/11 | 225 | 0.1282 | 44 | 63.38% | +0.3276 | +0.37% | 97 | **CÓ** † |

† R4 là kiểm tra robustness trên 2 cửa sổ holdout thêm, không phải phép thử
gate độc lập (xem caveat ở mục R4). Verdict qua gate dựa trên giao thức
chính (R2a/R2b).

Khoảng tin cậy bootstrap 5–95% của Sharpe OOS (trong từng file JSON,
`robustness.sharpe_low/high`): R1 −0.23…1.46, R2a 0.17…1.92, R2b
0.13…1.95, R3 −0.48…1.34, R4-2024 −0.05…2.43, R4-2025 0.10…1.92. R2a/R2b
là hai ứng viên đầu tiên trong cả hai đợt có khoảng tin cậy không chứa 0
(trừ R4-2024, mẫu chỉ 25 round trip nên khoảng vẫn chạm 0).

## Dữ liệu thật dùng trong đợt này

- Binance Spot public klines (`data-api.binance.vision`, không key, không
  lệnh thật), chỉ nến đã đóng. Rotation 10 symbol 1d 2021-01-01 → 2026-12-08,
  `data_sha256 86b575eaa9e670f9…` — **giống hệt C9**, nên R1/R2a/R2b so sánh
  trực tiếp được với C9. BTCUSDT 1d (R3) `data_sha256 96cf519d2cb5…` —
  giống C8.
- R3 thêm 2 nguồn phi giá, đều public, không key:
  - `taker_buy_volume`: trường thứ 10 của chính kline spot; 0 bar thiếu trên
    2.168 bar, `taker_sha256 cfd91a0ca2ff…`.
  - `funding_rate`: **đổi nguồn so với plan ban đầu.** Endpoint
    `fapi.binance.com/fapi/v1/fundingRate` bị geo-block từ host Oregon
    (HTTP 451 "restricted location", kiểm chứng cả trên Oregon lẫn VM local;
    `fapi1/2/3` redirect về trang chủ). Thay bằng **Binance public data
    archive** `data.binance.vision/data/futures/um` (monthly zip, cùng các
    print funding gốc của Binance): 6.480 print, 2021-01-01 → 2026-11-30,
    `funding_sha256 91633865b6166e9…`. **Không có daily funding archive**
    (daily zip trả 404 cả với ngày đã qua), và monthly tháng 12/2026 chưa
    publish, nên funding **dừng ở 2026-11-30 16:00 UTC** — 8 bar cuối
    (01–08/12) không có print nào; feature `funding_rate` trả `None` ở
    các bar đó theo đúng code `backend/features.py` (mẫu bị loại, không
    forward-fill, không bịa). Sửa đổi nguồn này đã commit vào plan trước
    khi R3 chạy.
- R4: series cắt ngắn ở cutoff — 2024: 1.438 bar, `data_sha256
  0d749868876b6964…`; 2025: 1.803 bar, `data_sha256 a52eca3a2033a3d7…`.
  Dữ liệu thô cache ngoài git (`/tmp/quanttrade-deflated-sharpe/` trên
  Oregon); hash + symbol/interval/khoảng ngày trong manifest đủ để fetch
  lại và tái hiện.

## Đọc từng ứng viên (so với kỳ vọng đăng ký trước)

- **R1 absolute_filter riêng lẻ: THẤT BẠI theo cách đáng học.** Kỳ vọng là
  holdout đỡ âm và deflated cao hơn C9 (51.76%). Holdout đúng là đỡ âm hẳn
  (−29.93% so với −70.94%), nhưng OOS Sharpe lại tụt xuống 0.6351 (từ 0.88)
  và deflated chỉ còn 27.94%. Bộ lọc tuyệt đối cắt cả coin thắng lẫn coin
  thua; tham số đóng băng chuyển sang period 60 (C9 là 20). Kết luận: chỉ
  lọc tuyệt đối thì không đủ — nó cứu holdout nhưng làm mòn edge OOS.
- **R2a regime_sma=200: QUA GATE (69.43%).** Đây mới là thứ làm nên khác
  biệt. Trong năm holdout, BTC dưới SMA200 tới **280/365 ngày** nên chiến
  lược đứng ngoài tiền mặt phần lớn thời gian (chỉ 32 fills so với 156 của
  C9), holdout −27.63%. Nhưng quan trọng hơn: OOS Sharpe tăng lên 1.0085
  (từ 0.88 của C9) VÀ trial variance giảm xuống 0.1262 (từ 0.1694) — tránh
  bear regime không chỉ cứu holdout mà còn làm đường equity OOS ổn định
  hơn qua các fold. Tham số đóng băng period 60.
- **R2b cả hai phanh: TỐT NHẤT (74.56%).** OOS Sharpe cao nhất đợt 2
  (1.0328), trial variance thấp nhất nhóm rotation (0.1081), holdout tốt
  nhất (−20.67%, chỉ 29 fills). Đúng như kỳ vọng: hai bộ lọc bổ sung cho
  nhau thay vì triệt tiêu nhau. Đây là cấu hình được chọn mang sang R4 theo
  đúng quy tắc đăng ký trước (deflated cao nhất trong R1/R2a/R2b).
- **R3 logistic + taker-buy + funding: THẤT BẠI RÕ (4.30%).** Ngược kỳ
  vọng: OOS Sharpe chỉ 0.4270, chưa bằng một nửa C8 (0.9198) với cùng
  horizon/l2/entry/exit; hiệu quả 0.25 (in-sample 1.7069 → OOS 0.4270) cho
  thấy mô hình fit train rất tốt rồi rớt mạnh ngoài mẫu; trial variance
  cao nhất đợt 2 (0.3354); chỉ 14 round trip OOS. Thêm 2 feature không
  mang tín hiệu trực giao — ít nhất là ở dạng z-score + logistic tuyến
  tính này — mà chỉ thêm nhiễu và chiều để overfit. Holdout −6.82% (8
  fills) là "đỡ tệ" duy nhất, nhưng đó là vì mô hình gần như không giao
  dịch, không phải vì nó dự báo đúng.
- **R4 holdout nhiều cửa sổ (biến thể R2b): KHẲNG ĐỊNH THÊM, CÓ CAVEAT.**
  - Cửa sổ 2024 (holdout 2023-12-10 → 2024-12-08, năm bull lớn):
    holdout **+152.40%**, Sharpe 1.68; OOS 1.2002, deflated 77.06%.
    Nhưng chỉ 25 round trip OOS và 1/7 fold có lãi — con số OOS dựa trên
    ít mẫu, khoảng tin cậy vẫn chạm 0 (−0.05…2.43); hiệu quả 1.63 (OOS
    vượt in-sample) cũng là dấu hiệu phương sai cao, không phải độ chắc.
  - Cửa sổ 2025 (holdout 2024-12-09 → 2025-12-08): holdout +0.37%,
    Sharpe 0.33; OOS 0.9899, deflated 63.38% — qua gate nhưng sát ngưỡng.
  - Caveat đã ghi trước trong plan: hai cửa sổ này nằm trong giai đoạn WF
    của run chính, và việc chọn R2b đã gián tiếp "thấy" một phần dữ liệu
    2024/2025, nên R4 là kiểm tra robustness chứ không phải phép thử gate
    độc lập. Dù vậy, hướng nhất quán: R2b không âm sâu ở bất kỳ cửa sổ
    holdout nào trong 3 năm, trong khi C9 chết ở cả 3 khía cạnh (chỉ có 1
    holdout thì âm −70.94%).

## So sánh với đợt 1

| | Đợt 1 tốt nhất (C9) | Đợt 2 tốt nhất (R2b) |
|---|---|---|
| OOS Sharpe | 0.8805 | **1.0328** |
| Trial variance | 0.1694 | **0.1081** |
| Deflated (N) | 51.76% (N=31) | **74.56% (N=38)** |
| Holdout Sharpe / return | −2.3222 / −70.94% | −0.7331 / −20.67% |
| Fills holdout | 156 | 29 |

Cả ba chỉ số quyết định đều cải thiện cùng chiều — không phải do một con số
đơn lẻ. Ngược lại, hướng feature phi giá đi lùi so với đợt 1: C8 (chỉ giá)
29.64% → R3 (giá + taker + funding) 4.30%.

## Kiểm chứng lại từng con số

- **Tính toán độc lập R2a/R2b:** chạy lại WF + holdout + deflated bằng cách
  gọi trực tiếp `backend.rotation` / `backend.robustness` (không qua
  runner), so 7 trường mỗi ứng viên (OOS Sharpe, trial variance, frozen
  params, deflated, holdout Sharpe, holdout return, holdout fills) — tất cả
  khớp chính xác với JSON runner đã ghi. Kiểm tra thêm: filter regime đứng
  ngoài 280/365 ngày holdout, đúng cơ chế đã đăng ký.
- **Chạy lại R3 và R4-2025** bằng runner: mọi con số thực chất giống hệt
  lần đầu, chỉ khác `manifest.created_at` (timestamp lúc build manifest)
  và trường `seconds` — đúng như đợt 1 đã làm với C0/C8.
- Mỗi file `research/deflated-sharpe-2026-12/<ID>.json` chứa: config đầy
  đủ, `data_sha256` (+ `funding_sha256` / `taker_sha256` cho R3), manifest
  (`config_sha256`, `code_version`), frozen params, holdout, robustness
  (deflated, khoảng bootstrap, số round trip). Chạy lại:

```bash
cd ~/QuantTrading   # nhánh feat/research-lab-manifest-deflated-sharpe
.venv/bin/python scripts/research_deflated_sharpe.py \
  --out-dir research/deflated-sharpe-2026-12 --trials-start 32 \
  --candidates R1,R2a,R2b,R3
.venv/bin/python scripts/research_deflated_sharpe.py \
  --out-dir research/deflated-sharpe-2026-12 --trials-start 40 \
  --candidates R4-2024,R4-2025
```

## Chưa chạy / chưa thử — ghi rõ, không giấu

- Không có ứng viên nào "chưa chạy": cả 6 lượt R1–R4 đều chạy xong bằng
  pipeline thật. Không dùng dữ liệu SYNTH/giả ở bất kỳ hàng nào.
- Cost scan (lưới fee/slippage) không có cho ứng viên nào đợt 2: tất cả
  đều ghi `cost_scenarios: "not_run"` — các hàm walk-forward riêng
  (`walk_forward_rotation`, `walk_forward_logistic`) không có cost scan,
  giống C8/C9 đợt 1. Không bịa số scan.
- R3 có 8 bar cuối thiếu funding (xem mục dữ liệu) — đã ghi rõ, không lấp.

## Hướng tiếp theo (N tiếp tục từ 44 — không reset)

Đợt này đã đóng: không thử thêm gì ngoài plan. Nếu Lam muốn đi tiếp:

1. **Quyết định của Lam về R2b** (rotation momentum period 60, top_k 2,
   rebalance 7 ngày, absolute_filter + regime_sma 200): có cho tạo bot
   testnet với cấu hình này không. Đây là quyết định riêng, không tự động
   từ việc qua gate; chưa merge, chưa deploy gì trong đợt này.
2. **Không nên** dò thêm `regime_sma` (100/150/250...) hay `period` khác
   chỉ để tối ưu thêm — mỗi giá trị thử thêm là trial mới cộng vào N=44
   và kéo benchmark lên; nếu muốn thử thì phải đăng ký đợt mới.
3. **Shorting / hedge khi regime xấu** (thay vì đứng ngoài tiền mặt):
   ngoài phạm vi rotation long-only hiện tại, cần thiết kế + đăng ký mới.
4. **Feature phi giá:** R3 cho thấy thêm feature vào logistic tuyến tính
   không giúp; nếu quay lại hướng này thì cần giả thuyết khác (ví dụ
   funding chỉ dùng làm filter on/off, không phải feature hồi quy), đăng ký
   đợt mới, N từ 44.
5. **Holdout 2026 vẫn âm** (−20.67% cho R2b): trước khi nghĩ tới live,
   cần hiểu rõ 29 lệnh holdout đó thua ở đâu (đã có fills trong JSON để
   mổ xẻ) — nhưng đó là phân tích, không phải thêm trial.
