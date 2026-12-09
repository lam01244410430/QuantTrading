# Plan nghiên cứu: tăng tỉ lệ deflated Sharpe (pre-register)

Ngày đăng ký: 2026-12-10. Nhánh: `feat/research-lab-manifest-deflated-sharpe`.
Gate: deflated-Sharpe probability ≥ **0.6** (`RESEARCH_APPROVAL_MIN_DEFLATED_SHARPE`
trong `backend/walk_forward.py`, Lam nâng từ 0.5 lên 0.6 ngày 2026-12-10).
Không đổi ngưỡng gate, không merge main, không deploy, không đổi logic giao dịch/bot.

## Cảnh báo kỷ luật (đọc trước khi thêm ứng viên)

Thử bừa mọi cách sẽ PHẢN TÁC DỤNG: mỗi bộ tham số/chiến lược thử thêm đều tăng
số trial N, làm benchmark skill-less cao lên và KÉO TỈ LỆ XUỐNG. Vì vậy:

- Chỉ thử đúng các ứng viên đăng ký trước dưới đây (tối đa 10 ứng viên mới + 1 lần
  tái hiện baseline). Không thêm ứng viên giữa chừng vì "thấy hay"; muốn thêm thì
  ghi thêm hàng vào bảng, cộng trial, và nêu lý do — không giấu.
- Mọi ứng viên đều tính vào N, kể cả ứng viên thất bại, kể cả ứng viên chỉ chạy
  một phần. Không reset N về 1 cho từng ứng viên.
- Không cherry-pick: báo cáo đủ cả ứng viên qua và không qua gate. Số nào chưa
  chạy được thì ghi "chưa chạy", không điền số ước lượng, không dùng dữ liệu
  SYNTH/giả để thay cho dữ liệu thị trường thật.

## Baseline đã biết (không phải ứng viên mới)

SMA-cross, BTCUSDT 1d, 2021–2026: OOS Sharpe **0.33**, khoảng 5–95%
−0.37…1.10, deflated-Sharpe **39.8% sau 6 trials** (docs/roadmap-alpha.md).
6 trials này là điểm xuất phát của N tích lũy. C0 dưới đây tái hiện lại đúng
phép đo đó bằng pipeline Research Lab hiện tại; tái hiện cùng một grid thì
không cộng thêm trial mới (đã đếm trong 6).

## Dữ liệu (thật, public, không cần key)

- Nguồn: Binance Spot public klines `https://data-api.binance.vision/api/v3/klines`
  (không cần API key, không lệnh thật). Chỉ lấy nến đã đóng (closed).
- BTCUSDT 1d: 2021-01-01 → 2026-12-09. BTCUSDT 4h: cùng giai đoạn (C6).
  BTCUSDT 1h: 2024-01-01 → 2026-12-09 (C10). 10 symbol cho rotation (C9):
  BTC/ETH/BNB/SOL/XRP/DOGE/ADA/TRX/LINK/AVAX, 1d, cùng giai đoạn.
- Mỗi run lưu manifest: `config_sha256`, `data_sha256` (sha256 của CSV chuẩn
  `canonical_csv_bytes`), `code_version` (git HEAD) — xem `backend/manifest.py`.
  Dữ liệu thô cache ngoài git; hash trong manifest đủ để tái hiện bằng cách
  fetch lại cùng symbol/interval/khoảng ngày.

## Giao thức chung (áp cho mọi ứng viên, trừ C10 ghi riêng)

- Chi phí: fee 0.001, slippage 5 bps, vốn 10.000 USDT, allocation 100%,
  objective `sharpe`.
- Walk-forward: train 300 bar, test 100 bar (mặc định `WalkForwardRequest`).
- Holdout: 365 ngày cuối, tách riêng; tham số đóng băng = mode của các fold
  (hòa thì lấy fold muộn nhất) — đúng `research_lab()` trong
  `backend/research_lab.py`. Holdout chạy 1 lần duy nhất với tham số đóng băng.
- Scan phí/slippage: lưới mặc định của Research Lab
  (fee 0.0005/0.001/0.002 × slippage 0/5/10).
- Deflated Sharpe: `robustness.analyse()` trên equity curve OOS của
  walk-forward (không phải holdout), với `trials = N tích lũy` và
  `trial_variance = sharpe_variance` của chính run đó (đúng cách worker tính
  trong `backend/worker.py`, chỉ khác ở chỗ trials là tích lũy thay vì chỉ
  `combinations` của riêng run đó). Công thức: Bailey–Lopez de Prado (2014),
  `backend/robustness.py::deflated_sharpe`.
- N tích lũy = 6 (baseline) + tổng số combinations của mọi ứng viên đã chạy
  trước đó trong nghiên cứu này (kể cả ứng viên thất bại), tính theo thứ tự
  đăng ký C1 → C10. C0 tái hiện không cộng thêm.

## Các ứng viên đã đăng ký

