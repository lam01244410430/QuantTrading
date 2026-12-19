# 07. Nghiên cứu alpha

Trong tài chính định lượng, “alpha” thường nói đến tín hiệu có khả năng dự đoán lợi nhuận sau khi tính rủi ro và chi phí. Tên gọi này không khẳng định rằng tín hiệu thật sự tồn tại. Lộ trình hiện tại ghi A1–A6c là đã triển khai; lớp Q7-A bổ sung kiểm soát bằng chứng như fingerprint dữ liệu, ledger đăng ký trước, đóng băng cấu hình và tách holdout. Những kiểm soát đó giúp tránh tự lừa mình, nhưng không tự tạo ra edge.

## A1 — Thư viện đặc trưng và study

**Ý tưởng:** Trước khi biến một chỉ báo thành chiến lược, đo xem nó có liên hệ với lợi nhuận tương lai hay không. A1 tạo study chứ không tạo lệnh.

**Đặc trưng OHLCV** (tính từ giá, cao/thấp, khối lượng) gồm:

- `momentum`: lợi nhuận từ giá đóng cửa hiện tại so với giá đóng cửa cách `p` nến.
- `volatility`: độ lệch chuẩn mẫu của log-return trong cửa sổ `p`.
- `vol_adj_momentum`: momentum chia volatility.
- `ma_gap`: giá hiện tại so với SMA.
- `rsi`: RSI kiểu Wilder.
- `range_position`: vị trí giá đóng hiện tại trong biên thấp-cao của cửa sổ.
- `volume_ratio`: volume hiện tại so với volume trung bình trước đó.
- `atr_share`: true range trung bình chia giá đóng cửa.

Giá trị tại nến `t` chỉ sử dụng dữ liệu đến `t`. Mục tiêu lợi nhuận bắt đầu ở giá mở cửa tiếp theo và kết thúc ở giá mở cửa sau số nến horizon đã chọn, tránh dùng giá chưa tồn tại tại thời điểm tín hiệu.

Study chia phần đầu thành trong mẫu và phần sau thành ngoài mẫu; tỷ lệ mặc định là 70% và giới hạn là 50–90%. Nó tính IC theo chuỗi thời gian hoặc mặt cắt ngang giữa các coin, độ trễ IC theo horizon, thống kê trên mẫu không chồng lấn và chênh lệch lợi nhuận giữa nhóm feature cao/thấp. Kết quả feature không trừ phí, do vậy IC tốt vẫn cần backtest có chi phí.

Nhiều phép thử có thể cho ra kết quả đẹp do ngẫu nhiên. A1 áp dụng Benjamini–Hochberg trên p-value trong mẫu. Một dòng `confirmed` cần q-value trong mẫu không quá 0,10 và IC ngoài mẫu cùng dấu, có p-value một phía không quá 0,05. `in_sample_only` nghĩa là chỉ có tín hiệu trong mẫu; `none` là chưa đạt tiêu chí. Đây là quy tắc của study, không phải giấy chứng nhận lợi nhuận.

## A2 — Luân chuyển chéo giữa các đồng

**Ý tưởng:** Mỗi kỳ xếp hạng nhiều đồng theo một feature và giữ nhóm đứng đầu, thay vì chọn một cặp cố định.

Hệ thống căn thời gian của các chuỗi, chọn top-k, giữ vị thế long-only và có thể cân bằng đều hoặc theo nghịch đảo biến động. Có thể đặt bộ lọc feature dương và bộ lọc chế độ xu hướng BTC. Tần suất tái cân bằng tính theo số nến. Walk-forward của rotation chọn tham số trong mẫu rồi kiểm tra ở đoạn sau.

Một lần chạy rotation walk-forward phù hợp có thể được liên kết với bot rotation trên paper hoặc testnet/sandbox. Venue live/mainnet vẫn bị từ chối cho rotation. Từ ADR 038, runtime paper/testnet không chỉ mua mã mới và bán mã rời nhóm; nó so sánh giá trị hiện tại với target notional để tăng, giảm một phần, vào mới hoặc thoát hẳn. Khi gate VaR/CVaR/stress không hợp lệ hoặc chạm giới hạn, runtime chỉ được giảm vị thế, không được tăng exposure. Các chẩn đoán allocation/risk hiển thị trong API là `operational_observation`: chúng giúp vận hành minh bạch, không phải giấy phép research hay bằng chứng alpha.

## A3 — Điểm đa yếu tố

**Ý tưởng:** Chuẩn hóa một số feature thành z-score rồi kết hợp thành điểm tổng hợp, để một biến đơn lẻ không quyết định toàn bộ thứ hạng.

Mỗi feature có hướng “cao tốt” hoặc “thấp tốt”. Có thể dùng trọng số đều hoặc trọng số IC có ràng buộc dấu. Khi walk-forward, IC và trọng số được ước lượng trên cửa sổ huấn luyện rồi giữ cố định trong cửa sổ kiểm tra. Điểm có thể dùng làm chiến lược ngưỡng một coin hoặc làm feature xếp hạng rotation. Một run composite một coin phù hợp có thể đóng băng thành bot paper; composite vẫn nằm ngoài exchange/live. Composite factor rotation chưa được nhận làm runtime rotation bot.

## A4 — Mô hình logistic

**Ý tưởng:** Ước lượng xác suất lợi nhuận tương lai dương từ các feature A1, thay vì cộng điểm thủ công.

