# Plan nghiên cứu đợt 3: nâng cấp bot rotation thành bot thật sự tốt (pre-register)

Ngày đăng ký: 2026-12-10. Nhánh: `research/round3-perfect-bot` (từ main `e7459e8`).
Lam duyệt 2026-12-10 14:52 CST: "Tạo bot hoàn hảo, không giảm số liệu chỉ
để pass mà nâng cấp nó lên".

Gate: deflated-Sharpe probability ≥ **0.6** (`RESEARCH_APPROVAL_MIN_DEFLATED_SHARPE`
trong `backend/walk_forward.py`). Verdict "good" cần OOS Sharpe > 0,
efficiency ≥ 0.5, VÀ đa số fold có lãi. **Cả hai đều phải đậu.** Không đổi
ngưỡng gate, không nới luật verdict, không merge main, không deploy, không
tạo bot, không đổi code `backend/` (chỉ sửa runner
`scripts/research_deflated_sharpe.py`, như đợt 2).

Đợt 1 (C0–C10, N=32) và đợt 2 (R1–R4, N=44): xem
`docs/research-deflated-sharpe-plan-round2.md` và
`docs/research-deflated-sharpe-results-round2.md`. Đợt 3 tiếp tục từ **N = 44,
KHÔNG reset**. Tối đa 12 trials mới (6 ứng viên × 2), N cuối **56**.

## Vì sao R2b chưa phải bot tốt (mổ xẻ bước 1 — bắt buộc trước khi đăng ký)

R2b (rotation momentum + `absolute_filter` + `regime_sma=200`, period 60,
top_k 2, rebalance 7): OOS Sharpe 1.0328, efficiency 0.7591, deflated 74.56%
(N=38) — qua gate 0.6 nhưng verdict "weak" vì chỉ **7/15 fold lãi (cần 8)**,
holdout 2026 lỗ **−20.67%**. Mổ xẻ lại bằng pipeline thật trên dữ liệu thật
(script phân tích ngoài repo `/tmp/round3-dissect.py`, `/tmp/round3-dissect2.py`
trên Oregon; không phải trial, không tính vào N):

**8 fold không lãi của R2b — chia làm 2 loại:**
- 3 fold PHẲNG (fold 1, 2, 3 — bear 2022): 0 fills, return đúng 0.00%.
  Kiểm chứng: BTC dưới SMA200 cả **100/100 ngày** trong mỗi cửa sổ test —
  cửa regime đóng suốt, chiến lược long-only KHÔNG THỂ có lãi trong các
  fold này dù rebalance nhanh đến đâu. Đây là giới hạn cấu trúc của luật
  verdict (fold phẳng tính như không lãi), không phải lỗi có thể sửa bằng
  tham số. Muốn thắng các fold này phải short/hedge — cần đổi `backend/`,
  ngoài phạm vi đợt 3 (xem mục "Không thử").
- 5 fold LỖ: fold 5 (−14.07%), fold 6 (−1.82%), fold 9 (−24.14%),
  fold 10 (−33.92%), fold 14 (−14.57%). Trong đó **fold 6 là near-miss**
  (chỉ −1.82%): DOGE −838 + XRP −739, bù bởi SOL +799, LINK +334 — chỉ
  cần giảm nhẹ phần thua là lật thành lãi. Fold 5 (XRP −1840, chiếm 87%
  mức lỗ) và fold 14 (SOL −6512, AVAX −3271) đều **do 1 mã thống trị**.
  Fold 9 và 10 lỗ rộng (4 mã và 3 mã cùng lỗ) — khó lật, không đặt cược
  vào chúng.

