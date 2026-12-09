# Kết quả nghiên cứu: deflated Sharpe (chạy thật, 2026-12-10)

Plan đăng ký trước: `docs/research-deflated-sharpe-plan.md`.
Runner: `scripts/research_deflated_sharpe.py`.
Kết quả từng run (JSON + manifest): `research/deflated-sharpe-2026-12/C0.json` … `C10.json`.
Nhánh: `feat/research-lab-manifest-deflated-sharpe`. Không merge main, không
deploy, không đổi gate, không đổi logic giao dịch/bot.

## Kết luận: KHÔNG ứng viên nào qua gate 0.6

Gate: deflated-Sharpe probability ≥ **0.6**. Sau 32 trials tích lũy, ứng viên
cao nhất là **C9 rotation momentum: 51.76%** — vẫn dưới gate. Toàn bộ 10 ứng
viên mới + bản tái hiện baseline đều KHÔNG QUA. Không có chiến lược nào trong
đợt này đủ bằng chứng để đưa vào bot testnet/live; mọi thứ giữ nguyên
paper-only.

## Bảng kết quả (số chạy thật, không ước lượng)

Fee 0.001, slippage 5 bps, vốn 10.000 USDT, allocation 100%, objective
`sharpe`, walk-forward train 300 / test 100 bar (mặc định `WalkForwardRequest`).
OOS Sharpe = Sharpe trên các cửa sổ test của walk-forward (tham số mỗi fold
được chọn trên train của fold đó). Holdout = 365 ngày cuối, tham số đóng băng
(mode các fold), chạy 1 lần duy nhất. Deflated = `robustness.analyse()` trên
equity curve OOS với trials = N tích lũy và trial variance của chính run đó
(đúng công thức Bailey–Lopez de Prado 2014 trong `backend/robustness.py`,
đúng cách `backend/worker.py` tính, chỉ khác trials là tích lũy).

| ID | Ứng viên | OOS Sharpe | In-sample | Hiệu quả | Fold có lãi | Fills OOS | Trial var. | N tích lũy | Deflated | Holdout Sharpe | Holdout return | Fills holdout | Qua 0.6? |
|----|----------|-----------:|----------:|---------:|------------:|----------:|-----------:|-----------:|---------:|---------------:|---------------:|--------------:|:--------:|
| C0 | SMA-cross 1d (tái hiện baseline) | 0.6492 | 1.0559 | 0.6149 | 6/15 | 32 | 0.2834 | 6 | 46.50% | −0.7629 | −16.23% | 4 | KHÔNG |
| C1 | RSI-reversion 1d | −0.2300 | 0.7498 | −0.3067 | 5/15 | 21 | 0.2821 | 8 | 2.07% | −1.9387 | −56.30% | 5 | KHÔNG |
| C2 | SMA-cross 1d + risk_pct=1 | 0.7405 | 1.0321 | 0.7175 | 7/15 | 32 | 0.1905 | 14 | 48.51% | −0.6901 | −5.25% | 4 | KHÔNG |
| C3 | Momentum 1d | −0.0059 | 0.7041 | −0.0084 | 8/15 | 102 | 0.1617 | 16 | 6.96% | −0.3279 | −8.25% | 22 | KHÔNG |
| C4 | Breakout 1d | 0.5275 | 1.0037 | 0.5256 | 6/15 | 58 | 0.2207 | 18 | 24.20% | −0.7442 | −13.45% | 14 | KHÔNG |
| C5 | MA-deviation 1d (tham số cố định) | −0.0447 | −0.0096 | — | 6/15 | 98 | 0.0000 | 19 | 46.39% † | −1.7161 | −34.21% | 16 | KHÔNG |
| C6 | SMA-cross 4h | 0.5597 | 1.6092 | 0.3478 | 43/105 | 301 | 1.9310 | 25 | 0.00% | 0.1715 | +1.19% | 36 | KHÔNG |
| C7 | Composite 1d (momentum + rsi) | −0.5607 | 0.1926 | −2.9107 | 4/15 | 60 | 0.2436 | 27 | 0.06% | −0.5203 | −8.71% | 8 | KHÔNG |
| C8 | Logistic A4 1d | 0.9198 | 1.4717 | 0.6250 | 8/15 | 17 | 0.3276 | 29 | 29.64% | −1.1239 | −47.78% | 0 | KHÔNG |
| C9 | Rotation momentum 1d, 10 symbol | 0.8805 | 1.2344 | 0.7133 | 9/15 | 627 | 0.1694 | 31 | 51.76% | −2.3222 | −70.94% | 156 | KHÔNG |
| C10 | Consensus 1h, tham số mặc định | −0.4455 ‡ | — | — | — | 772 ‡ | 0 | 32 | 22.25% ‡ | −0.5652 | −1.03% | 247 | KHÔNG |

