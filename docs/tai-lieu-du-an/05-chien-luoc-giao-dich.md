# 05. Chiến lược giao dịch

Các chiến lược dưới đây chỉ mua rồi bán Spot; không mở vị thế short. Quy tắc được tính trên nến đã đóng. Với backtest coin, tín hiệu của nến hiện tại được khớp ở giá mở cửa nến kế tiếp, không phải ở giá đóng cửa vừa dùng để tạo tín hiệu. Điều này hạn chế nhìn trước tương lai.

Các tham số mặc định và giới hạn dưới đây lấy từ `backend/schemas.py`; quy tắc tín hiệu nằm ở `backend/strategies.py`. Bot hỗ trợ khung `1m`, `15m`, `1h`, `4h`, `1d`. Bot cần đủ dữ liệu warmup trước khi phát tín hiệu.

## Năm chiến lược đơn

| Chiến lược | Quy tắc BUY / SELL | Tham số mặc định và miền hợp lệ | Ví dụ |
| --- | --- | --- | --- |
| `sma_cross` | BUY khi SMA nhanh trước đó nhỏ hơn hoặc bằng SMA chậm, rồi cắt lên cao hơn. SELL khi SMA nhanh trước đó lớn hơn hoặc bằng SMA chậm, rồi cắt xuống thấp hơn. | `fast=7` (2–200); `slow=25` (3–400); bắt buộc `fast < slow`. | Nếu SMA nhanh vừa chuyển từ 99 dưới SMA chậm 100 lên 101 trên SMA chậm 100, quy tắc phát BUY. |
| `rsi_reversion` | BUY khi RSI nhỏ hơn ngưỡng quá bán; SELL khi đang giữ vị thế và RSI lớn hơn ngưỡng quá mua. | `period=14` (2–100); `oversold=30` (1–49); `overbought=70` (51–99). | Với ngưỡng mặc định, RSI 29 có thể tạo BUY nếu chưa có vị thế; RSI 71 có thể tạo SELL khi đang giữ. |
| `ma_deviation` | Tính SMA. BUY khi giá đóng cửa nằm dưới MA một khoảng bằng hoặc lớn hơn `entry_pct`, nhưng chưa chạm/vượt dải dừng `stop_pct`. SELL khi giá trở lại mức `exit_pct` hoặc thấp hơn dải dừng. | `period=25` (5–200); `entry_pct=5` (1–50); `exit_pct=0` (0–49); `stop_pct=10` (2–90); phải có `exit_pct < entry_pct < stop_pct`. | MA là 100, entry 5% tạo mức 95, stop 10% tạo mức 90. Giá đóng 92 có thể mua; giá 89 không mua vì đã ở dưới dải dừng. Khi đang giữ, giá về 100 hoặc xuống 90 sẽ tạo SELL. |
| `breakout` | BUY khi giá đóng cửa cao hơn mức đóng cửa cao nhất trong `period` nến liền trước. SELL khi giá thấp hơn mức đóng cửa thấp nhất trong `exit_period` nến liền trước. So sánh là nghiêm ngặt. | `period=20` (2–200); `exit_period=10` (1–200); `exit_period` không vượt `period`. | Nếu 20 nến trước có mức đóng cao nhất 110 và nến hiện tại đóng 111, phát BUY. |
| `momentum` | So giá đóng hiện tại với giá đóng `period` nến trước. BUY khi tăng ít nhất `entry_pct`; SELL khi giảm ít nhất `exit_pct`. Mốc bằng cũng được tính là đạt. | `period=20` (1–200); `entry_pct=5` (1–100); `exit_pct=0` (0–50). | Nếu giá tham chiếu là 100 và `entry_pct=5`, giá 105 đạt điều kiện BUY. Với `exit_pct=0`, khi có vị thế thì giá hiện tại bằng hoặc thấp hơn 100 tạo SELL. |

Các chỉ báo không thể tính ngay từ nến đầu. SMA cross cần dữ liệu đến hết thời gian trung bình chậm; RSI, breakout và momentum cần lịch sử đủ cho tham số tương ứng; MA deviation cần đủ số nến của MA.

## `consensus`: bỏ phiếu từ ba quy tắc