**Holdout 2026 (−20.67%, 29 fills) — 97% mức lỗ là MỘT lệnh:**
- 12/2025–07/2026: đứng ngoài tiền mặt cả 8 tháng (BTC dưới SMA200).
- 09/2026: +12.16% (bắt đúng nhịp hồi: ETH +612, LINK +778).
- 10/2026: **−22.62%** — tháng giết bot. 11/2026: −9.24%.
- AVAX: mua ~23/09 ở ~$11.3 sau cú spike +57% trong 3 tuần (momentum(60)
  vọt lên #1, 0.795), giữ suốt đợt rơi về $7.03, bán 18/11 khi momentum(60)
  mới lật âm — **một lệnh AVAX lỗ −2002.47 USDT, bằng 97% tổng lỗ
  −2066.89**. ETH là mã duy nhất lãi (+606.35); BNB −297.59, SOL −239.83,
  LINK −125.60.
- Cơ chế gây lỗ, theo thứ tự: (1) **tập trung 50% vốn vào 1 mã**
  (top_k=2, equal weight); (2) **momentum điểm thoát chậm**: momentum(60)
  so giá hiện tại với giá 60 ngày trước — cú spike tháng 9 còn nằm trong
  cửa sổ nên tín hiệu giữ dương (+0.122 tới 10/11) trong khi giá đã rơi
  −38%; (3) không điều chỉnh theo biến động khi chia vốn.

**Kiểm chứng cơ chế trước khi đăng ký (số thật, đã chạy):**
- `ma_gap(60)` của AVAX lật âm ngày **27/10/2026 (−0.041)**, sớm hơn
  momentum(60) đúng 3 tuần (lật âm 17/11, −0.110). Thoát ở ~$8.28 thay
  vì $7.03 tiết kiệm ~15% giá trị vị thế. Ma_gap so giá với trung bình
  60 ngày của chính nó nên phản ứng với cú rơi sớm hơn momentum điểm.
- Trọng số inverse-volatility của AVAX chỉ **0.04–0.09** ở mọi phiên
  rebalance 09–11/2026 (ATR cao nhất nhóm), so với 0.50 của equal weight —
  chia vốn theo 1/ATR cắt mức lỗ AVAX còn khoảng một nửa.
- `vol_adj_momentum` BỊ BÁC cho trường hợp AVAX: AVAX vẫn xếp hạng
  vol-adj #1–#3 suốt đợt rơi (momentum quá lớn nên dù chia cho vol vẫn
  đứng đầu) — đổi feature này KHÔNG tránh được lệnh lỗ đó.
- Rút ngắn rebalance BỊ BÁC: fold phẳng 1–3 có 0 ngày BTC trên SMA200 nên
  rebalance 1 ngày cũng không giao dịch được; còn cú rơi 10/2026 xảy ra
  khi BTC vẫn TRÊN SMA200 nên thoát regime nhanh cũng không thoát được
  tháng 10. Không đăng ký hướng này.

**Bot paper R2b live và vì sao period nhảy 20/60:** bot paper đã tạo xong
2026-12-10 ~14:48 CST ("R2b rotation paper",
id cc3025eb-941e-4031-b29c-952735af9a65); research run live
id 57713969-1db0-4b80-a3c9-81f33820f3ef: OOS Sharpe 0.8778, efficiency 0.7399,
**6/17 fold lãi**, verdict "weak", deflated 0.9275 với trials=2 (API đếm
theo grid, không phải N tích lũy). Khác biệt chính với offline R2b: validator
của API bắt train_bars ≥ 400 (2× regime_sma 200) nên run live có 17 fold thay
vì 15, và fold cuối chọn period 20 nên bot lưu period 20 (không phải 60 như
offline). Kiểm chứng offline bằng WF train_bars=400: từng fold chọn period
theo Sharpe in-sample của cửa sổ train riêng, hai giá trị 20/60 gần ngang
nhau nên lựa chọn lật qua lại giữa các fold; frozen params = mode, hòa thì
lấy fold muộn nhất. File JSON của run live không còn trên Oregon (kết quả
nằm trong DB live Singapore, không phải file); cơ chế đã xác nhận bằng WF
offline.

## Kỷ luật (kế thừa đợt 1–2)

- Chỉ thử đúng các ứng viên đăng ký trước dưới đây (tối đa 6 ứng viên,
  12 trials mới). Không thêm ứng viên giữa chừng vì "thấy hay"; muốn thêm
  thì ghi thêm hàng, cộng trial, nêu lý do — không giấu.
- Mọi ứng viên đều tính vào N, kể cả ứng viên thất bại, kể cả ứng viên chỉ
  chạy một phần. Không reset N về 1 cho từng ứng viên. Không cherry-pick:
  báo cáo đủ cả ứng viên qua và không qua. Số nào chưa chạy được thì ghi
  "chưa chạy + lý do", không điền số ước lượng, không dùng dữ liệu SYNTH.
- Không dò thêm giá trị `regime_sma` (giữ 200) hay `period` ngoài [20, 60]
  đã đăng ký. Không brute-force grid thêm, không thử khung 1m/15m/4h.
- Không shorting/hedge, không dùng funding làm filter — cả hai đều cần đổi
  code `backend/`, ngoài phạm vi đợt này (xem mục "Không thử").

## Giao thức chung (giống đợt 2)