† C5: trial variance = 0 (chỉ 1 combo) nên benchmark skill-less = 0 theo đúng
công thức repo; Sharpe OOS ≈ 0 cho ra ~50% theo cấu tạo (xác suất Sharpe
dương khi Sharpe gần 0). Con số 46.39% này KHÔNG phải bằng chứng có edge —
OOS Sharpe của nó là âm (−0.0447) và holdout −1.72. Đừng đọc nó ngang hàng
với các ứng viên walk-forward khác.

‡ C10: consensus không có walk-forward trong repo nên không có OOS Sharpe
theo nghĩa walk-forward; −0.4455 là Sharpe toàn giai đoạn 2024–2026 với tham
số cố định (không fit gì nên toàn giai đoạn đều là out-of-sample), 772 fills
toàn giai đoạn. Deflated 22.25% cũng là **cận trên**: trial variance = 0 nên
benchmark = 0 và N tích lũy không có tác dụng ở đây (ghi rõ trong
`C10.json: robustness_caveat`).

Khoảng tin cậy bootstrap 5–95% của Sharpe OOS (trong từng file JSON,
`robustness.sharpe_low/high`): C0 −0.19…1.50, C2 −0.11…1.48, C8 0.05…1.79,
C9 0.00…1.77 — ngay cả ứng viên tốt nhất cũng có khoảng chứa 0, khớp với
deflated dưới 0.6.

## Dữ liệu thật dùng trong đợt này

Binance Spot public klines (`data-api.binance.vision`, không key, không lệnh
thật), chỉ nến đã đóng:

- BTCUSDT 1d: 2.168 bar, 2021-01-01 → 2026-12-08 (bar 2026-12-09 chưa đóng
  lúc fetch), `data_sha256 96cf519d2cb5…`.
- BTCUSDT 4h (C6): 2021-01-01 → 2026-12-08, `data_sha256 b1551fc9873f…`.
- BTCUSDT 1h (C10): 25.768 bar, 2024-01-01 → 2026-12-09 15:00 UTC,
  `data_sha256 84b808025c19…`.
- Rotation (C9): 10 symbol 1d, cùng giai đoạn, hash nối
  `data_sha256 86b575eaa9e6…`.
- Dữ liệu thô cache ngoài git (`/tmp/quanttrade-deflated-sharpe/` trên Oregon);
  hash + symbol/interval/khoảng ngày trong manifest đủ để fetch lại và tái hiện.

## Vì sao C0 không ra đúng 0.33 / 39.8% đã công bố

