# Plan nghiên cứu đợt 6: mở grid period [20, 60] cho chân long của ứng viên hedge — gỡ confound fold 4 (pre-register)

Ngày đăng ký: 2026-12-11. Nhánh: `research/round6-hedge-period-grid` (tách từ
`research/round5-hedge-exit`, head `58e9344`). Lam duyệt 2026-12-11 00:40 CST:
**gỡ confound period, giữ nguyên hedge như H1–H4 vòng 4, không vặn thêm
trailing/overlay/stop** (vòng 5 đã đo xong: trailing gây churn, overlay bị dữ
liệu bác bỏ).

Gate: deflated-Sharpe probability ≥ **0.6**
(`RESEARCH_APPROVAL_MIN_DEFLATED_SHARPE` trong `backend/walk_forward.py`).
Verdict "good" cần OOS Sharpe > 0, efficiency ≥ 0.5, VÀ đa số fold có lãi
(≥ 8/15). **Cả hai đều phải đậu, cộng tiêu chí holdout và tiêu chí phụ
fold-by-fold dưới đây.** Không đổi ngưỡng gate, không nới luật verdict,
không merge main, không deploy, không tạo bot, không giao dịch futures thật,
không đọc hay dùng key futures (vòng này chỉ backtest offline).

Đợt 5 kết thúc ở **N = 64** (xem
`docs/research-deflated-sharpe-results-round5.md`). Đợt 6 chạy 4 ứng viên,
mỗi ứng viên **2 trials** (grid period có 2 giá trị), +8 trials, N cuối
**72**. Quy ước ID: chữ cái tiếp sau I là **J** — các ứng viên vòng này là
**J1…J4** (nối chuỗi C0→R→H→I→J; xem `summary.json`).

## Phân tích trước — đã xác minh bằng engine thật, KHÔNG phải trial

### Bản đồ period từng fold của R2b (xác minh lại)

Chạy lại `walk_forward_rotation` cho cấu hình R2b trên dữ liệu cache thật
(script phân tích `/tmp/r6-period-map.py` trên Oregon — phân tích lại run đã
có, không tính trial; khớp đúng OOS Sharpe 1.0328, efficiency 0.7591, 7/15,
variance 0.1081 đã công bố). Period từng fold chọn theo in-sample Sharpe
của cửa sổ train (objective `sharpe`, tie thì grid point đầu thắng):

| Fold | 0 | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 | 11 | 12 | 13 | 14 |
|------|---|---|---|---|---|---|---|---|---|---|----|----|----|----|----|
| R2b period | 60 | 60 | 20 | 60 | **20** | 60 | 20 | 60 | 20 | 60 | 20 | 60 | 60 | 20 | 60 |

Fold 4 chọn period **20** — khớp đúng phân tích vòng 5 (long period 20 lãi
+412,97 USDT trong fold 4, long period 60 lỗ −1.041,29 USDT; hedge chỉ
−158,61 USDT). Các fold thắng của R2b (0, 4, 7, 8, 11, 12, 13) chọn period
20 ở fold 4, 8, 13 và period 60 ở fold 0, 7, 11, 12 — tức là **không có một
period duy nhất nào thắng mọi fold**; freeze period 60 (quyết định D5 vòng 4)
đã khóa mất đúng các fold mà period 20 thắng.

### Kiểm chứng cơ chế: H1-shape với grid [20, 60] (KHÔNG phải trial)

Cùng script `/tmp/r6-period-map.py`, chạy lại `walk_forward_rotation` cho
cấu hình H1 (hedge 25%, confirm 1, stop 10%) nhưng với grid period
`[20, 60]` thay vì freeze 60 — **chỉ để kiểm chứng cơ chế chọn period, không
phải ứng viên đã đăng ký, không ghi JSON, không tính trial**. Kết quả:

- OOS Sharpe **1.0427** (H1 freeze-60: 0.9853; R2b: 1.0328), efficiency
  0.7799, **10/15 fold lãi** (H1: 9/15), trial variance từ grid thật
  **0.1045** (gần R2b 0.1081, như kỳ vọng — cùng grid, cùng dữ liệu).
