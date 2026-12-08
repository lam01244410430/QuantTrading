# 04. Dữ liệu thị trường

## Phạm vi dữ liệu

`backend/market.py` cho phép 10 cặp Spot định giá bằng USDT: `BTCUSDT`, `ETHUSDT`, `BNBUSDT`, `SOLUSDT`, `XRPUSDT`, `DOGEUSDT`, `ADAUSDT`, `TRXUSDT`, `LINKUSDT` và `AVAXUSDT`. Các khung giá thị trường là `1m`, `15m`, `1h`, `4h`, `1d` và `1w`. REST và WebSocket được giải thích trong [bảng thuật ngữ hạ tầng](02-kien-thuc-nen.md#hạ-tầng-phần-mềm).

Không phải mọi chức năng nhận mọi khung. Backtest coin nhận `15m`, `1h`, `4h`, `1d`; deep history backfill hiện xử lý bốn khung đó. Giao diện giá có thể hiển thị thêm `1m` và `1w`. Nghiên cứu study nhận `15m`, `1h`, `4h`, `1d`; bot hỗ trợ tới `1d`.

## Cách nạp và sửa dữ liệu

1. **REST polling** là đường mặc định cho việc đồng bộ giá. Dữ liệu nến công khai không cần khóa tài khoản.
2. **Collector WebSocket** là cấu hình tùy chọn. Nó nhận thông báo kline và chỉ đóng nến khi cờ đóng của sàn là đúng. Đồng hồ máy chủ không tự kết thúc nến.
3. **Backfill lịch sử** lấy trang REST cũ hơn và khôi phục lỗ hổng. Mỗi tick backfill đọc tiến độ từ cơ sở dữ liệu để tiếp tục sau khi gián đoạn. Một trang có tối đa 1.000 nến; worker có ngân sách tối đa 20 trang cho một tick. Mục tiêu cấu hình theo khung là 5 năm cho `1d`, 3 năm cho `4h`, 2 năm cho `1h` và 1 năm cho `15m`; đây là mục tiêu nạp, không phải cam kết sàn luôn cung cấp đủ dữ liệu.
4. **Tính bất biến:** khi một nến đã đóng, thao tác lưu thông thường không ghi đè lại OHLCV của nến đó. Quy trình sửa dữ liệu có thể bổ sung taker-buy volume còn thiếu; không coi đó là quyền sửa tùy ý giá đã đóng.

Collector dùng trạng thái từng chuỗi. Nếu thiếu một nến, nó dừng phát sự kiện cho chuỗi đó, yêu cầu REST sửa khoảng trống rồi phát lại dữ liệu. Nếu chưa sửa được, chuỗi giữ trạng thái `gap`, không giả vờ rằng dữ liệu liên tục. ADR 015 mô tả backfill; ADR 009 mô tả collector và phát sự kiện.

## `data_gap` là gì?

`data_gap` nghĩa là có nến đóng bị thiếu giữa quan sát đầu và cuối của chuỗi mà nghiên cứu cần. Backtest/study kiểm tra số nến kỳ vọng so với số nến có thật; nếu thiếu, worker kết thúc tác vụ với lỗi này thay vì lặng lẽ coi hai điểm xa nhau là hai nến liên tiếp. Bot cũng bỏ qua nến khi trạng thái chuỗi là `gap`.

Ví dụ ở khung 1 giờ, nếu dữ liệu có nến 10:00 và 12:00 nhưng thiếu 11:00, độ dài danh sách không đủ để đại diện cho hai bước thời gian đúng. Không nên diễn giải kết quả đó như thể nến 11:00 không tồn tại.

## Dữ liệu `SYNTH`

`SYNTH` là chuỗi dữ liệu tổng hợp có trong repo để chạy demo và kiểm tra quy trình. Nó không phải giá lịch sử BTC, không dùng để khẳng định lợi nhuận trên thị trường. Engine CLI ngoại tuyến chỉ nhận CSV cục bộ; dashboard có thể nạp fixture tổng hợp riêng. Một run `SYNTH` không chấp nhận một số tùy chọn lịch sử/portfolio/risk sizing vốn dành cho backtest coin.

## Dữ liệu phi giá: taker-buy volume và funding

Nến Binance có thể chứa khối lượng giao dịch mua chủ động của taker. A5 dùng nó để tạo `taker_buy_ratio`, tức tỷ lệ khối lượng mua chủ động trên tổng volume khi dữ liệu hợp lệ. Giá trị không hợp lệ hoặc vượt tổng volume bị loại.

`funding_rate` là chuỗi lịch sử funding của hợp đồng USD-M, không phải giao dịch Spot. Mã lưu và backfill funding riêng, dò khoảng trống theo nhịp dự kiến khoảng tám giờ, rồi đưa feature này vào các đường nghiên cứu A1–A4 theo ADR 026. Funding có ý nghĩa với thị trường hợp đồng, nhưng không làm cho bot Spot thành bot phái sinh.

**Open interest hiện nằm ngoài phạm vi.** ADR 026 không đưa nó vào A5: nguồn dữ liệu và lịch sử chưa được tích hợp thành chuỗi có chất lượng, căn thời gian và kiểm soát khả năng tái tạo cần thiết. Vì thế tài liệu không coi open interest là feature đang được tính.
