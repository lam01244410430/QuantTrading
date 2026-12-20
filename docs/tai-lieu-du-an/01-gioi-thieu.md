# 01. Giới thiệu

## Mục tiêu

QuantTrading là hệ thống nghiên cứu và kiểm định chiến lược định lượng trên tiền mã hóa giao ngay (Spot) Binance. Hệ thống cho phép biến một quy tắc thành tín hiệu, mô phỏng lệnh, tính chi phí giao dịch và thử kiểm tra ngoài mẫu. Một tài khoản paper (tài khoản mô phỏng có số dư ảo) giúp thử quy trình; nó không biến một chiến lược thành chiến lược có lợi nhuận. Các thuật ngữ giao dịch được giải thích trong [Kiến thức nền](02-kien-thuc-nen.md).

**Đây không phải bot kiếm tiền.** Một kết quả tốt trên quá khứ không bảo đảm kết quả tương lai. Kết quả nghiên cứu hiện có chưa chứng minh được lợi thế; xem [nghiên cứu alpha](07-nghien-cuu-alpha.md) và [cách kiểm định](06-backtest-va-kiem-dinh.md).

## Phạm vi

| Năng lực | Ý nghĩa và giới hạn |
| --- | --- |
| Bộ backtest ngoại tuyến | Chạy mô phỏng độc lập trên dữ liệu CSV cục bộ hoặc dữ liệu tổng hợp `SYNTH`. Định dạng dữ liệu có phiên bản `ohlc-signal/v2`; chương 06 mô tả ví dụ. |
| Dashboard | Giao diện Next.js gọi API nội bộ qua BFF để xem thị trường, giao dịch paper, chạy kiểm định và đọc kết quả. |
| Giao dịch paper | Lệnh ảo được khớp theo độ sâu sổ lệnh công khai Binance; vốn ban đầu của tài khoản paper là 10.000 USDT. |
| Bot | Tạo, dừng và theo dõi bot. Bot paper, bot sandbox và bot live là các venue khác nhau, có giới hạn khác nhau; xem chương 08. |
| Backtest, walk-forward, độ vững | Mô phỏng một đồng hoặc một danh mục, chọn tham số trên đoạn huấn luyện rồi kiểm tra trên đoạn sau, và lấy mẫu lại để xem độ bất định. |
| Nghiên cứu alpha A1–A6c | Tạo thư viện đặc trưng, nghiên cứu IC và độ trễ, luân chuyển danh mục, điểm tổng hợp, mô hình logistic, dữ liệu phi giá, bot paper cho tín hiệu composite và monitor decay chỉ-đọc. Đây là các kết quả/quan sát nghiên cứu, không phải bằng chứng về lợi nhuận. |
| Knowledge RAG (hỏi đáp tăng cường truy xuất) | Tìm đoạn trong các nguồn công khai đã nạp và dùng mô hình Vertex AI để trả lời có trích dẫn. Đây là chức năng tham khảo, không phải công cụ đặt lệnh. |
| Huấn luyện sandbox | Luồng tách biệt, bị tắt mặc định, dùng môi trường thử nghiệm và khóa sandbox dùng chung; không dùng khóa mainnet. Trang `/training` chỉ đọc trạng thái. |
| Cảnh báo Telegram | Worker gửi thông báo trạng thái và báo cáo PnL; chức năng chỉ báo cáo, không đặt hoặc sửa lệnh. |

## Nghiên cứu hiện có và điều nó không chứng minh

Lộ trình nghiên cứu ghi nhận một phép đánh giá SMA cross trên BTCUSDT khung ngày, giai đoạn 2021–2026: Sharpe ngoài mẫu 0,33; khoảng phân vị 5–95% là −0,37 đến 1,10; xác suất Sharpe đã điều chỉnh cho sáu lần thử là 39,8%. Khoảng này chứa cả giá trị âm lẫn dương. Vì vậy, kết quả **không phải bằng chứng vững chắc cho lợi thế giao dịch**. Một kết quả “chưa thấy edge” giúp tránh nhầm may mắn hoặc overfit với tín hiệu có thể lặp lại.

Các con số trên được ghi trong `docs/roadmap-alpha.md`; dữ liệu và báo cáo thô của phép đánh giá không nằm cùng tài liệu dự án để có thể tái tạo độc lập từ chương này. Đây là kết quả được tài liệu dự án báo cáo, không phải kết luận rằng mọi chiến lược hoặc mọi giai đoạn đều đã được kiểm tra.

Vòng nghiên cứu thứ sáu có tín hiệu tốt hơn cho cấu hình rotation hedge J1: Sharpe ngoài mẫu 1,0427, hiệu quả 0,7799 và 10/15 fold có lãi; xem [kết quả vòng 6](../research-deflated-sharpe-results-round6.md). Tuy nhiên holdout của J1 vẫn là −9,59%, xác suất deflated-Sharpe chỉ 71,37% trong bối cảnh nhiều lần thử, và forward evidence còn thiếu mẫu. Vì vậy kết quả này là **ứng viên cần kiểm chứng**, không phải bằng chứng lợi nhuận hay quyền scale vốn/venue.

## Những điều dự án không làm

- Không bảo đảm sinh lời, không đưa ra lời khuyên đầu tư và không chứng minh chiến lược chắc chắn sẽ hoạt động trong tương lai.
- Không có đăng ký công khai hoặc thanh toán thuê bao trong phạm vi dashboard.
- Không thực hiện giao dịch đòn bẩy hoặc bán khống; phạm vi là Binance Spot.
- Không cho bot consensus chạy trên Binance Testnet/Demo hoặc mainnet. Bot exchange/sandbox và live cần một lần chạy walk-forward phù hợp, được duyệt; consensus không có walk-forward nên bị từ chối. Chi tiết hiện hành ở chương 08.
- Không bật mainnet chỉ vì phần mềm có mã hỗ trợ. Mainnet là tiền thật và chỉ được xem xét sau khi chủ sở hữu phê duyệt vận hành.

## Ghi chú về tài liệu cũ

Một số đoạn trong hướng dẫn và ảnh chụp cũ nói bot mainnet chỉ dùng chiến lược consensus. Hành vi hiện tại trong `backend/bots.py`, `backend/schemas.py` và giao diện là: exchange/live cần nghiên cứu walk-forward được duyệt; consensus bị từ chối. Tài liệu này theo mã hiện tại và các cập nhật ADR 017, ADR 020, không theo ảnh hoặc mô tả cũ.