- **Fold 4: chọn period 20, return +2.29% — lật lại thành lãi** (H1: −8.79%,
  R2b: +3.49%). Confound đã xác minh: mở grid là đủ để chân long chọn đúng
  period 20 ở fold 4; hedge 2022 không đổi (fold 1–3 giữ nguyên
  +8.14/+4.37/+1.59% như H1).
- Không fold thắng nào của R2b bị lật thành lỗ trong kiểm chứng này, nhưng
  có hai điểm cần ghi trước để khỏi ngạc nhiên khi chạy thật: fold 8 mất lợi
  thế period 60 của H1 (27.11% → 11.08%, vẫn lãi — bằng đúng R2b vì cùng
  chọn period 20); fold 10 sâu hơn (H1 −26.57% → −37.39%, R2b −33.92% —
  period 20 thua ở fold này). Fold 5 cải thiện −16.89% → −14.07% dù cùng
  chọn period 60 — đó là **hiệu ứng carry-over**: OOS là một simulation liên
  tục, vị thế cuối fold 4 (period 20) khác vị thế cuối fold 4 của H1
  (period 60) nên fold 5 bắt đầu từ trạng thái khác. Fold return không độc
  lập giữa các fold — đọc bảng fold-by-fold phải nhớ điều này.
- **Số chính thức của J1 là số runner ghi vào `J1.json`, không phải số kiểm
  chứng này.** Kiểm chứng dùng cùng đường code engine mà runner sẽ gọi, nên
  J1 được kỳ vọng tái hiện đúng các số OOS trên — nếu lệch, phải điều tra
  chứ không được ghi đè hay làm tròn cho khớp.

### Kỳ vọng đăng ký trước (định tính, không chốt số)

Mở grid cho chân long chọn period như R2b được kỳ vọng lật lại fold 4
thành lãi ở mọi ứng viên J (vì fold 4 chọn period 20 trong cả R2b lẫn kiểm
chứng H1-shape), trong khi 3 fold phẳng 2022 vẫn thắng nhờ cùng một short
2022. **Nhưng không ứng viên nào được coi là đậu trước khi chạy:** J3/J4
(hedge 50%) có thể lật fold 4 sâu hơn nếu long period 20 tương tác xấu với
hedge lớn hơn; fold 10/6 có thể tệ đi như kiểm chứng đã thấy; và deflated
phụ thuộc variance thật của từng ứng viên. Báo đúng số đo được, fail là fail.

## Cơ chế hedge hiện tại (vòng 4, giữ nguyên toàn bộ)

- Short **BTCUSDT USDⓈ-M perpetual duy nhất, đòn bẩy 1x, isolated margin**,
  notional = `hedge_pct` × equity lúc mở, tối đa 1 hedge, không pyramiding.
- **Mở:** BTC close < SMA200 trong `hedge_confirm_bars` phiên liên tiếp
  (xét ở bar rebalance, khớp ở open bar sau), chỉ khi không còn vị thế long.
- **Đóng:** stop — giá cao nhất trong ngày ≥ entry × (1 + `hedge_stop_pct`
  = 10%), kiểm tra ở mọi bar, khớp ở open bar sau; hoặc reclaim — BTC daily
  close ≥ SMA200 → đóng ngay phiên đó. **Không trailing, không partial,
  không overlay, không stop 5%** — các cơ chế thoát vòng 5 đã đo xong và
  không đưa vào vòng này.
- **Phí futures thật:** taker **0.0005**. Slippage 5 bps như leg spot.
  **Funding thật:** từng print funding 8h của BTCUSDT từ archive công khai
  của Binance; short nhận funding khi rate > 0, trả khi rate < 0.

## Kỷ luật (kế thừa đợt 1–5)

- Chỉ thử đúng các ứng viên đăng ký trước dưới đây (tối đa 4 ứng viên,
  8 trials mới). Không thêm ứng viên giữa chừng; muốn thêm thì ghi thêm
  hàng, cộng trial, nêu lý do — không giấu.
