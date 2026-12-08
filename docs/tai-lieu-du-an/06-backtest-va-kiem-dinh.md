# 06. Backtest và kiểm định

Đây là chương cốt lõi của đề tài. [Backtest](02-kien-thuc-nen.md#nghiên-cứu-và-kiểm-định) trả lời câu hỏi “quy tắc này sẽ tạo kết quả gì nếu được áp dụng lên chuỗi dữ liệu đã chọn theo mô hình khớp lệnh đã khai báo?”. Nó không trả lời chắc chắn “quy tắc này sẽ kiếm tiền trong tương lai”.

## Hai bộ mô phỏng khác nhau

### Bộ ngoại tuyến `quanttrading/`

Engine ngoại tuyến không gọi mạng, không cần tài khoản sàn và dùng Python chuẩn. Hợp đồng CSV có phiên bản là `ohlc-signal/v2`, với đúng thứ tự cột:

```text
timestamp,symbol,open,high,low,close,volume,signal
```

`timestamp` là UTC ISO-8601; `signal` là vị thế mục tiêu nhị phân: `0` không giữ, `1` giữ. Engine đọc tín hiệu của nến trước rồi thực hiện thay đổi ở giá mở cửa nến kế tiếp. Số đơn vị vị thế là tham số riêng; phí được trừ trên giá trị giao dịch. Báo cáo lưu thông tin đầu vào và SHA-256 để nhận diện đúng tệp đã chạy.

Ví dụ `make demo` trong README dùng fixture tổng hợp `SYNTH`. Kết quả minh họa có hai lần khớp, tổng phí 10,23 và vốn cuối 10.199,77. Các số này kiểm tra quy trình tính toán và báo cáo; chúng không phải lợi nhuận từ Binance hay bằng chứng chiến lược có edge.

### Backtest coin trên dashboard

`backend/coin_backtest.py` dùng nến Spot công khai đã đóng. Nó áp dụng quy tắc chiến lược, phí và slippage tùy chọn. Nếu không chọn khoảng ngày, worker dùng đoạn gần nhất không có lỗ hổng, tối đa 1.000 nến. Với khoảng ngày rõ ràng, giới hạn yêu cầu hiện tại là 10.000 nến. `SYNTH` là đường dữ liệu tổng hợp riêng, không phải lịch sử coin.

Mỗi lần chạy đánh dấu vốn theo giá đóng cửa trong đường vốn; nếu vị thế vẫn mở cuối mẫu thì giá trị đó còn ảnh hưởng đến equity. Vì vậy “không có lệnh bán cuối” không có nghĩa là vị thế biến mất. Hãy xem cả vốn cuối, fills và trạng thái vị thế.

## Mô hình thực thi

### Backtest theo nến

Tín hiệu được tính ở nến đã đóng. Lệnh mô phỏng khớp ở giá mở cửa nến tiếp theo. Mô hình coin backtest không có sổ lệnh lịch sử; slippage tùy chọn là số điểm cơ bản cố định. Request mặc định có phí 0,001 (0,1%), slippage 0 bps và phân bổ 100%. Zero slippage có thể lạc quan nếu thị trường biến động hoặc thanh khoản thấp.

### Lệnh paper theo sổ lệnh

Theo ADR 010, paper dùng snapshot độ sâu sổ lệnh công khai:

- Lệnh marketable đi qua các mức giá hiện có và chịu phí taker.
- Một lượt chỉ dùng tối đa 25% khối lượng hiển thị ở mỗi mức giá, vì lệnh paper không tiêu thụ thanh khoản thật.
- Lệnh MARKET bị từ chối nếu không khớp đủ toàn bộ; hệ thống không giả vờ rằng lệnh đã khớp đủ khi depth không đủ.
- Lệnh LIMIT đang chờ được khớp tại giá giới hạn với phí maker chỉ khi giá đối ứng giao dịch vượt nghiêm ngặt qua mức đó. Chạm đúng mức chưa đủ.
- STOP_LIMIT kích hoạt theo giá gần nhất; sau khi kích hoạt, lệnh giới hạn vẫn có thể chưa khớp.

Paper và backtest dùng chung phần tính phí/giá nhưng không dùng cùng nguồn thực thi. Backtest theo nến không mô phỏng độ sâu lịch sử; paper phụ thuộc snapshot sổ lệnh tại lúc chạy.

## Thước đo kết quả

`quanttrading/metrics.py` tính lợi nhuận từng bước, Sharpe và Sortino thường niên hóa, cùng tỷ lệ thắng các round trip đã đóng sau phí. Sharpe dùng độ lệch chuẩn mẫu của lợi nhuận từng kỳ; Sortino dùng độ lệch downside so với mục tiêu 0.

`backend/metrics.py` tính:

- **Return:** phần trăm thay đổi vốn đầu đến vốn cuối.
- **Maximum drawdown:** mức rơi lớn nhất từ đỉnh equity trước đó.
- **Sharpe/Sortino:** điều chỉnh theo số nến trong một năm của khung thời gian.
- **Round trips và win rate:** đếm chu kỳ BUY/SELL đã đóng và tỷ lệ có lãi sau phí; vị thế mở chưa tạo round trip hoàn chỉnh.
- **Exposure:** tỷ lệ điểm trên đường vốn có vị thế.
- **Buy-and-hold return:** thay đổi giá từ nến đầu tới nến cuối để làm mốc so sánh.

Không có một thước đo nào đủ để kết luận chiến lược tốt. Một win rate cao có thể đi kèm vài khoản lỗ rất lớn; một Sharpe tốt có thể đến từ mẫu quá ngắn hoặc nhiều lần thử.

## Backtest danh mục (ADR 019)

Portfolio backtest chạy cùng một chiến lược trên nhiều cặp, dùng một số dư tiền chung và căn tất cả chuỗi vào các mốc nến có mặt ở mọi cặp. Trọng số là `equal` hoặc `inverse_volatility` dựa trên ATR. Có thể tái cân bằng các vị thế đang giữ sau mỗi số nến đã chọn; lệnh tái cân bằng cũng chịu phí.

Danh mục này không chạy walk-forward cùng lúc, không áp dụng cho `SYNTH` hoặc consensus, và không được bot sử dụng. Đây là mô phỏng quản lý vốn trên dữ liệu lịch sử, không phải danh mục đang được giao dịch.

## Walk-forward (ADR 014)

Walk-forward chia lịch sử thành các cửa sổ cuốn. Ở mỗi cửa sổ, hệ thống chọn tổ hợp tham số tốt nhất trên `train_bars`, rồi mô phỏng trên `test_bars` kế tiếp. Sau đó cửa sổ dịch đi một đoạn kiểm tra. Các thông số mặc định là 300 nến huấn luyện, 100 nến kiểm tra và mục tiêu Sharpe; mục tiêu cũng có thể là return. Giới hạn schema là 50–900 nến huấn luyện, 10–500 nến kiểm tra, tối đa bốn tham số trong grid và tối đa 20 giá trị cho mỗi tham số.

Với yêu cầu không chọn ngày, walk-forward dùng tối đa 1.000 nến mới nhất; nếu có ngày bắt đầu/kết thúc, giới hạn dữ liệu chung là 10.000 nến. Tổng nến huấn luyện và kiểm tra phải nằm trong dữ liệu được tải. Grid bị giới hạn theo ngân sách mô phỏng 250.000 để giữ tác vụ trong thời gian chạy cho phép.

Tham số chỉ được chọn từ đoạn huấn luyện. Báo cáo ghép kết quả kiểm tra của các fold thành mô phỏng ngoài mẫu; vị thế và phí được tiếp nối qua các ranh giới fold. Báo cáo cũng hiển thị từng fold, Sharpe trong/ngoài mẫu, hiệu suất là tỷ lệ Sharpe ngoài/trong mẫu, số fold có lãi và fills.

Quy tắc verdict trong `backend/walk_forward.py`:

- `bad` nếu Sharpe ngoài mẫu không dương.
- `good` nếu Sharpe ngoài mẫu dương, efficiency ít nhất 0,5 và hơn một nửa số fold có lãi.
- `weak` cho kết quả còn lại có Sharpe ngoài mẫu dương.

`good` là bộ lọc định lượng trên báo cáo quá khứ, không phải chứng nhận lợi nhuận tương lai. Walk-forward dùng riêng cho coin; kết quả không giống một backtest phẳng trên cùng toàn bộ mẫu.

## Kiểm tra độ vững thống kê (ADR 017)

Độ vững thống kê đánh giá độ bất định của kết quả đã có, không thay đổi fills:

- Circular block bootstrap lấy 500 mẫu lợi nhuận theo khối, với seed cố định; báo cáo khoảng phân vị 5–95 cho Sharpe thường niên hóa và lợi nhuận. Độ vững không chạy nếu có dưới 30 lợi nhuận hoặc chuỗi phẳng.
- Monte Carlo xáo trộn thứ tự round trip 500 lần, rồi đo drawdown để xem trình tự xấu có thể làm vốn sụt sâu thế nào.
- Deflated Sharpe ước lượng xác suất Sharpe thật vượt mức tốt nhất có thể xuất hiện do nhiều lần thử. Số lần thử và biến thiên giữa các thử nghiệm được đưa vào phép tính.

Các phép lấy mẫu này phụ thuộc dữ liệu và giả định. Khoảng tin cậy rộng hoặc xác suất deflated Sharpe thấp là lý do để thận trọng, không phải phép chứng minh chiến lược chắc chắn thất bại.

## Cổng nghiên cứu trước bot exchange/live (ADR 020)

Venue `exchange` (Testnet/Demo) và `live` (mainnet) chỉ nhận bot có walk-forward tương ứng và được duyệt. Lần chạy phải thuộc cùng người dùng, cùng symbol, khung, chiến lược và `risk_pct`; tham số bot phải bằng tham số được chọn ở fold kiểm tra cuối. Dữ liệu thiếu làm nghiên cứu không đạt cổng.

Ngoài verdict `good`, cần đồng thời có ít nhất 4 fold, tổng cộng ít nhất 10 fills ngoài mẫu, phí nghiên cứu từ 0,001 trở lên, slippage từ 5 bps trở lên, và cả lần chạy lẫn fold kiểm tra cuối không quá 30 ngày. Cổng kiểm tra lúc tạo bot và lúc bắt đầu chạy. Consensus không hỗ trợ walk-forward nên exchange/live bị từ chối với `research_required`.

```mermaid
flowchart LR
    Idea["Ý tưởng"] --> Backtest["Backtest có chi phí"]
    Backtest --> WF["Walk-forward"]
    WF --> Robust["Độ vững thống kê"]
    Robust -.-> Paper["Bot paper (không bắt buộc cổng)"]
    Robust --> Gate["Cổng nghiên cứu (ADR 020)"]
    Gate --> Sandbox["Bot sandbox"]
    Gate --> Review["Chủ sở hữu phê duyệt"]
    Review --> Live["Mainnet: tiền thật"]
```

Bot paper là nhánh mô phỏng tùy chọn, không cần qua cổng ADR 020. Bot sandbox cần nghiên cứu qua cổng; mainnet cần cả cổng nghiên cứu lẫn phê duyệt của chủ sở hữu. Không có bước nào tự động chuyển chiến lược sang mainnet hoặc thay thế quyết định của chủ tài khoản. Cảnh báo rủi ro đầy đủ ở [chương 08](08-giao-dich-va-an-toan.md).
