# Plan nghiên cứu đợt 2: tăng tỉ lệ deflated Sharpe (pre-register)

Ngày đăng ký: 2026-12-10. Nhánh: `feat/research-lab-manifest-deflated-sharpe`.
Gate: deflated-Sharpe probability ≥ **0.6** (`RESEARCH_APPROVAL_MIN_DEFLATED_SHARPE`
trong `backend/walk_forward.py`). Không đổi ngưỡng gate, không merge main, không
deploy, không đổi logic giao dịch/bot, không đổi code `backend/`.

Đợt 1 (`docs/research-deflated-sharpe-plan.md`,
`docs/research-deflated-sharpe-results.md`): 11 ứng viên C0–C10, N tích lũy
**32**, không ứng viên nào qua gate 0.6. Tốt nhất C9 rotation momentum 51.76%
(OOS Sharpe 0.88) nhưng holdout −70.9% vì rotation không có bộ lọc tuyệt đối.
Đợt 2 tiếp tục từ **N = 32, KHÔNG reset**.

## Kỷ luật (kế thừa đợt 1)

- Chỉ thử đúng các ứng viên đăng ký trước dưới đây (tối đa 12 trials mới).
  Không thêm ứng viên giữa chừng vì "thấy hay"; muốn thêm thì ghi thêm hàng,
  cộng trial, nêu lý do — không giấu.
- Mọi ứng viên đều tính vào N, kể cả ứng viên thất bại, kể cả ứng viên chỉ
  chạy một phần. Không reset N về 1 cho từng ứng viên.
- Không cherry-pick: báo cáo đủ cả ứng viên qua và không qua gate. Số nào chưa
  chạy được thì ghi "chưa chạy + lý do", không điền số ước lượng, không dùng
  dữ liệu SYNTH/giả để thay cho dữ liệu thị trường thật.
- Không brute-force grid thêm, không thử khung 1m/15m (đợt 1 đã chứng minh
  trial variance nuốt hết lợi ích — C6 4h deflated 0.00% vì trial variance
  1.9310).

## Giao thức chung (giống đợt 1, trừ chỗ ghi riêng)

- Nguồn: Binance Spot public klines `https://data-api.binance.vision/api/v3/klines`
  (không cần key, không lệnh thật), chỉ nến đã đóng. BTCUSDT 1d 2021-01-01 →
  2026-12-09; rotation 10 symbol như C9 (BTC/ETH/BNB/SOL/XRP/DOGE/ADA/TRX/
  LINK/AVAX, 1d, cùng giai đoạn).
- Chi phí: fee 0.001, slippage 5 bps, vốn 10.000 USDT, allocation 100%,
  objective `sharpe`. Walk-forward: train 300 bar, test 100 bar.
- Holdout chính: 365 ngày cuối (2025-12-09 → 2026-12-08), tham số đóng băng =
  mode của các fold (hòa thì lấy fold muộn nhất), chạy 1 lần duy nhất.
- Deflated Sharpe: `robustness.analyse()` trên equity curve OOS của
  walk-forward, với `trials = N tích lũy` và `trial_variance = sharpe_variance`
  của chính run đó (công thức Bailey–Lopez de Prado 2014,
  `backend/robustness.py::deflated_sharpe`).
- Mỗi run lưu manifest: `config_sha256`, `data_sha256`, `code_version`
  (xem `backend/manifest.py`); dữ liệu thô cache ngoài git.

## Các ứng viên đã đăng ký

