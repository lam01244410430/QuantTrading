# 11. Câu hỏi thường gặp

### 1. Bot có kiếm được tiền không?

Không có điều đó được bảo đảm. Đây là hệ thống nghiên cứu và mô phỏng. Kết quả hiện có của SMA cross trên BTCUSDT ngày có Sharpe ngoài mẫu 0,33 và khoảng 5–95% từ −0,37 đến 1,10; dự án kết luận chưa có bằng chứng đủ mạnh để nói đã tìm thấy lợi thế.

### 2. Vì sao backtest lãi mà bot có thể lỗ?

Backtest phụ thuộc vào chuỗi lịch sử, cách khớp, phí và trượt giá. Thị trường tương lai có thể khác; lệnh thật còn chịu thanh khoản, giới hạn sàn, độ trễ và lỗi vận hành. Vì thế chương 06 yêu cầu ngoài mẫu và độ vững thay vì chỉ nhìn tổng lợi nhuận.

### 3. Làm sao biết mô hình không nhìn trước tương lai?

Backtest tạo tín hiệu khi nến đóng và mô phỏng fill ở giá mở cửa nến kế tiếp. Walk-forward chọn tham số chỉ trên cửa sổ huấn luyện rồi đánh giá trên cửa sổ sau. Nghiên cứu alpha bắt đầu lợi nhuận mục tiêu ở open tiếp theo và có purge/embargo cho nhãn chồng lấn. Các biện pháp này giảm look-ahead bias nhưng không loại bỏ mọi sai lệch dữ liệu.

### 4. Verdict `good` có nghĩa là đã an toàn để chạy mainnet không?

Không. Nó chỉ thỏa quy tắc verdict của walk-forward. Bot exchange/live còn cần nghiên cứu đúng symbol, khung, chiến lược, `risk_pct` và tham số; tối thiểu bốn fold, mười fills, chi phí đủ lớn và dữ liệu mới. Cổng này không dự báo lợi nhuận và không thay quyết định của chủ tài khoản.

### 5. Paper có giống tài khoản thật không?

Không. Paper dùng tiền ảo và mô phỏng khớp theo snapshot sổ lệnh công khai. Nó không gửi lệnh lên Binance. Mainnet gửi lệnh có ký bằng tiền thật; có thể khớp khác hoặc không khớp.

### 6. Tiền thật được bảo vệ thế nào?

Mã có giới hạn cứng cho lệnh thủ công và bot, hàng rào theo tài khoản, halt, xác nhận mật khẩu cho thao tác nhạy cảm, kiểm tra nghiên cứu, mã client để đối chiếu, audit log và đồng bộ trạng thái với Binance. Những biện pháp này giảm rủi ro, không thể loại bỏ mất vốn hoặc lỗi sàn.

### 7. Sandbox Testnet/Demo khác mainnet ra sao?

Testnet/Demo dùng môi trường và tiền thử nghiệm của Binance. Live dùng tài khoản Spot mainnet và tiền thật. Backend yêu cầu xác nhận môi trường live rõ ràng; không dùng cùng một khóa hay coi việc chạy sandbox là sự đồng ý cho mainnet.

### 8. Vì sao bot consensus không chạy exchange hoặc live?

Consensus là tổ hợp ba bộ quy tắc, nhưng không có workflow walk-forward tương ứng. Schema từ chối gắn `research_run_id` cho consensus, trong khi backend yêu cầu research đã duyệt cho cả exchange và live. Vì vậy backend từ chối với `research_required`.

### 9. Nghiên cứu alpha đã tạo bot chưa?

Chưa. A1 tạo study, A2–A4 là các đường nghiên cứu/backtest, A5 bổ sung feature phi giá. Các run này chưa được chấp nhận làm research link cho bot hiện tại; A6 theo dõi độ suy giảm và kết nối alpha với paper bot vẫn là kế hoạch.

### 10. Vì sao backtest dừng với `data_gap`?

Vì chuỗi cần có nến đóng liên tiếp mà trong đoạn đã chọn thiếu một hay nhiều mốc. Hệ thống báo lỗi thay vì giả vờ dữ liệu liền mạch; hãy chờ backfill hoặc chọn đoạn dữ liệu có đủ nến.

### 11. Kết quả có chạy lại ra y hệt không?

Engine ngoại tuyến dùng Decimal, đầu vào cục bộ và hash tệp để truy lại. Robustness cố định seed nên cùng dữ liệu cho cùng mẫu bootstrap/Monte Carlo. Kết quả dashboard vẫn phụ thuộc snapshot lịch sử, phiên bản mã và cấu hình phí/slippage; không thể hứa mọi hệ thống triển khai cho kết quả giống nhau nếu các đầu vào khác.

### 12. Vì sao dự án dùng crypto và Binance?

Phạm vi nghiên cứu chọn một thị trường có dữ liệu nến công khai, nhiều khung và API Spot thuận tiện cho thử nghiệm. Đây là lựa chọn phạm vi kỹ thuật, không phải tuyên bố rằng crypto dễ sinh lời hoặc phù hợp với mọi nhà đầu tư.

### 13. Hệ thống có short hoặc đòn bẩy không?

Không. Các chiến lược được mô tả ở đây là long-only trên Spot; hệ thống không mở vị thế bán khống hoặc dùng đòn bẩy.

### 14. `SYNTH` là dữ liệu thị trường thật phải không?

Không. Đó là chuỗi tổng hợp nằm trong repo để kiểm tra engine, giao diện và quy trình. Chỉ dùng kết quả `SYNTH` để xác nhận hoạt động kỹ thuật, không dùng để kết luận chiến lược trên BTC hay tài sản thật.

### 15. Knowledge RAG có thể khuyên mua/bán không?

Không. Nó tìm trong nguồn đã thêm, trả lời dựa trên đoạn có trích dẫn và chỉ mang tính giáo dục. Prompt và code yêu cầu không đưa khuyến nghị mua/bán, dự đoán giá hoặc tuyên bố đã đặt lệnh.
