# 02. Kiến thức nền và bảng thuật ngữ

Chương này giới thiệu các từ dùng trong phần còn lại. Các số liệu trong ví dụ chỉ để minh họa phép tính, không phải khuyến nghị mua bán.

## Thị trường và dữ liệu

| Thuật ngữ | Giải thích ngắn |
| --- | --- |
| Tiền mã hóa | Tài sản số được giao dịch qua các mạng và sàn. Giá có thể biến động mạnh, thị trường hoạt động liên tục. |
| Spot (giao ngay) | Mua hoặc bán tài sản đang có, không phải hợp đồng đòn bẩy. Ví dụ mua BTC bằng USDT là đổi một tài sản lấy tài sản kia. |
| USDT | Stablecoin được dùng làm đồng định giá phổ biến. Giá trị quy đổi của nó cũng có rủi ro và không được hệ thống bảo đảm. |
| Cặp giao dịch | Hai tài sản được đổi với nhau. `BTCUSDT` nghĩa là giá của BTC được biểu diễn bằng USDT. |
| OHLCV | Năm trường của một nến: giá mở cửa (Open), cao nhất (High), thấp nhất (Low), đóng cửa (Close) và khối lượng (Volume). |
| Nến | Tóm tắt biến động trong một khoảng thời gian. Nếu nến 1 giờ mở lúc 10:00, nó mô tả giao dịch đến trước giờ 11:00; hệ thống chỉ coi nến đã đóng khi sàn xác nhận. |
| Khung thời gian | Độ dài mỗi nến, như 15 phút, 1 giờ hoặc 1 ngày. Thay khung thời gian làm thay đổi tín hiệu và số quan sát. |
| Sổ lệnh | Danh sách lệnh mua (bids) và bán (asks) đang chờ, được xếp theo giá. Sổ công khai chỉ là ảnh chụp thanh khoản quan sát được, không bảo đảm lệnh tương lai sẽ khớp như vậy. |
| Maker | Lệnh bổ sung thanh khoản vào sổ, thường là lệnh giới hạn đang chờ. |
| Taker | Lệnh lấy thanh khoản có sẵn, thường khớp ngay với giá đối ứng. |
| Phí | Khoản trả cho giao dịch. Ví dụ phí 0,1% trên 100 USDT là 0,10 USDT. Phí thực tế phụ thuộc venue và cấu hình. |
| Trượt giá | Chênh lệch giữa giá dự kiến và giá khớp. Khi một lệnh lớn đi qua nhiều mức giá, giá bình quân có thể bất lợi hơn mức tốt nhất. |
| Market | Lệnh yêu cầu khớp ngay theo giá khả dụng; ưu tiên khớp hơn là bảo đảm một mức giá. |
| Limit | Lệnh chỉ khớp tại giá giới hạn hoặc tốt hơn. Nó có thể không khớp. |
| Stop-Limit | Khi giá chạm mức kích hoạt, hệ thống gửi lệnh giới hạn. Giá kích hoạt không bảo đảm lệnh đó sẽ được khớp. |
| Taker-buy volume | Phần khối lượng mua chủ động trong nến. Đây là dữ liệu tổng hợp từ giao dịch, không phải dự đoán giá. |
| Funding rate | Khoản thanh toán định kỳ giữa hai phía của hợp đồng vĩnh cửu. Dự án dùng lịch sử funding làm đặc trưng nghiên cứu; đây không phải phí của lệnh Spot. |
| Open interest | Tổng vị thế hợp đồng phái sinh còn mở. Dữ liệu này không thuộc phạm vi nghiên cứu A5 hiện tại. |

## Chỉ báo và quy tắc chiến lược

| Thuật ngữ | Giải thích ngắn |
| --- | --- |
| SMA (Simple Moving Average) | Trung bình cộng giá đóng cửa của một số nến gần nhất. SMA 3 của giá 10, 11, 12 là 11. |
| RSI (Relative Strength Index) | Chỉ báo dao động dựa trên mức tăng và giảm gần đây. RSI thấp/cao thường được dùng để định nghĩa vùng quá bán/quá mua, nhưng không đảm bảo giá sẽ đảo chiều. |
| ATR (Average True Range) | Ước lượng biên độ biến động gần đây. Nếu ATR tăng, biến động mỗi nến trung bình lớn hơn; trong dự án nó có thể dùng để định cỡ vị thế theo rủi ro. |
| Tín hiệu | Kết quả quy tắc tại một thời điểm, thường là BUY, SELL hoặc không hành động. Tín hiệu không đồng nghĩa với lệnh đã khớp. |
| Warmup | Số nến cần có trước khi một chỉ báo đủ dữ liệu để tính. Ví dụ SMA 25 cần lịch sử đủ dài trước khi tạo tín hiệu hợp lệ. |

## Lợi nhuận và rủi ro