| ID | Ứng viên | Lý do thử + kỳ vọng trước khi chạy | Grid / tham số | Trials mới | N tích lũy |
|----|----------|--------------------------------------|----------------|-----------|------------|
| R1 | Rotation momentum + `absolute_filter` | Đúng điểm C9 chết: không có bộ lọc tuyệt đối nên cứ xoay vào coin đang rơi trong năm bear (holdout −70.9%). `absolute_filter=True` chỉ giữ coin có momentum > 0, còn lại đứng ngoài tiền mặt. Kỳ vọng: holdout đỡ âm hẳn so với C9; OOS Sharpe có thể thấp hơn C9 (0.88) một chút vì bộ lọc cũng cắt một số coin thắng; deflated kỳ vọng cao hơn 51.76% nhưng qua 0.6 vẫn khó. | period [20,60], top_k 2, rebalance 7, absolute_filter True | 2 | 34 |
| R2a | Rotation + `regime_sma=200` | Hướng 2 (regime filter). Repo KHÔNG có regime filter cho chiến lược single-asset (`sma_cross`); cơ chế regime có sẵn duy nhất là `RotationRequest.regime_sma`: BTC đóng cửa dưới SMA 200 → toàn bộ về tiền mặt. Vì vậy hướng này được thử trên base rotation (ứng viên tốt nhất đợt 1), cũng là nơi năm bear gây thiệt hại nặng nhất. Kỳ vọng: holdout cải thiện rõ so với C9; OOS Sharpe thấp hơn C9 vì ít ngày đầu tư hơn. | period [20,60], top_k 2, rebalance 7, regime_sma 200 | 2 | 36 |
| R2b | Rotation + `absolute_filter` + `regime_sma=200` | Cả hai phanh cùng lúc — tổ hợp tự nhiên nếu mỗi cái riêng lẻ đều giúp. Kỳ vọng: holdout tốt nhất trong 3 biến thể rotation; OOS Sharpe thấp nhất trong 3 biến thể vì đứng ngoài nhiều nhất; deflated là ẩn số (Sharpe thấp hơn nhưng trial variance có thể thấp hơn). | period [20,60], top_k 2, rebalance 7, absolute_filter True, regime_sma 200 | 2 | 38 |
| R3 | Logistic A4 + feature phi giá (funding, taker-buy) | Hướng 3. C8 chỉ dùng momentum + RSI — cùng thông tin với các luật tay đã thất bại ở đợt 1. Thêm `taker_buy_ratio(20)` (dòng tiền mua chủ động, lấy từ trường taker-buy volume của chính kline spot) và `funding_rate(7)` (định vị funding, lấy từ Binance Futures public `fapi/v1/fundingRate`, không key). Cùng horizon/l2/entry/exit với C8, grid `zscore_bars` [50,100]. Kỳ vọng: OOS Sharpe cao hơn C8 (0.92) nếu flow/positioning mang tín hiệu trực giao với giá; rủi ro: funding thêm nhiễu, mẫu định nghĩa ít hơn ở đầu series. | features momentum(20) + rsi(14) + taker_buy_ratio(20) + funding_rate(7); horizon 5, l2 0.1, entry 0.55, exit 0.50 | 2 | 40 |
| R4 | Holdout nhiều cửa sổ cho biến thể rotation tốt nhất đợt 2 | Hướng 4. Holdout đợt 1 chỉ là 1 năm bear duy nhất; một ứng viên có thể qua WF nhưng chết vì đúng 1 năm đó. Chạy lại biến thể rotation tốt nhất (quy tắc chọn ở dưới) với 2 cutoff holdout thêm: năm kết thúc **2024-12-08** và **2025-12-08**. Mỗi cửa sổ: dữ liệu cắt ở cutoff, WF trên phần trước holdout, đóng băng tham số, holdout = 365 bar cuối trước cutoff. Kỳ vọng: holdout Sharpe dao động theo năm; biến thể thật sự robust thì không âm sâu ở 2024/2025 (hai năm bull). | biến thể tốt nhất trong R1/R2a/R2b, grid period [20,60] mỗi cửa sổ | 2 + 2 = 4 | 44 |

Tổng trials mới tối đa: 12. N tích lũy cuối: **44**.

## Quy tắc chọn biến thể cho R4 (đăng ký trước, không chọn sau khi thấy holdout mới)

Biến thể rotation tốt nhất = deflated prob cao nhất trong R1/R2a/R2b trên
giao thức chính (holdout 2026); hòa thì OOS Sharpe cao hơn; vẫn hòa thì
holdout Sharpe cao hơn. Chỉ cấu hình bộ lọc (absolute/regime) là cố định theo
lựa chọn này; `period` được tìm lại bằng WF riêng cho từng cửa sổ cutoff.