Baseline công bố (docs/roadmap-alpha.md, Q3 check): SMA-cross BTCUSDT 1d
2021–2026, OOS Sharpe 0.33, khoảng 5–95% −0.37…1.10, deflated 39.8% sau 6
trials. C0 tái hiện đúng **chiến lược + grid 6 combo** nhưng theo **giao thức
Research Lab hiện tại**: dữ liệu kéo tới 2026-12-08, walk-forward train 300 /
test 100 trên phần trước holdout (15 fold), holdout 365 ngày tách riêng, fee
0.001 / slippage 5 bps — và ra OOS 0.6492, deflated 46.50%. Cấu hình chính xác
của phép đo Q3 (kích thước fold, ngày kết thúc, phí) không được ghi lại trong
repo nên không thể chạy lại từng byte; chênh lệch nhiều khả năng do giao thức
khác nhau (đặc biệt là holdout tách riêng làm WF không còn chứa năm cuối).
Kết luận không đổi theo cả hai phép đo: **dưới gate, không có edge được chứng
minh** — chỉ khác con số, không khác verdict. C0 chạy lại 2 lần cho ra số
giống hệt nhau (xác nhận tính lặp lại); C8 chạy lại cũng giống hệt.

## Bối cảnh thị trường: holdout là một năm bear khắc nghiệt

Giai đoạn walk-forward (2021 → 2025-12-08) BTC tăng +216% (29.332 →
92.679 USDT). Năm holdout (2025-12-09 → 2026-12-08) BTC giảm **−48.9%**
(92.679 → 47.328 USDT). Mọi chiến lược long-only theo trend đều thua trong
năm holdout; chỉ C6 (SMA 4h) dương nhẹ (+1.19%, Sharpe 0.17). Đây là bối cảnh,
không phải bào chữa: một edge thật phải sống được qua năm đó, và không ứng
viên nào làm được — kể cả C9, ứng viên có OOS tốt thứ hai (0.88, 9/15 fold có
lãi, hiệu quả 0.71) nhưng holdout −70.94% vì rotation không có bộ lọc tuyệt
đối nên cứ xoay vào các coin đang rơi.

## Đọc từng ứng viên

- **C2 SMA + risk_pct=1** là ứng viên "trung thực" tốt nhất sau C9: OOS 0.74,
  hiệu quả 0.72, deflated 48.51% — vẫn dưới gate, holdout −0.69. Sizing theo
  biến động giúp một chút so với C0 (46.50%) nhưng không đủ.
- **C9 rotation** cao nhất (51.76%) nhờ OOS 0.88 + trial variance vừa phải
  (0.1694) + 177 round trip. Nhưng holdout
  −2.32 là tệ nhất bảng: momentum cross-section không có phanh khi toàn thị
  trường rơi.
- **C8 logistic** có OOS Sharpe cao nhất (0.9198) nhưng deflated chỉ 29.64%
  vì trial variance cao nhất nhóm 1d (0.3276) và chỉ 8 round trip (mẫu nhỏ).
  Holdout 0 lệnh mới: mô hình đóng băng không phát tín hiệu nào trong cả năm,
  khoản lỗ −47.78% là vị thế long mở từ trước holdout và giữ xuyên qua đợt
  giảm của BTC — đúng theo cách đoạn holdout được tính (equity slice liên tục),
  không phải lỗi tính toán.
- **C6 4h** là nghịch lý của công thức: OOS 0.56 + holdout dương duy nhất,
  nhưng deflated 0.00% vì trial variance 1.9310 — gấp ~7 lần nhóm 1d. Trên
  khung 4h, Sharpe in-sample của 6 combo dao động rất mạnh giữa các fold
  (105 fold, cửa sổ train 300 bar = 50 ngày), nên benchmark skill-less vọt
  lên cao và nuốt hết Sharpe. Giả thuyết "khung nhỏ hơn → nhiều quan sát →
  tỉ lệ cao hơn" đã bị bác bỏ bởi chính số liệu: nhiều quan sát không giúp khi
  phương sai trial phình to theo.
- **C1 RSI, C3 momentum, C7 composite**: OOS âm hoặc ≈ 0, deflated 0.06–
  7%. Không có gì để bàn thêm — các họ chiến lược này không có edge trên dữ
  liệu này.
- **C4 breakout**: OOS 0.53 nhưng deflated 24.20%, holdout −0.74. Không qua.
- **C10 consensus**: Sharpe toàn giai đoạn âm (−0.45), holdout −0.57. BTC
  guard + stop + tier sizing không cứu được một chiến lược long-only trong
  năm bear; guard chỉ cắt một nửa vị thế khi BTC rơi 2.5%/giờ, không đảo
  chiều hay đứng ngoài.