- Mọi ứng viên đều tính vào N, kể cả ứng viên thất bại, kể cả ứng viên chỉ
  chạy một phần. Không reset N. Không cherry-pick: báo cáo đủ cả ứng viên
  qua và không qua. Số nào chưa chạy được thì ghi "chưa chạy + lý do",
  không điền số ước lượng, không dùng dữ liệu SYNTH.
- Không dò thêm `regime_sma` (giữ 200), `top_k` (giữ 2), `weighting` (giữ
  equal), `feature` (giữ momentum), `hedge_pct` / `hedge_confirm_bars`
  ngoài 4 cấu hình H1–H4, `rebalance_bars` (giữ 7). **Grid duy nhất được mở
  là `period: [20, 60]`** — đúng 2 giá trị R2b đã dùng, không thêm giá trị
  period mới (mỗi giá trị thêm là trial mới).

## Giao thức chung (giống đợt 2–5)

- Nguồn: Binance Spot public klines `https://data-api.binance.vision/api/v3/klines`
  (không cần key, không lệnh thật), chỉ nến đã đóng. Rotation 10 symbol như
  C9/R2b (BTC/ETH/BNB/SOL/XRP/DOGE/ADA/TRX/LINK/AVAX, 1d, 2021-01-01 →
  2026-12-08). `data_sha256` phải giống hệt R2b để so sánh trực tiếp được.
- Chi phí leg spot: fee 0.001, slippage 5 bps, vốn 10.000 USDT, allocation
  100%, objective `sharpe`. Walk-forward: train 300 bar, test 100 bar.
- Holdout chính: 365 ngày cuối (2025-12-09 → 2026-12-08), tham số đóng băng
  = mode của các fold (hòa thì lấy fold muộn nhất — hàm `frozen_params`
  trong runner) — với grid 2 giá trị thì frozen period có thể là 20 hoặc
  60 tùy ứng viên, ghi đúng giá trị runner chọn, không ép về 60. Chạy 1 lần
  duy nhất.
- Deflated Sharpe: `robustness.analyse()` trên equity curve OOS của
  walk-forward, với `trials = N tích lũy` và trial variance theo mục
  "Trial variance" dưới đây.
- Mỗi run lưu manifest: `config_sha256`, `data_sha256`, `funding_sha256`,
  `code_version` (xem `backend/manifest.py`); dữ liệu thô cache ngoài git.

## Trial variance — đăng ký trước (KHÁC vòng 4–5: tính lại từ grid thật)

Grid của mỗi ứng viên J là `{"period": [20, 60]}` — **2 combinations**, nên
`sharpe_variance` riêng của run **khác 0 và được tính từ grid thật**, không
dùng proxy R2b 0.1081 nữa. Định nghĩa (đúng code `walk_forward_rotation`
trong `backend/rotation.py`, cùng định nghĩa đã cho ra 0.1081 của R2b):
với mỗi fold, lấy Sharpe in-sample của từng combination trong grid trên cửa
sổ train của fold đó, tính **phương sai mẫu (mẫu số n−1)** của các Sharpe đó,
rồi lấy **trung bình qua 15 fold**. Với grid 2 giá trị, mỗi fold đóng góp
phương sai mẫu của đúng 2 Sharpe in-sample (period 20 và period 60).

- Deflated chính của mỗi ứng viên J dùng **`report.sharpe_variance` của
  chính run đó** (ghi vào `trial_variance_used` trong từng JSON, kèm
  `trial_variance_note` nêu đúng định nghĩa trên).
- Số upper bound với variance 0 vẫn ghi trong từng JSON
  (`robustness_variance0`): phán quyết đậu/fail dùng số chính, không dùng
  upper bound.
- Kỳ vọng (không phải cam kết): variance thật sẽ gần 0.1081 của R2b — kiểm
  chứng cơ chế cho 0.1045 ở H1-shape — vì cùng grid, cùng dữ liệu, cùng
  giao thức; hedge chỉ làm lệch nhẹ Sharpe in-sample giữa hai period. Nếu
  variance thật lệch xa (ví dụ < 0.05 hoặc > 0.20) thì đó là phát hiện phải
  nêu trong report, không được thay bằng proxy cho "đẹp".