| Thuật ngữ | Giải thích ngắn |
| --- | --- |
| PnL (lãi/lỗ) | Chênh lệch giá trị tài sản so với vốn hoặc giá vốn. Cần phân biệt PnL đã chốt với lãi/lỗ chưa thực hiện của vị thế còn mở. |
| Lợi nhuận (return) | Thay đổi vốn theo tỷ lệ. Vốn 100 tăng lên 105 tương ứng lợi nhuận 5%, trước khi xét các chi phí nếu báo cáo chưa trừ chúng. |
| Drawdown | Mức giảm của vốn từ một đỉnh trước đó. Nếu vốn từng lên 110 rồi xuống 99 thì drawdown từ đỉnh là 10%. |
| Maximum drawdown | Drawdown lớn nhất trong giai đoạn mô phỏng. Nó cho biết mức sụt giảm sâu nhất, không phải mức lỗ tối đa có thể xảy ra trong tương lai. |
| Sharpe | Lợi nhuận vượt trội được so với độ biến động của chuỗi lợi nhuận; dự án báo cáo Sharpe thường niên hóa. Sharpe cao trong mẫu ngắn vẫn có thể do ngẫu nhiên. |
| Sortino | Tương tự Sharpe nhưng tập trung vào biến động phía giảm. Nó không loại bỏ rủi ro và cũng có thể thiếu ổn định khi ít dữ liệu. |
| Win rate | Tỷ lệ giao dịch thắng theo cách tính của báo cáo. Một tỷ lệ cao không có nghĩa là lời: vài khoản lỗ lớn có thể vượt nhiều khoản lời nhỏ. |
| Round trip | Một chu trình vị thế từ lúc mở đến khi đóng. Đây là cách đếm giao dịch hoàn tất trong một số báo cáo. |
| Exposure | Tỷ lệ vốn hoặc thời gian có vị thế. Có exposure bằng 0 nghĩa là chiến lược không giữ vị thế trong đoạn đó. |
| Mua và giữ | Mốc so sánh giả định mua tài sản đầu kỳ rồi giữ đến cuối kỳ. Nó không phải chiến lược đối chứng hoàn hảo cho mọi câu hỏi. |

`quanttrading/metrics.py` tính các thước đo thuần trên đường vốn như lợi nhuận chuỗi, Sharpe thường niên hóa, Sortino thường niên hóa và tỷ lệ thắng. `backend/metrics.py` bổ sung các số dùng trong backtest dashboard, gồm lợi nhuận, drawdown tối đa, số round trip, tỷ lệ thắng, exposure và lợi nhuận mua-và-giữ. Vì vậy, không nên suy ra rằng dashboard tính mọi thước đo thống kê có thể có.

## Nghiên cứu và kiểm định

| Thuật ngữ | Giải thích ngắn |
| --- | --- |
| Backtest | Chạy quy tắc trên dữ liệu lịch sử theo một mô hình khớp lệnh và chi phí. Đây là mô phỏng, không phải giao dịch thật. |
| Overfitting (quá khớp) | Chọn quy tắc quá hợp với dữ liệu đã xem, kể cả nhiễu ngẫu nhiên. Ví dụ thử hàng trăm tham số rồi chỉ báo cáo bộ có lợi nhuận cao nhất. |
| In-sample (trong mẫu) | Phần dữ liệu dùng để thiết kế hoặc chọn tham số. |
| Out-of-sample (ngoài mẫu) | Phần dữ liệu không được dùng để chọn tham số và được giữ lại để đánh giá. |
| Walk-forward | Lặp lại quy trình: tối ưu trên đoạn quá khứ, kiểm tra trên đoạn tiếp theo rồi dịch cửa sổ. Nó giảm rò rỉ dữ liệu nhưng không loại bỏ mọi sai lệch. |
| Bootstrap | Lấy mẫu lại các quan sát để ước lượng phân phối bất định. Khoảng 5–95% cho biết các kết quả của lần lấy mẫu, không phải bảo đảm xác suất cho tương lai. |
| Monte Carlo | Mô phỏng nhiều kịch bản ngẫu nhiên. Trong kiểm định độ vững, đổi thứ tự các giao dịch giúp thấy kết quả có thể xấu hơn ra sao. |
| Deflated Sharpe | Điều chỉnh cách diễn giải Sharpe khi có nhiều lần thử hoặc dữ liệu không thuận lợi, để giảm khả năng gọi nhiễu là lợi thế. |
| Multiple testing | Thử nhiều giả thuyết làm tăng khả năng có một kết quả đẹp do may mắn. Sáu chiến lược được thử không tương đương một phép thử duy nhất. |
| Benjamini–Hochberg (BH) | Thủ tục điều chỉnh nhiều giá trị p nhằm kiểm soát tỷ lệ phát hiện sai kỳ vọng trong một nhóm kết quả. Nó không biến tín hiệu yếu thành tín hiệu tốt. |
| IC (Information Coefficient) | Mức liên hệ giữa giá trị đặc trưng hiện tại và lợi nhuận tương lai. Dự án dùng tương quan hạng Spearman; IC dương nhỏ có thể không có ý nghĩa kinh tế sau chi phí. |
| Spearman | Tương quan giữa thứ hạng hai biến. Nó xét thứ tự hơn là khoảng cách số tuyệt đối. |
| Z-score | Khoảng cách của một giá trị so với trung bình, tính theo đơn vị độ lệch chuẩn. Z-score 2 nghĩa là cao hơn trung bình hai độ lệch chuẩn trong tập tham chiếu. |
| Hồi quy logistic | Mô hình ước lượng xác suất một kết quả thuộc lớp nhị phân, như lợi nhuận tương lai dương hay không. Xác suất ước lượng không phải dự báo chắc chắn. |
| L2 regularization | Hình phạt làm hệ số mô hình nhỏ hơn để hạn chế mô hình quá phức tạp; vẫn cần kiểm tra ngoài mẫu. |
| Purge và embargo | Purge loại các mẫu huấn luyện chồng lấn với giai đoạn kiểm tra; embargo chừa khoảng cách thời gian để hạn chế rò rỉ do nhãn hoặc cửa sổ lợi nhuận chồng nhau. |
| Look-ahead bias | Dùng thông tin chưa tồn tại tại thời điểm ra quyết định. Ví dụ tạo tín hiệu từ giá đóng cửa của nến rồi giả định khớp ở chính giá đóng cửa đó. |