Mô hình logistic dùng regularization L2 và ngưỡng xác suất vào/ra. Huấn luyện nằm bên trong walk-forward. Purge loại quan sát huấn luyện có nhãn chồng lên giai đoạn kiểm tra; embargo chừa khoảng bằng horizon để giảm rò rỉ nhãn. Các cấu hình đã thử được tính vào điều chỉnh deflated Sharpe. Mô hình là tín hiệu long-only và lệnh mô phỏng vẫn ở giá mở cửa kế tiếp. Logistic không được nhận làm bot research link.

## A5 — Dữ liệu phi giá

**Ý tưởng:** Kiểm tra xem dữ liệu giao dịch chủ động và funding có thêm thông tin ngoài OHLCV hay không.

A5 lấy taker-buy volume từ nến Binance và lịch sử funding của hợp đồng USD-M. Hai feature mới là `taker_buy_ratio` và `funding_rate`, được thêm vào study A1 và các đường nghiên cứu A2–A4. Backfill có thể tiếp tục sau gián đoạn và kiểm tra khoảng trống; dữ liệu được căn thời gian theo lúc nó có thể quan sát. Plain strategy backtest, `SYNTH` và các bot rule-based truyền thống không dùng hai feature này. Bot composite paper có thể dùng funding khi feature đó nằm trong cấu hình đã đóng băng; rotation runtime hiện vẫn từ chối composite, funding và taker-buy làm feature điều khiển bot.

Open interest bị loại khỏi A5 vì lịch sử khả dụng chưa đáp ứng yêu cầu dữ liệu bền vững.

## A6 — Bot paper và monitor decay

A6a đưa một composite score đã đóng băng từ run walk-forward phù hợp vào bot paper. A6b/A6c thêm monitor chỉ-đọc cho bot đơn và rotation: monitor replay trên nến đã đóng, so sánh Sharpe/IC/decision parity với research và có thể cảnh báo decay qua Telegram. Monitor không đặt, sửa hay hủy lệnh.

Với rotation sau ADR 038, parity chân spot dùng shadow runtime có ngân sách cố định và phụ thuộc fill đã quan sát; nó khác với shadow research có compounding. Các lần cắt giảm vì risk (`rotation_risk`) được tính là risk exit, không phải tín hiệu alpha. Vì vậy “bot đang lãi” và “tín hiệu còn alpha” là hai câu hỏi khác nhau.

## Q7-A — Kiểm soát nhiều phép thử và holdout

Q7-A thêm bốn lớp kỷ luật:

1. Snapshot canonical có fingerprint v2 để biết chính xác dữ liệu nào được dùng.
2. Factor panel đo IC/ICIR với Newey–West/HAC và hiệu chỉnh BH/Holm thay vì chỉ nhìn IC đẹp.
3. Artifact đăng ký trước và ledger hash-chain ghi nhận số lần thử N; retry cùng cấu hình không được tạo trial mới, còn cấu hình khác không được giấu.
4. Rotation freeze/evaluate tách nhau: cấu hình được đóng băng trước, holdout chỉ chạy một lần sau khi chủ sở hữu nói rõ `mở holdout`.

Các lớp này chưa chạy batch thật và chưa mở H1/H2/H3. Chúng là hạ tầng chống cherry-picking, không phải kết quả nghiên cứu mới.

## Forward validation cho J1/R2b

ADR 039 đăng ký cách đọc các bot paper J1/R2b hiện có. Trước khi runtime ADR 038 được deploy, dữ liệu bot cũ chỉ là lịch sử vận hành exploratory. Sau runtime mới, evidence phải tách alpha/comparator khỏi beta thị trường, phí spot, funding hedge, execution noise, risk exit và số quan sát. Ngưỡng tối thiểu là 30 ngày UTC liên tục và 8 cơ hội quyết định cho sàng lọc vận hành; đánh giá alpha-support cần 12 cơ hội quyết định, còn phân tích chi phí/execution cần 10 leg khớp. Horizon tối đa 120 ngày; thiếu mẫu thì kết luận là `insufficient_evidence`, không phải “đậu” vì lợi nhuận nhỏ ngắn hạn.

## Kết quả được ghi nhận

`docs/roadmap-alpha.md` ghi phép kiểm tra SMA cross trên BTCUSDT khung ngày giai đoạn 2021–2026 với Sharpe ngoài mẫu 0,33, khoảng phân vị 5–95% từ −0,37 đến 1,10 và xác suất deflated-Sharpe 39,8% sau sáu lần thử. Vì khoảng chứa số âm và xác suất này không mạnh, phép kiểm tra đó không chứng minh được edge.

Vòng 6 trong [kết quả deflated-Sharpe](../research-deflated-sharpe-results-round6.md) cho thấy cấu hình J1 có Sharpe ngoài mẫu 1,0427, hiệu quả 0,7799, 10/15 fold có lãi và deflated-Sharpe 71,37% ở N=66. Đây là ứng viên tốt nhất vòng đó, nhưng holdout vẫn −9,59%, mẫu forward còn ít và chi phí/funding/execution chưa được tách đủ dài. Vì vậy J1 vẫn chỉ là **ứng viên cần forward validation**, không phải lợi thế đã được chứng minh.

Nghiên cứu alpha là quy trình tạo giả thuyết và loại bỏ tín hiệu yếu, không phải công cụ bảo đảm rằng kết quả tốt hơn sẽ xuất hiện.