## Tiêu chí đậu (đăng ký trước — tất cả phải đạt cùng lúc; giữ nguyên vòng 4–5)

1. Verdict **"good"**: OOS Sharpe > 0, efficiency ≥ 0.5, số fold lãi > một nửa
   (với 15 fold: ≥ 8 fold lãi).
2. Deflated Sharpe ≥ **0.6** ở N tích lũy của chính ứng viên đó, tính bằng
   trial variance thật của grid ứng viên (mục trên).
3. Holdout **không thảm hơn R2b**: return ≥ −20.67% (và báo cả holdout Sharpe).
4. **Tiêu chí phụ bắt buộc:** không fold nào đang thắng ở R2b bị lật thành
   lỗ ở ứng viên (so fold-by-fold; đặc biệt fold 4 và fold 12).
   Ứng viên nào lật ngược một fold thắng thì FAIL, dù 3 tiêu chí trên có đạt.

Ứng viên chỉ qua gate deflated mà verdict vẫn "weak" thì vẫn là FAIL — như
R2b. Không có ngoại lệ.

## Các ứng viên đã đăng ký

Base chung mọi ứng viên: R2b (rotation 10 symbol, momentum, `absolute_filter=True`,
`regime_sma=200`, top_k 2, equal weight, rebalance 7 ngày) + hedge short
BTCUSDT 1x, stop 10%, phí futures taker 0.0005, funding thật từng print —
**chỉ khác H1–H4 ở chỗ chân long được chọn period từ grid `[20, 60]` thay vì
bị freeze ở 60**. Thứ tự ưu tiên khi nhiều điều kiện cùng bar (giữ nguyên
vòng 4–5): **stop > trailing > reclaim** (trailing tắt ở vòng này nên chỉ
còn stop > reclaim).

| ID | Ứng viên (hedge như vòng 4, grid period [20, 60]) | Giả thuyết (từ fills + bản đồ period đã xác minh) | Kỳ vọng đăng ký trước | Trials mới | N tích lũy |
|----|---------------------------------------------------|-----------------------------------------------------|------------------------|-----------|------------|
| J1 | Hedge **25%, confirm 1** (= H1, chỉ mở grid period) | Fold 4 chọn period 20 → lật lại thành lãi như kiểm chứng cơ chế (+2.29%); 3 fold phẳng giữ nguyên nhờ short 2022 | Đậu cả 4 tiêu chí là **có thể** — ứng viên chính của vòng; vẫn có thể fail nếu fold 8/12 co lại thành lỗ hoặc deflated với variance thật rơi dưới 0.6 | 2 | 66 |
| J2 | Hedge **25%, confirm 3** (= H2, chỉ mở grid period) | Như J1; vòng 4 chứng minh confirm 1 ≈ 3 (chỉ khác nhỏ ở fold 6/9/10) nên J2 được kỳ vọng gần J1 | Gần J1; chênh lệch (nếu có) nằm ở các fold whipsaw 6/9/10 | 2 | 68 |
| J3 | Hedge **50%, confirm 1** (= H3, chỉ mở grid period) | Như J1 nhưng hedge gấp đôi: fold phẳng lãi gấp đôi, holdout có thể dương như H3 (+2.20%); bù lại fold 4 có thể lỗ sâu hơn nếu long period 20 tương tác xấu với hedge lớn | Holdout tốt nhất vòng; rủi ro fail tiêu chí phụ cao hơn J1 (fold 4 sâu hơn, fold 6 tệ hơn như H3/H4 vòng 4) | 2 | 70 |
| J4 | Hedge **50%, confirm 3** (= H4, chỉ mở grid period) | Như J3; confirm 3 kỳ vọng ≈ confirm 1 như vòng 4 | Gần J3 | 2 | 72 |

Tổng trials mới tối đa: 8. N tích lũy cuối: **72**.

Thứ tự chạy là thứ tự đăng ký (J1 → J4). Không đổi thứ tự sau khi thấy
kết quả.

## Cost scan (bắt buộc — như vòng 4–5)