| ID | Ứng viên | Lý do thử | Grid / tham số | Trials mới | N tích lũy |
|----|----------|-----------|----------------|-----------|------------|
| C0 | SMA-cross 1d (tái hiện baseline) | Kiểm chứng pipeline tái hiện đúng số 0.33 / 39.8% trước khi tin các số mới | fast [7,14] × slow [25,50,100] = 6 | 0 | 6 |
| C1 | RSI-reversion 1d | Chiến lược sẵn có trong `strategies.py`, chưa từng chạy qua Research Lab; mean-reversion khác họ với trend SMA | period [7,14], oversold 30, overbought 70 = 2 | 2 | 8 |
| C2 | SMA-cross 1d + `risk_pct=1` | Sizing theo biến động (ATR): 1% risk — quy tắc lý thuyết cố định, không tối ưu; kiểm tra sizing có giảm drawdown / tăng Sharpe không | cùng grid C0 = 6 | 6 | 14 |
| C3 | Momentum 1d | Chiến lược sẵn có, trend-following khác SMA (độ dốc giá thay vì giao cắt MA) | period [10,20], entry 5, exit 0 = 2 | 2 | 16 |
| C4 | Breakout 1d | Chiến lược sẵn có, trend-following theo đỉnh/kháng cự | period [20,40], exit_period 10 = 2 | 2 | 18 |
| C5 | MA-deviation 1d | Chiến lược sẵn có, mean-reversion quanh MA với stop; tham số mặc định cố định (lý thuyết), chỉ 1 combo | period 25, entry 5, exit 0, stop 10 = 1 | 1 | 19 |
| C6 | SMA-cross 4h 2021–2026 | Nhiều quan sát hơn 1d (~4× số bar) → cùng Sharpe thì deflated prob cao hơn nhờ √n; kiểm tra giả thuyết "khung nhỏ hơn giúp tỉ lệ" | cùng grid C0 = 6; holdout 2190 bar (= 365 ngày) | 6 | 25 |
| C7 | Composite 1d (equal-weight) | A6a sẵn có: kết hợp trend + mean-reversion thay vì một tín hiệu đơn | momentum(20, high) + rsi(14, low); entry 0.5, exit 0; grid zscore_bars [50,100] = 2 | 2 | 27 |
| C8 | Logistic A4 1d | A4 sẵn có: mô hình học từ features thay vì luật tay | features momentum(20) + rsi(14), horizon 5, l2 0.1, entry 0.55, exit 0.50; grid zscore_bars [50,100] = 2 | 2 | 29 |
| C9 | Rotation momentum 1d, 10 symbol | Đa dạng hóa cross-section: chọn 2 coin mạnh nhất trong 10, rebalance 7 ngày | period [20,60], top_k 2, rebalance 7, equal = 2 | 2 | 31 |
| C10 | Consensus 1h 2024–2026, tham số mặc định cố định | Chiến lược duy nhất có BTC guard + stop + tier sizing; guard chỉ có ý nghĩa ở khung ≤1h (worker chỉ gắn guard khi interval ≤ 1h); tham số cố định nên chỉ tính 1 trial | tier 5/8/40, stop 20%, btc_drop 250 bps; holdout 8760 bar (= 365 ngày) | 1 | 32 |

Tổng trials mới tối đa: 26. N tích lũy cuối: 32.

## Lưu ý theo từng ứng viên (đã kiểm tra code)

- C0–C6 chạy bằng `research_lab()` nguyên bản (walk-forward + freeze + holdout
  + cost scan). C2 truyền thêm `risk_pct=Decimal("1")` qua `**simulation`.
- C7: `walk_forward_composite()` trên phần pre-holdout, rồi holdout bằng
  `simulate_composite()` với `zscore_bars` đóng băng, `start` = đầu holdout.
  Cost scan không có sẵn cho composite → ghi "chưa chạy" ở cột cost scan nếu
  không làm thêm; không bịa.
- C8: `walk_forward_logistic()` trên phần pre-holdout; holdout bằng mẹo
  walk-forward 1 lần: train 900 bar, test 365 bar, grid chỉ còn
  `{zscore_bars: [frozen]}` trên toàn bộ series — cửa sổ test cuối trùng đúng
  365 bar holdout (vì `fold_starts` căn cửa sổ test cuối về bar mới nhất),
  lấy Sharpe của đoạn holdout từ equity curve. Ghi rõ phương pháp này trong
  báo cáo để kiểm chứng được.
- C9: `walk_forward_rotation()` trên phần pre-holdout; holdout bằng
  `simulate_rotation()` với `params_at` trả về period đóng băng, `start` =
  đầu holdout, `anchor` = đầu holdout.
- C10: consensus KHÔNG có walk-forward trong repo (`bots.py` ghi rõ
  "consensus has no walk-forward"; `walk_forward` dùng `decide()` nên consensus
  không bao giờ ra tín hiệu). Tham số cố định từ lý thuyết → toàn bộ giai đoạn
  là OOS (không fit gì cả). Báo cáo Sharpe toàn giai đoạn + Sharpe holdout
  (365 ngày cuối, chạy riêng). Deflated tính trên equity toàn giai đoạn với
  `trial_variance = 0` (1 combo duy nhất) → benchmark skill-less = 0 theo đúng
  công thức repo, nên con số này là **cận trên, không phải deflated đầy đủ**;
  ghi rõ caveat này, không trình bày như ngang hàng với các ứng viên WF.
  Guard dùng BTC 1h closes, cửa sổ 1h.
- C7–C9: `trial_variance` lấy từ `sharpe_variance` của chính run WF đó.
- Nếu một ứng viên lỗi kỹ thuật (thiếu dữ liệu, exception) thì ghi "chưa chạy
  + lý do", không thay bằng ứng viên khác ngoài bảng.

## Báo cáo

`docs/research-deflated-sharpe-results.md`: một bảng duy nhất gồm mọi ứng viên
C0–C10 với OOS Sharpe, holdout Sharpe, fills, N tích lũy, trial variance,
deflated prob, qua gate 0.6 hay không. Kèm manifest hash từng run
(`research/deflated-sharpe-2026-12/<id>.json`, commit cùng báo cáo).
Nếu không ứng viên nào qua 0.6 thì kết luận đúng như vậy và nêu hướng tiếp
theo theo số liệu (thêm dữ liệu, chiến lược mới có lý do — không thử bừa thêm
trong đợt này).