Các khái niệm này xuất hiện trong [chiến lược](05-chien-luoc-giao-dich.md), [kiểm định](06-backtest-va-kiem-dinh.md) và [nghiên cứu alpha](07-nghien-cuu-alpha.md). Khi một kết quả được nêu, hãy hỏi dữ liệu nào chọn tham số, dữ liệu nào đánh giá và chi phí nào đã được tính.

## Hạ tầng phần mềm

| Thuật ngữ | Giải thích ngắn |
| --- | --- |
| API | Giao diện để một chương trình yêu cầu dữ liệu hoặc hành động từ chương trình khác. API riêng tư của dự án không được trình duyệt gọi trực tiếp. |
| BFF | “Backend for Frontend”: máy chủ Next.js trung gian giữa trình duyệt và FastAPI. Nó giữ cookie/token phía máy chủ và chuyển yêu cầu đã kiểm tra. |
| JWT | JSON Web Token, một định dạng token ký số dùng để mang thông tin phiên; token vẫn phải được xác thực và hết hạn. |
| Cookie `HttpOnly` | Cookie mà JavaScript phía trình duyệt không đọc trực tiếp được. Đây là một lớp giảm rủi ro lộ token, không chống mọi tấn công trình duyệt. |
| CSRF | Cross-Site Request Forgery: cách một trang khác dụ trình duyệt đang đăng nhập gửi yêu cầu trái ý muốn. BFF kiểm tra nguồn của yêu cầu ghi. |
| PostgreSQL và TimescaleDB | PostgreSQL là cơ sở dữ liệu quan hệ; TimescaleDB bổ sung tối ưu lưu chuỗi thời gian như nến. |
| Redis | Kho dữ liệu tốc độ cao dùng trong stack cho hàng đợi và sự kiện. Redis không thay cơ sở dữ liệu chính lưu trạng thái lâu dài. |
| ARQ | Hàng đợi tác vụ chạy trên Redis, dùng để worker xử lý backtest/study sau khi API nhận yêu cầu. |
| Redis Streams | Cơ chế sự kiện có lưu trữ và consumer group. Khác Pub/Sub, consumer có thể tiếp tục xử lý sự kiện còn chờ sau khi khởi động lại. |
| Outbox | Bảng sự kiện trong cơ sở dữ liệu; ghi cùng giao dịch với dữ liệu chính rồi mới relay ra Redis để giảm rủi ro mất sự kiện. |
| Worker và cron | Worker chạy tác vụ nền; cron gọi một số tác vụ theo lịch định kỳ. |
| REST và WebSocket | REST là kiểu gọi yêu cầu/phản hồi; WebSocket giữ kết nối lâu dài để nhận cập nhật liên tục từ sàn. |
| SSE | Server-Sent Events: kênh một chiều từ máy chủ đến trình duyệt để báo có thay đổi cần tải lại. |
| RAG | Retrieval-Augmented Generation: tìm các đoạn văn bản liên quan rồi đưa chúng làm ngữ cảnh cho mô hình tạo câu trả lời. |
| Caddy | Máy chủ web/proxy có thể kết thúc HTTPS và chuyển lưu lượng đến ứng dụng bên trong. |
| EC2 | Máy chủ ảo của Amazon Web Services. Trong ADR 004, đây là phương án triển khai được thiết kế chứ không phải dịch vụ đã triển khai. |
| Docker Compose | Công cụ khai báo và chạy nhiều container như API, cơ sở dữ liệu, Redis và web trong cùng một stack. |
| Sandbox, Testnet và Demo | Môi trường thử nghiệm của sàn dùng dữ liệu/tiền test, tách biệt mainnet. Giao dịch ở đó không phải giao dịch Spot bằng tiền thật của người dùng. |
| API key | Cặp thông tin xác thực cho phép chương trình gọi một số chức năng tài khoản sàn. Key giao dịch cần quyền tối thiểu và không nên có quyền rút tiền. |

Các thuật ngữ này được dùng ở [kiến trúc](03-kien-truc.md), [dữ liệu](04-du-lieu-thi-truong.md) và [cài đặt](09-cai-dat-va-chay.md).