Caveat ghi trước: hai cửa sổ R4 nằm trong giai đoạn WF của run chính, nên
việc chọn biến thể đã gián tiếp "thấy" một phần dữ liệu 2024/2025. R4 vì vậy
là **kiểm tra robustness, không phải phép thử gate mới độc lập**; verdict qua
gate vẫn dựa trên deflated prob của giao thức chính.

## Ghi chú kỹ thuật theo từng ứng viên

- R1/R2a/R2b/R4: dùng `walk_forward_rotation()` + `simulate_rotation()` có
  sẵn, đúng như C9; chỉ khác các trường cố định `absolute_filter` /
  `regime_sma` trong `RotationRequest`. Không sửa code `backend/`.
- R3: dùng `walk_forward_logistic()` như C8 (kể cả mẹo holdout single-value
  WF train 900 / test 365). Phần plumbing phi giá nằm **chỉ trong runner**
  `scripts/research_deflated_sharpe.py`, không sửa `backend/`:
  - `taker_buy_volume`: giữ lại trường kline thứ 10 (hiện runner bỏ đi khi
    cache); cache riêng có hậu tố `-taker` để không lẫn cache đợt 1.
  - `funding_rate`: fetch public từ **Binance public data archive**
    `https://data.binance.vision/data/futures/um` (monthly zip, fallback daily
    zip cho tháng hiện tại chưa publish), **không phải** `fapi.binance.com`
    như đăng ký ban đầu — endpoint fapi bị geo-block từ host Oregon (HTTP
    451 "restricted location", kiểm chứng 2026-12-10 cả trên Oregon lẫn VM
    local; `fapi1/2/3` redirect về trang chủ). Archive chứa cùng các print
    funding gốc của Binance, không key. Sửa đổi này được ghi vào plan và
    commit TRƯỚC khi R3 chạy; dữ liệu và hash (`funding_sha256`) vẫn ghi
    đầy đủ trong `R3.json` như đăng ký.
  - `canonical_csv_bytes` chỉ hash OHLCV, nên R3 ghi thêm `funding_sha256`
    (hash các print funding) và `taker_sha256` (hash chuỗi taker-buy volume)
    vào JSON để tái hiện được.
- R4: runner thêm tham số cutoff (`end`) cho `fetch_bars` (cache theo ngày
  kết thúc); mỗi cửa sổ là một WF đầy đủ trên series cắt ngắn, holdout chạy
  bằng `simulate_rotation(..., start=len-365, anchor=len-365,
  params_at=frozen)`. `data_sha256` trong JSON là hash của đúng series cắt
  ngắn đó.
- Nếu một ứng viên lỗi kỹ thuật thì ghi "chưa chạy + lý do", trials vẫn tính
  (đã thử), không thay bằng ứng viên khác ngoài bảng.

## Báo cáo

`docs/research-deflated-sharpe-results-round2.md`: một bảng duy nhất gồm mọi
ứng viên R1–R4 với OOS Sharpe, holdout Sharpe, fills, N tích lũy, trial
variance, deflated prob, qua gate 0.6 hay không; kèm so sánh với đợt 1 (đặc
biệt C9 vs R1/R2a/R2b và C8 vs R3), ứng viên tốt nhất và vì sao, hướng tiếp
theo nếu vẫn chưa qua. Kết quả từng run (JSON + manifest):
`research/deflated-sharpe-2026-12/R1.json`, `R2a.json`, `R2b.json`, `R3.json`,
`R4-2024.json`, `R4-2025.json`. Nếu không ứng viên nào qua 0.6 thì kết luận
đúng như vậy.

## Kiểm chứng

Chạy lại (nhánh `feat/research-lab-manifest-deflated-sharpe`):

```bash
cd ~/QuantTrading
.venv/bin/python scripts/research_deflated_sharpe.py --out-dir research/deflated-sharpe-2026-12 --trials-start 32 --candidates R1,R2a,R2b,R3
.venv/bin/python scripts/research_deflated_sharpe.py --out-dir research/deflated-sharpe-2026-12 --trials-start 40 --candidates R4-2024,R4-2025
```

Test trước khi push: offline core pytest + các test
walk_forward/robustness/research_lab phải xanh.