- Nguồn: Binance Spot public klines `https://data-api.binance.vision/api/v3/klines`
  (không cần key, không lệnh thật), chỉ nến đã đóng. Rotation 10 symbol như
  C9/R2b (BTC/ETH/BNB/SOL/XRP/DOGE/ADA/TRX/LINK/AVAX, 1d, 2021-01-01 →
  2026-12-08).
- Chi phí: fee 0.001, slippage 5 bps, vốn 10.000 USDT, allocation 100%,
  objective `sharpe`. Walk-forward: train 300 bar, test 100 bar.
- Holdout chính: 365 ngày cuối (2025-12-09 → 2026-12-08), tham số đóng băng =
  mode của các fold (hòa thì lấy fold muộn nhất), chạy 1 lần duy nhất.
- Deflated Sharpe: `robustness.analyse()` trên equity curve OOS của
  walk-forward, với `trials = N tích lũy` và `trial_variance = sharpe_variance`
  của chính run đó.
- Mỗi run lưu manifest: `config_sha256`, `data_sha256`, `code_version`
  (xem `backend/manifest.py`); dữ liệu thô cache ngoài git.

## Tiêu chí đậu (đăng ký trước — cả ba phải đạt cùng lúc)

1. Verdict **"good"**: OOS Sharpe > 0, efficiency ≥ 0.5, số fold lãi > một nửa
   (với 15 fold: ≥ 8 fold lãi).
2. Deflated Sharpe ≥ **0.6** ở N tích lũy của chính ứng viên đó.
3. Holdout **không thảm hơn R2b**: return ≥ −20.67% (và báo cả holdout Sharpe).

Ứng viên chỉ qua gate deflated mà verdict vẫn "weak" thì vẫn là FAIL — như
R2b. Không có ngoại lệ.

## Các ứng viên đã đăng ký

Base chung mọi ứng viên: rotation 10 symbol, `absolute_filter=True`,
`regime_sma=200`, rebalance 7 ngày, fee/slippage/vốn như giao thức chung.
Grid mỗi ứng viên: `period [20, 60]` = 2 trials.

| ID | Ứng viên (khác base) | Giả thuyết (từ mổ xẻ bước 1) | Trials mới | N tích lũy |
|----|----------------------|-------------------------------|-----------|------------|
| R5 | `weighting=inverse_volatility` (top_k 2, momentum) | Chia vốn theo 1/ATR: AVAX — mã có ATR cao nhất, trọng số inv-vol chỉ 0.04–0.09 so với 0.50 equal — sẽ chỉ gánh ~1/2 mức lỗ khi crash; các fold lỗ do 1 mã thống trị (5, 6, 14) nhẹ đi, fold 6 (−1.82%) có cơ hội lật lãi; holdout AVAX −2002 còn ~−1000. | 2 | 46 |
| R6 | `top_k=3` (momentum, equal) | Đa dạng hóa 50% → 33%/mã: fold 5 (XRP −1840) và fold 14 (SOL −6512) nhẹ đi vì mã crash chỉ chiếm 1/3 vốn; fold 6 near-miss lật lãi khi DOGE/XRP thu nhỏ. Rủi ro: các fold thắng lớn nhờ tập trung (fold 7 +188%, fold 11 +195%) sẽ nhỏ lại — nhưng verdict chỉ cần fold > 0, không cần lớn. | 2 | 48 |
| R7 | `feature=ma_gap` (top_k 2, equal) | Thoát crash sớm hơn: ma_gap(60) của AVAX lật âm 27/10, sớm hơn momentum(60) 3 tuần; tín hiệu mượt hơn (trung bình 60 ngày thay vì 1 điểm giá) nên ít whipsaw hơn ở các fold sideway (9, 10). | 2 | 50 |
| R8 | `top_k=3` + `weighting=inverse_volatility` | Hai cách chống tập trung cùng lúc (thêm mã + chia vốn theo vol): nếu R5 hoặc R6 riêng lẻ đã giúp thì tổ hợp phải ít nhất không tệ hơn về mặt tập trung; kiểm tra xem việc loãng thêm có làm mòn các fold thắng tới mức Sharpe OOS rớt không. | 2 | 52 |
| R9 | `feature=ma_gap` + `weighting=inverse_volatility` | Thoát sớm + vốn nhỏ ở mã biến động mạnh: AVAX vừa bị thoát sớm hơn (ma_gap) vừa chỉ chiếm trọng số nhỏ trong lúc còn nắm giữ — tấn công cả hai cơ chế gây lỗ holdout cùng lúc. | 2 | 54 |
| R10 | `feature=ma_gap` + `top_k=3` | Thoát sớm + đa dạng hóa: tổ hợp còn lại của hai hướng đơn lẻ; kiểm tra xem ma_gap có giữ được edge khi loãng ra 3 mã không. | 2 | 56 |