Consensus dùng đúng ba cử tri với tham số mặc định: `sma_cross`, `rsi_reversion` và `ma_deviation`. Nó có warmup 26 nến đóng. Khi chưa có vị thế, một hoặc nhiều cử tri cùng phát BUY có thể mở vị thế. Khi đang giữ, chỉ cần một trong các cử tri đã tham gia vị thế phát SELL là bot thoát. `breakout` và `momentum` không phải cử tri của consensus.

| Tham số | Mặc định | Miền hợp lệ |
| --- | ---: | ---: |
| Tỷ lệ tiền tự do khi có 1, 2, 3 phiếu: `tier1_pct`, `tier2_pct`, `tier3_pct` | 5%, 8%, 40% | Mỗi tỷ lệ 1–100%; không được giảm khi số phiếu tăng |
| Dừng lỗ cứng `stop_loss_pct` | 20% | 1–90% |
| Ngưỡng giảm BTC `btc_drop_bps` | 250 điểm cơ bản (2,5%) | 50–5.000 điểm cơ bản |

Ví dụ, nếu tài khoản còn 1.000 USDT tự do và chỉ có một cử tri đồng ý, mức cấp vốn cho lần vào là 5% × 1.000 = 50 USDT. Nếu cả ba đồng ý, mức theo tier là 40% × 1.000 = 400 USDT. Đây là tỷ lệ của tiền tự do, không phải tỷ lệ lợi nhuận.

Consensus có ba lớp thoát bổ sung:

1. **Dừng lỗ cứng:** khi giá kiểm tra thấp hơn hoặc bằng 80% giá vào (mặc định giảm 20%), bot yêu cầu thoát toàn bộ vị thế. Ví dụ vào ở 100 thì ngưỡng dừng là 80.
2. **Bảo vệ khi BTC giảm:** nếu BTC giảm ít nhất 250 bps trong khoảng một giờ, bot bán một nửa vị thế thay vì đóng toàn bộ. Khi tín hiệu giảm lặp lại sau khoảng bảo vệ, có thể có lần giảm tiếp. Bot cũng không mở thêm vị thế khi điều kiện giảm đang bật.
3. **Chờ sau stop:** sau khi dừng lỗ, bot đợi tín hiệu đã dẫn tới vị thế kết thúc trước khi vào lại; việc này tránh tái vào liên tục khi tín hiệu cũ vẫn còn.

`consensus` không nhận `risk_pct`, vì kích thước lệnh của nó dựa trên các tier. Nó cũng không có walk-forward riêng, nên không đủ điều kiện gắn nghiên cứu và bị từ chối ở venue exchange/live. Xem chương 08.

## Kích thước vị thế và chi phí

- **Kích thước cố định:** CLI ngoại tuyến dùng `position_size` là số đơn vị tài sản của hợp đồng CSV. Với backtest coin và bot paper, người dùng đặt ngân sách hoặc giá trị lệnh theo tham số của yêu cầu; không nên nhầm đơn vị CSV với USDT. Bot live dùng đúng 10 USDT cho một lần vào lệnh, không dùng `risk_pct`.
- **`risk_pct` theo ATR:** `risk_pct` là phần trăm ngân sách mà một chuyển động ATR trung bình được phép tiêu hao. Công thức lấy ngân sách × `risk_pct` chia tỷ lệ ATR/giá, sau đó giới hạn tối đa bằng ngân sách ban đầu. Ví dụ ngân sách 1.000 USDT, `risk_pct=1%`, ATR/giá là 2% thì mức vốn được dùng tối đa là 500 USDT; nếu biến động cao hơn, kích thước giảm. Mã chấp nhận giá trị lớn hơn 0 đến 100%; không hỗ trợ cho consensus hoặc bot live.
- **Chi phí backtest coin:** request mặc định dùng phí 0,001 (0,1%), trượt giá 0 bps và phân bổ 100%; người dùng có thể thay đổi phí và slippage. Slippage cố định theo điểm cơ bản là mô hình giá, không phải sổ lệnh lịch sử.
- **Paper:** phí taker/maker mặc định cũng là 0,001 nhưng paper khớp trên sổ lệnh công khai và giới hạn mức tham gia ở mỗi mức giá. Chi tiết ở chương 06.
- **Thời điểm khớp:** trong mô phỏng nến, tín hiệu tại nến đóng dùng giá mở cửa nến kế tiếp. Một lệnh paper thật trong ứng dụng ảo được khớp theo depth snapshot, nên hai chế độ không có cùng mô hình thực thi.