Mỗi ứng viên chạy thêm cost scan với **phí futures taker {0, 0.0005,
0.001}** (giữ phí spot 0.001 và slippage 5 bps), báo OOS Sharpe / return
cho từng mức. Cost scan là chạy lại cùng cấu hình, **không tính trial mới**.

## Thay đổi code (backtest layer + runner, trên nhánh `research/round6-hedge-period-grid`)

1. **Runner (`scripts/research_deflated_sharpe.py`)** — thay đổi duy nhất
   về hành vi:
   - `run_rotation_variant` nhận thêm `grid_periods` (mặc định None = hành
     vi cũ: `{"period": [60]}` khi có hedge, `{"period": [20, 60]}` khi
     không) và `use_own_variance` (mặc định False = hành vi cũ, proxy R2b
     cho H/I). Khi cả hai được đặt (chỉ J1–J4), grid là `[20, 60]` và
     deflated chính dùng `report.sharpe_variance` của chính run đó.
   - `main()` thêm nhánh J1–J4 (`trials += 2` mỗi ứng viên, hedge config
     đúng H1–H4, `grid_periods=(20, 60)`, `use_own_variance=True`) và thêm
     J1–J4 vào `CANDIDATES`; cập nhật docstring + help text
     (`--trials-start 64` cho vòng 6).
   - **Engine không cần đổi:** `walk_forward_rotation`
     (`backend/rotation.py`) đã chuẩn bị đủ mọi period trong grid, chọn
     period tốt nhất từng fold theo in-sample Sharpe, và tính
     `sharpe_variance` từ grid — đúng đường code R2b vẫn dùng. Không sửa
     `backend/rotation.py`, `backend/schemas.py`, `backend/walk_forward.py`.
2. **Test** — thêm vào `backend/tests/test_rotation_hedge.py`:
   walk-forward với hedge + grid period 2 giá trị trên dữ liệu nhỏ: chạy
   được, `combinations == 2`, `sharpe_variance` tính từ grid thật (khác 0
   khi hai period cho Sharpe in-sample khác nhau), từng fold chỉ chọn
   period trong grid, và hedge vẫn mở/đóng bình thường khi period đổi giữa
   các fold. Test hiện có + mới phải xanh, lint xanh.

**Không làm trong vòng này:** execution/bot/paper/futures adapter/live
(`backend/bots.py`, `backend/live.py`, `backend/exchange.py` không đổi);
không đổi `walk_forward.verdict` hay gate 0.6; không vặn thêm bất kỳ cần
gạt thoát hedge nào (trailing/partial/overlay/stop — vòng 5 đã đo xong);
không thêm giá trị period ngoài [20, 60]; không đổi luật tính trial nào
khác ngoài variance thật đã đăng ký ở trên.

## Báo cáo

`docs/research-deflated-sharpe-results-round6.md`: một bảng duy nhất gồm
mọi ứng viên J1–J4 với OOS Sharpe, efficiency, fold lãi, fills (tách fills
hedge), N tích lũy, trial variance dùng (thật, từ grid), deflated prob (cả
hai số: chính và upper bound variance-0), holdout Sharpe/return, frozen
period, qua cả bốn tiêu chí hay không; kèm **bảng fold-by-fold J vs R2b và
H1–H4** (đặc biệt fold 4, 8, 10, 12), bảng period từng fold của mỗi ứng viên
J (để thấy fold nào chọn 20, fold nào chọn 60), và cost scan phí futures.
Kết quả từng run (JSON + manifest):
`research/deflated-sharpe-2026-12/J1.json` … `J4.json`, cập nhật
`summary.json` (giữ đủ chuỗi C0→I4→J4, 35 records). Nếu không ứng viên nào
đậu cả bốn tiêu chí thì kết luận đúng như vậy — không ép số — và nêu bước
tiếp theo để Lam quyết.

## Kiểm chứng

Chạy lại (nhánh `research/round6-hedge-period-grid`):

```bash
cd ~/QuantTrading
.venv/bin/python scripts/research_deflated_sharpe.py --out-dir research/deflated-sharpe-2026-12 --trials-start 64 --candidates J1,J2,J3,J4
```

Test trước khi push code: offline core pytest phải xanh; ruff xanh.