Tổng trials mới tối đa: 12. N tích lũy cuối: **56**.

Thứ tự chạy là thứ tự đăng ký (R5 → R10): ứng viên đơn lẻ trước (N thấp
hơn, benchmark deflated thấp hơn), tổ hợp sau. Không đổi thứ tự sau khi
thấy kết quả.

## Không thử trong đợt này — ghi rõ lý do từ dữ liệu (không phải bỏ quên)

- **Shorting / hedge khi regime xấu** (thay vì đứng ngoài tiền mặt): là
  hướng duy nhất có thể thắng 3 fold phẳng 2022 — nhưng rotation hiện tại
  là long-only, `backend/rotation.py` không có chiều short; cần đổi code
  `backend/` + thiết kế cơ chế short/hedge. Ngoài phạm vi đợt 3 (cấm đổi
  backend). Ghi lại làm hướng đợt sau, cần Lam duyệt thiết kế riêng.
- **Funding làm bộ lọc bật/tắt**: `RotationRequest` không có trường funding
  filter; bars của rotation không mang funding. Cần đổi `backend/` (plumbing
  funding vào rotation + thêm trường filter). Ngoài phạm vi đợt 3. Đợt 2
  (R3) cũng đã cho thấy funding dạng feature hồi quy làm tệ đi (4.30%).
- **`vol_adj_momentum`**: đã kiểm chứng và BÁC — AVAX vẫn hạng vol-adj
  #1–#3 suốt đợt rơi 09–11/2026, không tránh được lệnh lỗ −2002.
- **Rút ngắn `rebalance_bars` (3/1 ngày)**: đã kiểm chứng và BÁC — fold
  phẳng 1–3 có 0 ngày BTC trên SMA200; cú rơi 10/2026 xảy ra khi BTC vẫn
  trên SMA200 nên thoát nhanh cũng không cứu được tháng 10; chỉ tăng fills
  và phí.
- **`range_position`, composite, `top_k=1`, rebalance 14**: không có bằng
  chứng dữ liệu nào ủng hộ — AVAX cũng đứng gần đỉnh range của nó suốt
  tháng 10 nên `range_position` vẫn chọn nó; composite không dùng được
  `absolute_filter` (bị cấm bởi validator); top_k=1 và rebalance chậm đi
  ngược hướng chống tập trung / thoát sớm.
- **Dò thêm `regime_sma` (100/150/250) hay `period` khác**: đợt 2 đã quyết
  không dò; mỗi giá trị thử thêm là trial mới kéo benchmark deflated lên
  cho mọi ứng viên sau.

## Thay đổi runner (chỉ runner, không sửa `backend/`)

`run_rotation_variant` trong `scripts/research_deflated_sharpe.py` được tổng
quát hóa thêm tham số `feature`, `weighting`, `top_k`, `rebalance_bars`
(mặc định đúng như R2b) để chạy R5–R10; thêm nhánh R5–R10 trong `main()`
và cập nhật docstring + `CANDIDATES`. Grid vẫn chỉ `period [20, 60]`.
Thay đổi này commit cùng plan, TRƯỚC khi chạy số. Test offline core pytest
phải xanh sau thay đổi.

## Báo cáo

`docs/research-deflated-sharpe-results-round3.md`: một bảng duy nhất gồm mọi
ứng viên R5–R10 với OOS Sharpe, efficiency, fold lãi, fills, N tích lũy,
trial variance, deflated prob, holdout Sharpe/return, qua cả ba tiêu chí hay
không; kèm so sánh với R2b (đặc biệt fold 6 có lật không, holdout AVAX còn
bao nhiêu) và ứng viên tốt nhất + vì sao. Kết quả từng run (JSON + manifest):
`research/deflated-sharpe-2026-12/R5.json` … `R10.json`, cập nhật
`summary.json`. Nếu không ứng viên nào đậu cả ba tiêu chí thì kết luận đúng
như vậy — không ép số.

## Kiểm chứng

Chạy lại (nhánh `research/round3-perfect-bot`):

```bash
cd ~/QuantTrading
.venv/bin/python scripts/research_deflated_sharpe.py --out-dir research/deflated-sharpe-2026-12 --trials-start 44 --candidates R5,R6,R7,R8,R9,R10
```

Test trước khi push: offline core pytest phải xanh.
