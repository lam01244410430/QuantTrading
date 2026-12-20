# 08. Giao dịch và an toàn

> **CẢNH BÁO TIỀN THẬT:** Venue live/mainnet đặt lệnh Binance Spot bằng tiền thật. Bạn có thể mất tiền. Backtest, walk-forward, paper và sandbox không dự đoán chắc kết quả live; nội dung này không phải lời khuyên đầu tư. Nghiên cứu hiện có chưa chứng minh được edge. Không bật mainnet nếu chưa có quyết định rõ ràng của chủ tài khoản và kiểm tra độc lập các giới hạn.

## Các venue không giống nhau

| Venue | Tiền và nơi khớp | Bot và giới hạn chính |
| --- | --- | --- |
| `paper` | Số dư ảo trong cơ sở dữ liệu QuantTrading; giá thị trường và depth lấy từ endpoint công khai. Paper bắt đầu với 10.000 USDT. | Lệnh thủ công và bot paper. Bot có thể chạy không cần research; nếu gắn research thì mã vẫn kiểm tra sự khớp của nó. |
| `exchange` | Binance sandbox, chọn Testnet hoặc Demo Trading qua `QT_BINANCE_SANDBOX`; dùng khóa sandbox và không phải mainnet. | Có lệnh thủ công và bot exchange. Bot cần walk-forward phù hợp, được duyệt. Consensus bị từ chối vì không có walk-forward. |
| `live` | Binance Spot mainnet, dùng tiền thật và khóa mainnet. | Lệnh thủ công bị giới hạn 20 USDT mỗi lệnh. Bot dùng đúng 10 USDT cho mỗi lần vào và tổng vốn bot live tối đa 50 USDT. Năm chiến lược có walk-forward (`sma_cross`, `rsi_reversion`, `ma_deviation`, `breakout`, `momentum`) cần research đạt cổng; consensus bị từ chối. Tạo và bắt đầu bot live cần xác nhận mật khẩu. |

Giao diện có thể hiển thị lựa chọn venue live cho một chiến lược, nhưng lựa chọn đó không có nghĩa mọi chiến lược được chấp nhận. Backend từ chối consensus và từ chối bot exchange/live không có research phù hợp. Rotation bị từ chối riêng trên venue live/mainnet; rotation chỉ có thể vận hành trên paper hoặc testnet/sandbox khi research phù hợp. Đây là điểm khác với một số mô tả/ảnh chụp cũ; hành vi hiện tại là nguồn chuẩn.

Với rotation paper/testnet sau ADR 038, `order_notional_usdt` là tổng ngân sách cố định của vòng tái cân bằng, không phải equity compounding của research. Bot so vị thế hiện tại với target notional để tăng/giảm một phần thay vì chỉ mua mã mới hoặc bán mã rời nhóm. Nếu dữ liệu risk bị thiếu/stale hoặc giới hạn VaR/CVaR/stress chạm ngưỡng, bot chỉ có thể giảm hoặc thoát vị thế. Những chẩn đoán này là quan sát vận hành (`operational_observation`), không phải bằng chứng rằng chiến lược có alpha.

## Giới hạn rủi ro và dừng khẩn cấp

Paper risk có mặc định ở cơ sở dữ liệu: lệnh tối đa 5.000 USDT, vị thế tối đa 50% equity, giới hạn lỗ trong ngày 500 USDT và trạng thái halt ban đầu tắt. Giá trị có thể được người quản trị thay đổi trong giới hạn schema. Mỗi lệnh còn cần đủ số dư và qua kiểm tra thị trường.

Live risk ban đầu tắt. Mặc định hàng rào là lệnh tối đa 50 USDT, vị thế tối đa 200 USDT, tổng exposure 500 USDT, tối đa 5 lệnh mở và giới hạn lỗ ngày 50 USDT. Trần riêng 20 USDT cho lệnh thủ công và cỡ cố định 10 USDT cho bot live thấp hơn một số hàng rào này; mọi giới hạn cùng áp dụng, không phải chọn một trong số chúng.

Trước lệnh, backend kiểm tra venue và trạng thái bật/tắt, giới hạn theo lệnh/vị thế/tổng exposure, lỗ ngày, số lệnh mở, số dư và bộ lọc sàn. Bot exchange/live còn qua cổng research. Các nút halt theo tài khoản, dừng giao dịch toàn hệ thống và halt exchange/sandbox là các công tắc khác nhau; halt chặn lệnh mới. Người vận hành cần xác định đúng phạm vi công tắc trước khi dùng.

Live không được bật chỉ bằng một thao tác UI. Khởi động ở chế độ live cần đồng thời:

```text
QT_EXCHANGE_MODE=live
QT_LIVE_TRADING=real-money
```

Thiếu giá trị xác nhận thứ hai khiến ứng dụng từ chối khởi động ở live. Khóa mainnet là cấu hình riêng với khóa sandbox. Khuyến nghị trong `.env.example` là khóa Spot-only, không cho rút tiền và giới hạn IP máy chủ.

## Xác nhận, khóa API và dấu vết

- Bot live yêu cầu xác nhận mật khẩu lúc tạo và lúc bắt đầu chạy. Bật giao dịch live hoặc nới lỏng giới hạn rủi ro live cũng cần xác nhận mật khẩu.
- Thông tin khóa riêng được mã hóa AES-256-GCM bằng `QT_CREDENTIALS_KEY` (32 byte mã hóa Base64). Khi không có khóa master thì không thể lưu khóa người dùng. API không trả khóa đã lưu về trình duyệt.
- Mỗi lệnh sàn có mã client để truy vấn trạng thái lại. Bot dùng ý định gắn với nến để chống xử lý trùng khi consumer nhận lại sự kiện.
- Nhật ký giao dịch lưu các sự kiện để đối chiếu hành động. WebSocket tài khoản cập nhật trạng thái lệnh; worker định kỳ đối soát với nguồn sự thật của Binance. Chênh lệch được ghi thành break để người vận hành xem và xử lý, không nên coi là đã tự giải quyết.

Các cơ chế này giảm rủi ro vận hành nhưng không loại bỏ mất kết nối, biến động giá, lệnh chưa khớp, lỗi sàn hoặc sai cấu hình.

## Huấn luyện sandbox và Telegram

`/training` là trang đọc trạng thái. Engine huấn luyện riêng chỉ chạy khi `QT_TRAINING_ENABLED=1` và máy chủ ở chế độ testnet; cấu hình mẫu tắt chức năng này. Nó dùng khóa sandbox chia sẻ từ môi trường, không dùng khóa mainnet hay khóa người dùng cho luồng training. Testnet/Demo vẫn là môi trường thử nghiệm, nhưng lệnh sandbox là lệnh thật trong tài khoản thử nghiệm của sàn.

Telegram là kênh thông báo tùy chọn. Worker có thể gửi cảnh báo và báo cáo PnL; mã thông báo không đặt, sửa hoặc hủy lệnh. Nếu cấu hình thiếu, worker không gửi thông báo.

Để xem quy tắc cổng bot, chi phí và giới hạn research, đọc lại [chương 06](06-backtest-va-kiem-dinh.md).