## Chưa chạy / chưa thử — ghi rõ, không giấu

- Không có ứng viên nào "chưa chạy": cả 11 hàng C0–C10 đều chạy xong bằng
  pipeline thật. Không dùng dữ liệu SYNTH/giả ở bất kỳ hàng nào.
- Cost scan (lưới fee/slippage) chỉ có cho C0–C6 (Research Lab nguyên bản);
  C7–C10 ghi `cost_scenarios: "not_run"` vì các hàm walk-forward riêng của
  chúng không có cost scan — không bịa số scan cho chúng. Break-even của C0:
  fee 0.002 / slippage 10 bps (trên dữ liệu đóng băng, không phải OOS).
- 2 lỗi runner gặp giữa chừng đều đã sửa và ghi lại, không ảnh hưởng số liệu:
  (1) `simulate_rotation` không nhận `source_label`; (2) `params_at` của
  holdout rotation phải mang đủ tham số (thiếu `rebalance_bars` gây KeyError).
  C9/C10 chạy lại sau khi sửa, với `--trials-start` giữ đúng N tích lũy.
  C0 và C8 chạy lại cho số giống hệt lần đầu.

## Hướng tiếp theo (cần đăng ký mới, N tiếp tục từ 32 — không reset)

Đợt này đã đóng: không thử thêm gì ngoài plan. Nếu Lam muốn đi tiếp, mỗi
hướng dưới đây là một đợt đăng ký mới, trial cộng tiếp vào N = 32:

1. **Rotation có bộ lọc tuyệt đối** (`absolute_filter`, đã có sẵn trong
   `RotationRequest`): chỉ giữ coin khi chính nó trên trend, đứng ngoài tiền
   mặt khi toàn thị trường rơi — đúng điểm C9 chết trong holdout. 1–2 ứng viên.
2. **Regime filter / đứng ngoài khi BTC dưới SMA dài hạn** cho SMA-cross:
   kiểm tra xem edge (nếu có) có nằm ở việc tránh bear year không.
3. **Logistic/composite với feature phi giá** (funding rate, taker-buy ratio
   — A5 đã có sẵn): mô hình hiện tại chỉ dùng momentum + RSI, tức cùng thông
   tin với các luật tay đã thất bại.
4. **Holdout dài hơn / nhiều cửa sổ holdout**: holdout hiện tại chỉ là 1 năm
   bear duy nhất; một ứng viên có thể qua WF nhưng chết vì 1 năm đó. Cần cẩn
   thận: đổi holdout sau khi thấy kết quả cũng là một dạng trial, phải đếm.
5. **Không nên**: brute-force thêm grid, thêm khung nến 1m/15m chỉ để lấy
   thêm quan sát (C6 đã cho thấy trial variance phình to sẽ nuốt hết lợi ích),
   hay tối ưu tham số trên train rồi chọn cái đẹp nhất.

## Kiểm chứng lại từng con số

Mỗi file `research/deflated-sharpe-2026-12/<ID>.json` chứa: config đầy đủ,
`data_sha256`, `manifest.config_sha256`, `manifest.code_version` (commit của
runner lúc chạy — code `backend/` không đổi giữa các lần chạy, chỉ runner
được sửa 3 lần), frozen params, holdout, cost scan (nếu có), robustness
(deflated, khoảng bootstrap, số round trip). Chạy lại:

```bash
cd ~/QuantTrading   # nhánh feat/research-lab-manifest-deflated-sharpe
.venv/bin/python scripts/research_deflated_sharpe.py \
  --out-dir research/deflated-sharpe-2026-12
```

(C0/C8 đã chạy lại và cho số giống hệt.) Dữ liệu fetch lại từ Binance public
klines theo symbol/interval/khoảng ngày trong từng JSON.
