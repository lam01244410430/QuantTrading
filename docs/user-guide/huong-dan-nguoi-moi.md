# Hướng dẫn dùng QuantTrading cho người mới tập trade

Để tìm hiểu mục tiêu, kiến trúc và cách kiểm định của dự án, xem [Tài liệu dự án QuantTrading](../tai-lieu-du-an/README.md).

Tài liệu này đi qua dashboard QuantTrading **từ trên cùng xuống dưới cùng**, theo đúng thứ tự trên màn hình, và giải thích bằng lời đơn giản cách dùng từng phần, kể cả các bot giao dịch. Mọi chi tiết đã được đối chiếu với mã nguồn trong `web/` và `backend/` theo các hợp đồng hiện hành tới ADR 039.

> [!CAUTION]
> **"Live" / "mainnet" / "tiền thật" = TIỀN THẬT CỦA BẠN.**
> Bản đang chạy tại <https://quanttradedemo.duckdns.org> có ô **Sàn (tiền thật)** nối với tài khoản **Binance mainnet** bằng API key thật của chủ hệ thống. Một lệnh đã khớp ở đó **không thể hoàn tác**.
> Người mới: chỉ tập với **Lệnh Spot (paper)**, **bot "Tài khoản paper"** và **Backtest**. Đừng bấm **Đặt lệnh TIỀN THẬT**, đừng chọn **Binance mainnet (tiền thật)** khi tạo bot, đừng lưu API key, đừng bấm các nút dừng khẩn cấp trên production nếu bạn không phải chủ hệ thống.

Các ảnh trong tài liệu được chụp từ một bản chạy local bằng Docker Compose ở chế độ **paper** (tiền ảo), trừ ảnh 24 và 26 chụp từ production ở chế độ chỉ xem. Ở ảnh 24, số dư, lịch sử lệnh và đuôi API key đã được làm mờ. Số trên ảnh đỏ (①, ②…) khớp với danh sách giải thích ngay bên dưới ảnh.

## Mục lục

1. [Từ điển nhanh cho người mới](#1-từ-điển-nhanh-cho-người-mới)
2. [Đăng nhập](#2-đăng-nhập)
3. [Bố cục màn hình Giao dịch](#3-bố-cục-màn-hình-giao-dịch)
4. [Thanh trên cùng: menu, ngôn ngữ, đăng xuất](#4-thanh-trên-cùng-menu-ngôn-ngữ-đăng-xuất)
5. [Thanh giá (ticker)](#5-thanh-giá-ticker)
6. [Sổ lệnh (order book)](#6-sổ-lệnh-order-book)
7. [Biểu đồ nến và chỉ báo](#7-biểu-đồ-nến-và-chỉ-báo)
8. [Thị trường: chọn đồng coin](#8-thị-trường-chọn-đồng-coin)
9. [Lệnh Spot: Market, Limit, Stop-Limit](#9-lệnh-spot-market-limit-stop-limit)
10. [Giao dịch gần nhất](#10-giao-dịch-gần-nhất)
11. [Bảng lệnh và tài sản](#11-bảng-lệnh-và-tài-sản)
12. [Bot giao dịch](#12-bot-giao-dịch)
13. [Rủi ro và dừng khẩn cấp (paper)](#13-rủi-ro-và-dừng-khẩn-cấp-paper)
14. [Ô Sàn: sàn thử nghiệm hoặc tiền thật](#14-ô-sàn-sàn-thử-nghiệm-hoặc-tiền-thật)
15. [Tình trạng luồng dữ liệu thị trường](#15-tình-trạng-luồng-dữ-liệu-thị-trường)
16. [Màn hình Backtest](#16-màn-hình-backtest)
17. [Màn hình Kiến thức (RAG)](#17-màn-hình-kiến-thức-rag)
18. [Lộ trình tập luyện gợi ý](#18-lộ-trình-tập-luyện-gợi-ý)
19. [Câu hỏi thường gặp](#19-câu-hỏi-thường-gặp)

---

## 1. Từ điển nhanh cho người mới

| Thuật ngữ | Nghĩa đơn giản |
| --- | --- |
| **Spot** | Mua bán coin thật sự (bạn sở hữu coin), không vay, không đòn bẩy. Mua 0,01 BTC thì bạn có 0,01 BTC. QuantTrading chỉ có spot. |
| **USDT** | Một "đồng đô la số" có giá xấp xỉ 1 USD. Mọi cặp ở đây đều tính bằng USDT, ví dụ **BTCUSDT** = giá 1 BTC bằng bao nhiêu USDT. |
| **Cặp giao dịch** | Hai đồng đổi cho nhau. Với BTCUSDT: BTC là tài sản bạn mua/bán, USDT là tiền bạn trả/nhận. |
| **Lệnh Market** | "Mua/bán ngay với giá đang có". Khớp gần như ngay, nhưng giá khớp có thể xấu hơn giá bạn nhìn thấy một chút (trượt giá). |
| **Lệnh Limit** | "Chỉ mua khi giá ≤ X" hoặc "chỉ bán khi giá ≥ X". Có thể phải chờ, có thể không bao giờ khớp. |
| **Lệnh Stop-Limit** | Lệnh "ngủ" cho đến khi giá chạm **giá kích hoạt**, rồi mới đặt một lệnh Limit ở **giá** bạn ghi. Hay dùng để cắt lỗ hoặc mua khi giá vượt một mốc. |
| **Phí (fee)** | Tiền sàn thu mỗi lần khớp. Paper ở đây tính **0,1%** giá trị lệnh, trả bằng USDT. Mua 100 USDT thì mất khoảng 0,10 USDT phí. |
| **PnL** | Profit and Loss = lãi/lỗ. Số xanh là lãi, số đỏ là lỗ. **PnL ròng** là sau khi trừ phí. |
| **Tài sản ròng (equity)** | Tổng giá trị tài khoản quy ra USDT = USDT + giá trị coin đang giữ theo giá hiện tại. |
| **Vị thế (position)** | Số coin bạn đang nắm giữ. "Mở vị thế" = mua vào, "đóng vị thế" = bán ra hết. |
| **Cắt lỗ (stop loss)** | Quy tắc bán ra khi giá giảm tới một mức đã định để lỗ không lớn thêm. |
| **Sụt giảm tối đa (drawdown)** | Mức giảm lớn nhất của tài sản từ một đỉnh xuống đáy sau đó. Ví dụ từ 10.000 xuống 9.000 là drawdown 10%. Càng nhỏ càng "dễ ngủ". |
| **Sharpe** | Điểm "lợi nhuận so với độ dao động". Dương và càng cao càng tốt; quanh 0 hoặc âm nghĩa là chiến lược không tốt hơn may rủi. **Sortino** giống Sharpe nhưng chỉ tính dao động đi xuống. |
| **Tỷ lệ thắng** | Phần trăm số lần mua-bán có lãi. Thắng nhiều lần nhỏ nhưng thua một lần lớn vẫn có thể lỗ tổng. |
| **Backtest** | Chạy thử một chiến lược trên dữ liệu giá **quá khứ** để xem nó sẽ lời/lỗ thế nào. Quá khứ tốt không đảm bảo tương lai tốt. |
| **Nến (candle)** | Một ô trên biểu đồ tóm tắt giá trong một khoảng thời gian: giá mở, cao nhất, thấp nhất, đóng. Nến xanh: đóng cao hơn mở; nến đỏ: đóng thấp hơn mở. **Khung thời gian** 15m nghĩa là mỗi nến là 15 phút. |
| **MA / SMA** | Đường trung bình giá của N nến gần nhất, giúp nhìn xu hướng. MA(25) = trung bình 25 nến. |
| **RSI** | Chỉ số 0–100 đo giá tăng/giảm "quá đà". Dưới 30 thường gọi là **quá bán**, trên 70 là **quá mua**. |
| **Paper trading** | Giao dịch bằng **tiền ảo** với giá thật. Không mất tiền thật. Tài khoản paper bắt đầu với **10.000 USDT**. |
| **Sandbox / Demo / Testnet** | Tài khoản thử nghiệm do Binance cấp, tiền cũng là tiền thử nghiệm. |
| **Mainnet / live / tiền thật** | Tài khoản Binance thật. Lời lỗ là tiền thật. |
| **bps** | Basis point = 0,01%. 250 bps = 2,5%. |

---

## 2. Đăng nhập

![Màn hình đăng nhập](assets/01-dang-nhap.png)

1. **Chọn ngôn ngữ** (English, Tiếng Việt, 中文). Lựa chọn được nhớ bằng cookie, áp dụng cho cả trang sau khi đăng nhập.
2. **Tên đăng nhập** do người vận hành cấp (không có chức năng tự đăng ký).
3. **Mật khẩu**.
4. **Đăng nhập**. Nếu nhập sai quá nhiều lần, trang báo phải chờ một số giây rồi mới thử lại.
5. Dòng chú thích cuối trang: backtest và paper trading dùng tiền ảo; biểu đồ dùng TradingView Lightweight Charts.

Phiên đăng nhập được máy chủ kiểm tra. Hết phiên thì trang tự quay về màn hình này.

---

## 3. Bố cục màn hình Giao dịch

Sau khi đăng nhập, bạn ở màn hình **Giao dịch**. Ảnh dưới là toàn bộ trang, từ trên xuống dưới:

![Toàn bộ màn hình Giao dịch](assets/02-tong-quan-giao-dich.png)

1. Thanh trên cùng (mục 4)
2. Thanh giá của cặp đang chọn (mục 5)
3. Sổ lệnh (mục 6)
4. Biểu đồ nến (mục 7)
5. Danh sách thị trường (mục 8)
6. Ô đặt lệnh Spot paper (mục 9)
7. Giao dịch gần nhất trên Binance (mục 10)
8. Bảng lệnh, tài sản, bot và rủi ro (mục 11–13)
9. Ô Sàn (mục 14): trên production đây là **tiền thật**
10. Tình trạng luồng dữ liệu (mục 15)

Trên màn hình hẹp (điện thoại), các ô xếp thành một cột theo cùng thứ tự.

---

## 4. Thanh trên cùng: menu, ngôn ngữ, đăng xuất

![Thanh trên cùng](assets/03-thanh-tren-cung.png)

1. **QuantTrading**: tên ứng dụng.
2. **Menu**: **Giao dịch** (bàn giao dịch, bot, sàn), **Backtest** (thử chiến lược trên dữ liệu cũ), **Signal research** (đo quan hệ giữa feature và lợi nhuận tương lai), **Kiến thức** (hỏi đáp có trích dẫn). Liên kết **Huấn luyện** mở trang `/training` chỉ đọc trạng thái sandbox. Màn hình đang mở có gạch chân vàng.
3. Nhãn **PAPER TRADING**: nhắc rằng bàn giao dịch chính dùng tiền ảo. Nhãn này luôn hiện, kể cả khi ô Sàn bên dưới đang ở chế độ tiền thật; hãy luôn nhìn nhãn riêng của ô Sàn (mục 14).
4. Phiên bản hợp đồng dữ liệu backtest (`ohlc-signal/v2.1.1`), dành cho kỹ thuật.
5. Tên người đang đăng nhập.
6. **Chọn ngôn ngữ**: đổi ngay toàn bộ giao diện.
7. **Đăng xuất**.

---

## 5. Thanh giá (ticker)

![Thanh giá](assets/04-ticker.png)

1. **Spot · BTCUSDT**: cặp đang chọn. Đổi cặp ở ô Thị trường (mục 8).
2. **Giá hiện tại** (USDT). Màu xanh khi giá 24h tăng, đỏ khi giảm.
3. **Thay đổi 24h**: chênh lệch so với 24 giờ trước, bằng USDT và %.
4. **Cao nhất / thấp nhất 24h**.
5. **Khối lượng 24h** (tính bằng coin) và **Giá trị giao dịch** (tính bằng USDT, K = nghìn, M = triệu, B = tỷ).

Thanh giá tự làm mới mỗi 5 giây, lấy từ dữ liệu công khai của Binance Spot.

---

## 6. Sổ lệnh (order book)

![Sổ lệnh](assets/05-so-lenh.png)

1. Ba cột: **Giá (USDT)**, **Số lượng** coin, **Tổng (USDT)** = giá × số lượng.
2. **Phía bán (đỏ)**: những người đang chờ bán. Giá thấp nhất ở sát giữa.
3. **Giá gần nhất** ở giữa.
4. **Phía mua (xanh)**: những người đang chờ mua. Giá cao nhất ở sát giữa.

Thanh màu sau mỗi dòng cho biết lượng tiền ở mức giá đó lớn hay nhỏ. Khoảng cách giữa giá bán thấp nhất và giá mua cao nhất gọi là **spread**. Lệnh Market mua sẽ "ăn" dần phía bán từ giá thấp lên, nên lệnh càng to thì giá trung bình càng xấu. Sổ lệnh là của Binance thật, làm mới mỗi 2 giây; lệnh paper của bạn **không** xuất hiện ở đây.

---

## 7. Biểu đồ nến và chỉ báo

![Biểu đồ nến](assets/06-bieu-do.png)

1. **Khung thời gian**: 1m, 15m, 1h, 4h, 1D, 1W. Mặc định 15m. Nến đang mở cập nhật mỗi 30 giây (mỗi 10 giây với 1m).
2. **Đường trung bình**: MA(7) vàng, MA(25) tím, MA(99) đen, kèm điểm **BUY/SELL** gần nhất của lệnh paper bạn đã khớp.
3. **Phân tích độ lệch MA** (bật/tắt), với hai ô **Vào lệnh: % dưới MA** (mặc định 5) và **Cắt lỗ: % dưới MA** (mặc định 10). Đây chính là quy tắc của chiến lược "Độ lệch MA" (mục 12.3) vẽ lên biểu đồ.
4. Kết quả phân tích: xu hướng của MA(25) (tăng / giảm / đi ngang), giá đang cách MA(25) bao nhiêu %, quy tắc đang **chờ điểm vào** hay **đang giữ vị thế**, các mức **Vào / chốt / cắt lỗ**, và các điểm **VÀO** (xanh), **RA chốt** (vàng), **RA cắt lỗ** (đỏ) gần nhất.
5. **Nến giá**. Đường chấm xanh lá là mức "vào lệnh", đường chấm đỏ là mức "cắt lỗ" của phân tích. Mũi tên xanh/đỏ là lệnh paper của bạn.
6. **Khối lượng** từng nến.
7. **Thang giá** và nhãn giá hiện tại.

Lưu ý trên trang: tín hiệu chỉ tính trên **nến đã đóng** và là quy tắc máy móc, **không phải dự báo**.

---

## 8. Thị trường: chọn đồng coin

![Danh sách thị trường](assets/07-thi-truong.png)

1. **Tìm kiếm** theo tên cặp.
2. Cột **Cặp**, **Giá**, **24h %**.
3. Danh sách 10 cặp được hỗ trợ: BTC, ETH, BNB, SOL, XRP, DOGE, ADA, TRX, LINK, AVAX (đều với USDT). Bấm vào một dòng để đổi cặp cho thanh giá, sổ lệnh, biểu đồ và ô đặt lệnh.

---

## 9. Lệnh Spot: Market, Limit, Stop-Limit

Ô **Lệnh Spot** đặt lệnh **paper** (tiền ảo). Dòng mô tả: "Khớp lệnh paper theo giá đóng cửa Binance · phí 0.1% tính bằng USDT". Cột trái là **Mua**, cột phải là **Bán**.

### 9.1 Market

![Lệnh Market](assets/08-lenh-market.png)

1. Ba loại lệnh: **Limit**, **Market**, **Stop-Limit**. Ô vàng là loại đang chọn.
2. **Số lượng** coin muốn mua (ví dụ 0.003 BTC).
3. **Thanh trượt 0–100%**: điền nhanh theo phần trăm số dư khả dụng (25%, 50%…).
4. **Khả dụng** (USDT có thể dùng để mua, hoặc coin có thể bán), **Tổng** ước tính và **Phí ước tính** (0,1%). Dấu ≈ vì giá Market chỉ biết chính xác khi khớp.
5. **Mua BTC** (xanh).
6. Cột **Bán** giống hệt, nút **Bán BTC** (đỏ). Khả dụng ở cột bán là số coin bạn đang có.

Khớp paper dùng sổ lệnh Binance tại thời điểm đó, nên lệnh Market to có thể khớp một phần hoặc bị báo "Sổ lệnh không đủ sâu". Lệnh phải có giá trị **từ 5 USDT** trở lên.

### 9.2 Limit

![Lệnh Limit](assets/09-lenh-limit.png)

1. Chọn **Limit**.
2. **Giá (USDT)**: giá bạn chấp nhận. Mua Limit ở 50.000 nghĩa là chỉ mua khi giá xuống ≤ 50.000.
3. **Số lượng**.
4. **Tổng** và **Phí ước tính** tính chính xác theo giá bạn ghi.
5. **Mua BTC**. Nếu chưa khớp, lệnh nằm ở tab **Lệnh mở** và số USDT tương ứng bị **khóa** (mục 11).
6. **Bán BTC** với giá Limit: chỉ bán khi giá lên ≥ giá ghi.

### 9.3 Stop-Limit

![Lệnh Stop-Limit](assets/10-lenh-stop-limit.png)

1. Chọn **Stop-Limit**.
2. **Giá kích hoạt (USDT)**: mốc "đánh thức" lệnh. Lệnh **mua** được kích hoạt khi giá **≥** mốc; lệnh **bán** khi giá **≤** mốc.
3. **Giá (USDT)**: giá Limit sẽ được đặt sau khi kích hoạt.
4. **Số lượng**.
5. **Tổng** và **Phí ước tính**.
6. **Mua BTC** / **Bán BTC**.

Ví dụ cắt lỗ: bạn đang có 0,002 BTC mua ở 54.000. Đặt **Bán** Stop-Limit với giá kích hoạt 48.000 và giá 47.900. Nếu BTC rơi xuống 48.000, hệ thống đặt lệnh bán Limit ở 47.900. Nếu giá rơi quá nhanh xuống dưới 47.900, lệnh Limit có thể chưa khớp ngay.

---

## 10. Giao dịch gần nhất

![Giao dịch gần nhất](assets/11-giao-dich-gan-nhat.png)

1. Cột **Giá (USDT)**, **Số lượng**, **Thời gian**.
2. Các giao dịch vừa khớp trên Binance (của người khác, không phải lệnh paper của bạn). Xanh: người mua chủ động; đỏ: người bán chủ động. Làm mới mỗi 2 giây.

---

## 11. Bảng lệnh và tài sản

Dưới ô đặt lệnh là một bảng có 6 tab: **Lệnh mở**, **Lịch sử lệnh**, **Lịch sử khớp**, **Tài sản**, **Bot**, **Rủi ro**. Bên phải luôn hiện **Tài sản ròng** và **PnL** của tài khoản paper so với 10.000 USDT ban đầu.

### 11.1 Lệnh mở

![Lệnh mở](assets/12-lenh-mo.png)

1. Các tab. **Lệnh mở (2)** = đang có 2 lệnh chờ khớp.
2. **Tài sản ròng** và **PnL** tổng.
3. Bảng lệnh chờ: thị trường, chiều (BUY/SELL), loại, số lượng, giá, giá kích hoạt (Stop-Limit), **Đang khóa** (tiền/coin bị giữ cho lệnh này).
4. **Hủy**: hủy lệnh và trả lại số đang khóa.

### 11.2 Lịch sử lệnh

![Lịch sử lệnh](assets/13-lich-su-lenh.png)

1. Tab **Lịch sử lệnh**: mọi lệnh đã gửi.
2. **Trạng thái**: đang mở, khớp một phần, đã khớp, đã hủy, bị từ chối.
3. **Giá khớp** và **Phí** thực tế.

### 11.3 Lịch sử khớp

![Lịch sử khớp](assets/14-lich-su-khop.png)

1. Từng lần khớp (một lệnh có thể khớp nhiều lần nhỏ), kèm giá, số lượng, phí và thời gian.

### 11.4 Tài sản

![Tài sản](assets/15-tai-san.png)

1. **Khả dụng**: số bạn được dùng ngay.
2. **Đang khóa**: số bị giữ cho lệnh mở.
3. **Giá trị USDT**: quy đổi theo giá hiện tại. Cộng lại chính là Tài sản ròng.

---

## 12. Bot giao dịch

Tab **Bot** cho phép tạo bot tự mua bán theo một chiến lược. Dòng giới thiệu trên form nói: bot **chỉ phản ứng với nến đóng sau khi bot bắt đầu chạy**; bot paper đặt lệnh paper; bot sandbox đặt lệnh bằng tiền thử nghiệm và cần bật lệnh sàn trong cài đặt rủi ro của sàn; cả hai đều đi qua các kiểm tra rủi ro như lệnh thủ công.

Cách bot chạy (backend `backend/bots.py`): tiến trình worker kiểm tra mỗi phút. Khi một nến của khung bot đã chọn (1m, 15m, 1h, 4h hoặc 1d) đóng, bot tính tín hiệu trên các giá đóng và nếu có tín hiệu thì gửi **một** lệnh Market. Bot có trạng thái **đang chạy** hoặc **đã dừng**; nút **Dừng**, **Chạy**, **Xóa** nằm trên thẻ của bot. Bot bỏ qua nến nếu dữ liệu bị thiếu hoặc quá cũ.

### 12.1 Form chung và bot Cắt SMA

![Bot Cắt SMA](assets/16-bot-sma.png)

1. Giới thiệu về bot (đã giải thích ở trên).
2. **Tên** bot.
3. **Cặp** và **Khung thời gian** (1m, 15m, 1h, 4h, 1d).
4. **Chiến lược**: Cắt SMA, RSI đảo chiều, Độ lệch MA, Breakout, Momentum, Bàn đồng thuận và Composite. Bot Rotation có thể xuất hiện trong danh sách khi được tạo qua API/workflow nghiên cứu phù hợp; form tạo bot chung hiện không phải là nơi cấu hình rotation tự do.
5. Tham số của chiến lược. Với Cắt SMA: **SMA nhanh** (mặc định 7) và **SMA chậm** (mặc định 25).
6. **Giá trị mỗi lệnh (USDT)**: số USDT mỗi lần mua, tối thiểu 10.
7. **Lệnh gửi tới**: **Tài khoản paper** (tiền ảo), **Sandbox của sàn** (tiền thử nghiệm Binance) hoặc lựa chọn **Binance mainnet (tiền thật)**. Mục live có thể xuất hiện với mọi chiến lược trong form, nhưng backend chỉ chấp nhận bot thuộc năm chiến lược có walk-forward (`sma_cross`, `rsi_reversion`, `ma_deviation`, `breakout`, `momentum`) khi có nghiên cứu tương ứng được duyệt. Consensus không có walk-forward và bị từ chối với `research_required`; rotation bị từ chối riêng trên mainnet; composite là paper-only. Ảnh trong hướng dẫn có thể chụp trước thay đổi này.
8. **Tạo bot**: bot bắt đầu chạy ngay.

Form bot (và form backtest) còn có ô không bắt buộc **Rủi ro mỗi nến % (khối lượng theo biến động)**, mặc định **Tắt** (ADR 018). Khi bật, mỗi lệnh vào được thu nhỏ sao cho một biến động trung bình của một nến (ATR 14 nến) chỉ làm mất đúng tỷ lệ này trên ngân sách lệnh: coin càng biến động mạnh thì bot mua càng ít. Thẻ bot hiện nhãn "rủi ro X%/nến". Ảnh trong tài liệu chụp trước khi có ô này.

**Chiến lược Cắt SMA (`sma_cross`) hoạt động thế nào?**
- **Mua** khi đường trung bình nhanh (7 nến) **cắt lên trên** đường trung bình chậm (25 nến): giá gần đây bắt đầu cao hơn giá trung bình dài hạn, dấu hiệu xu hướng tăng.
- **Bán** khi đường nhanh **cắt xuống dưới** đường chậm.
- Hợp với thị trường có xu hướng rõ; khi giá đi ngang, nó hay mua đỉnh bán đáy liên tục (bị "cưa").

### 12.2 Bot RSI đảo chiều

![Bot RSI đảo chiều](assets/17-bot-rsi.png)

1. Tham số: **Chu kỳ** (mặc định 14 nến), **Quá bán** (30), **Quá mua** (70), **Giá trị mỗi lệnh**.
2. **Lệnh gửi tới**.
3. **Tạo bot**.

**Chiến lược RSI đảo chiều (`rsi_reversion`)**: **mua** khi RSI xuống dưới mức quá bán (giá vừa giảm mạnh, kỳ vọng hồi lại), **bán** khi RSI lên trên mức quá mua. Rủi ro: trong xu hướng giảm mạnh, RSI có thể nằm dưới 30 rất lâu và giá vẫn tiếp tục rơi; chiến lược này **không có cắt lỗ riêng**.

### 12.3 Bot Độ lệch MA (mua khi giá rơi)

![Bot Độ lệch MA](assets/18-bot-ma-deviation.png)

1. Tham số: **Chu kỳ MA** (25), **Vào lệnh: % dưới MA** (5), **Thoát lệnh: % dưới MA** (0), **Cắt lỗ: % dưới MA** (10).
2. **Giá trị mỗi lệnh**.
3. **Lệnh gửi tới**.
4. **Tạo bot**.

**Chiến lược Độ lệch MA (`ma_deviation`)**, với số mặc định:
- **Mua** khi giá đóng nằm từ 5% trở xuống dưới MA(25) nhưng vẫn **cao hơn** mức cắt lỗ 10% dưới MA.
- **Bán chốt** khi giá quay lại MA (0% dưới MA), hoặc **bán cắt lỗ** khi giá chạm 10% dưới MA.
- Đây chính là quy tắc được vẽ trên biểu đồ khi bật "Phân tích độ lệch MA" (mục 7).

### 12.4 Bot Bàn đồng thuận (consensus)

![Bot Bàn đồng thuận](assets/19-bot-dong-thuan.png)

1. **Vào lệnh khi 1 / 2 / 3 tín hiệu (% USDT rảnh)**: mặc định **5% / 8% / 40%**.
2. **Cắt lỗ cứng (% dưới giá vào)**: mặc định **20%**.
3. **BTC giảm trong 1 giờ thì bán nửa vị thế (bps)**: mặc định **250 bps = 2,5%**.
4. **Lệnh vào lớn nhất (USDT)**: trần cho mỗi lần vào lệnh (tối thiểu 10).
5. **Lệnh gửi tới**.
6. **Tạo bot**.

**Bot này làm gì, nói đơn giản**: bot là một "bàn họp" của ba chiến lược Cắt SMA, RSI đảo chiều và Độ lệch MA, đều dùng **tham số mặc định**.

Consensus chỉ dùng được với tài khoản paper. Bot exchange/live cần nghiên cứu walk-forward được duyệt, còn consensus không có loại nghiên cứu này. Ảnh minh họa ở mục này có thể cũ; hãy theo kiểm tra của backend hiện tại.

- **Bỏ phiếu**: mỗi khi nến đóng, bot hỏi từng chiến lược "bây giờ có nên mua không?". Số chiến lược nói **Mua** là số phiếu.
- **Chia vốn theo bậc**: càng nhiều phiếu, bot càng mua nhiều, tính theo **USDT rảnh** (USDT chưa bị khóa):
  - 1 phiếu: 5% USDT rảnh
  - 2 phiếu: 8%
  - 3 phiếu: 40%
  - Mỗi lần mua không vượt **Lệnh vào lớn nhất**.
  - Ví dụ: có 1.000 USDT rảnh, 2 chiến lược đồng ý → mua khoảng 80 USDT (nếu trần cho phép).
- **Thoát lệnh**: chỉ những chiến lược đã bỏ phiếu mua mới được quyết định bán. Chỉ cần **một** trong số đó báo **Bán** là bot bán hết.
- **Cắt lỗ cứng 20%**: mỗi phút, bot so giá hiện tại với giá vào. Giá thấp hơn giá vào 20% thì bán hết ngay, không chờ nến đóng. Sau một lần cắt lỗ, bot không mua lại cho đến khi các phiếu Mua cũ kết thúc.
- **Canh Bitcoin (BTC guard)**: mỗi phút, bot so giá BTCUSDT với giá **1 giờ trước**. Nếu BTC giảm từ 2,5% trở lên, bot bán **một nửa** vị thế (tối đa một lần mỗi giờ), vì khi BTC sập thì các coin khác thường sập theo. Trên mainnet, nếu nửa vị thế nhỏ hơn mức tối thiểu của sàn thì bot bán hết.
- Lịch sử của bot ghi rõ lý do: "cắt lỗ cứng", "BTC sụt mạnh: đã bán nửa vị thế".

**Ba nơi gửi lệnh (venue)**:

| Lựa chọn | Tiền | Ghi chú |
| --- | --- | --- |
| **Tài khoản paper** | Tiền ảo (10.000 USDT ban đầu) | Nơi người mới nên tập. |
| **Sandbox của sàn** (`exchange`) | Tiền thử nghiệm của Binance Demo/Testnet | Cần máy chủ chạy chế độ sandbox và bật "Cho phép đặt lệnh sàn" trong ô Sàn. Bị từ chối nếu máy chủ đang ở mainnet. |
| **Binance mainnet (tiền thật)** (`live`) | **TIỀN THẬT** | Lựa chọn có thể hiển thị với mọi chiến lược; chỉ năm chiến lược có walk-forward và research phù hợp được duyệt mới được tạo/chạy. Consensus bị từ chối. Máy chủ phải chạy mainnet. |

#### Cảnh báo khi chọn tiền thật

![Bot tiền thật](assets/20-bot-tien-that.png)

1. Khi chọn **Binance mainnet (tiền thật)**, dòng đỏ hiện ra: "Tiền thật: mỗi lệnh vào là 10 USDT và mọi bot tiền thật cộng lại giữ tối đa 50 USDT."
2. Ô **Lệnh vào lớn nhất** bị khóa ở **10 USDT**.

Các giới hạn tiền thật (ADR 017, `backend/live.py`, `backend/schemas.py`):
- Mỗi lần bot vào lệnh đúng **10 USDT**.
- Tất cả bot tiền thật của một người cộng lại chỉ được giữ tối đa **50 USDT** tiền vốn đã vào lệnh. Lệnh mua tay và coin có sẵn trong tài khoản không tính vào 50 USDT này.
- Lệnh **bán** không bị giới hạn 10 USDT, để bot luôn bán được vị thế của mình.
- Mỗi lệnh vẫn phải qua **Cài đặt rủi ro sàn** và các nút dừng (mục 14).

> [!WARNING]
> 10 USDT mỗi lần và 50 USDT tổng là **giới hạn quy mô lệnh/vốn vào bot**, không phải giới hạn lỗ tối đa hay lời hứa có lãi. Tiền thật vẫn có thể mất. Lệnh thủ công tối đa 20 USDT mỗi lệnh. Bot live cần research walk-forward phù hợp; consensus bị từ chối. Ảnh chụp ô Sàn hoặc bot trong tài liệu có thể còn mô tả cũ rằng bot mainnet chỉ là consensus hoặc không được đặt lệnh.

### 12.5 Bot Composite/Rotation liên kết nghiên cứu

Hai loại bot này không nên hiểu như một chiến lược tay mới trong form:

- **Composite** đóng băng các feature, trọng số và ngưỡng từ một run composite walk-forward một coin phù hợp. Composite chỉ chạy paper; không chạy exchange/live.
- **Rotation** đóng băng cấu hình xếp hạng nhiều coin từ một run rotation walk-forward phù hợp. Rotation có thể chạy paper hoặc testnet/sandbox khi research phù hợp, nhưng bị từ chối trên live/mainnet. Form hiện tại không cho cấu hình rotation tự do; bot rotation thường được tạo/kiểm soát qua API hoặc workflow nghiên cứu.
- Với rotation sau ADR 038, `Giá trị mỗi lệnh/order_notional_usdt` là **tổng ngân sách cố định** của vòng tái cân bằng. Bot so giá trị đang giữ với target notional để tăng, giảm một phần, vào mới hoặc thoát hẳn; nó không chỉ mua mã mới và bán mã rời nhóm.
- Khi gate rủi ro danh mục thiếu dữ liệu, dữ liệu cũ hoặc chạm giới hạn, rotation chỉ được giảm/thoát vị thế. Nhãn và chẩn đoán trong API là **quan sát vận hành** (`operational_observation`), không phải bằng chứng rằng chiến lược có alpha.
- Monitor decay chỉ đọc dữ liệu và so sánh với research; nó không tự đặt, sửa hay hủy lệnh.

### 12.6 Bot sau khi tạo

![Bot đang chạy](assets/21-bot-dang-chay.png)

1. Thẻ bot: tên, cặp, khung thời gian và tóm tắt tham số (ở đây "5/8/40% · −20% · BTC −2,5%"). Bot sandbox có nhãn **sandbox**, bot tiền thật có nhãn đỏ **tiền thật**.
2. Trạng thái (**đang chạy** / **đã dừng**) và vị thế hiện tại, số lệnh đã đặt.
3. **Dừng** / **Chạy** và **Xóa**. **Xóa** chỉ bấm được khi bot đã dừng; bot tiền thật còn giữ coin thì chưa xóa được. Bấm vào dòng tên bot để mở lịch sử sự kiện (mua, bán, cắt lỗ, canh BTC, lệnh bị từ chối).

---

## 13. Rủi ro và dừng khẩn cấp (paper)

Tab **Rủi ro** đặt giới hạn cho tài khoản **paper**.

![Rủi ro paper](assets/22-rui-ro.png)

1. **PnL trong ngày** so với **giới hạn lỗ** trong ngày, và **mức lỗ còn lại**. Ngày tính theo giờ UTC.
2. Ba giới hạn (mặc định):
   - **Lệnh tối đa (USDT)**: 5.000. Mỗi lệnh không được lớn hơn.
   - **Vị thế tối đa (%)**: 50. Một coin không chiếm quá 50% tài sản ròng.
   - **Lỗ trong ngày (USDT)**: 500. Lỗ đến mức này thì lệnh **Mua** mới bị chặn đến hết ngày.
3. **Lưu giới hạn rủi ro**.
4. **Dừng khẩn cấp**: bấm một lần thì hiện **Xác nhận dừng** / **Hủy** (như ảnh). Xác nhận thì mọi giao dịch paper bị dừng và **các lệnh mở bị hủy**. Bấm **Tiếp tục giao dịch** để mở lại.

---

## 14. Ô Sàn: sàn thử nghiệm hoặc tiền thật

Ô này gửi lệnh **lên Binance**, khác với ô Lệnh Spot paper. Tiêu đề và nhãn cho biết đang nối với đâu:

| Tiêu đề / nhãn | Ý nghĩa |
| --- | --- |
| **Sàn thử nghiệm · Chỉ paper** | Máy chủ chạy paper, mọi lệnh sàn bị tắt. |
| **Sàn thử nghiệm · Binance Demo Trading / Spot Test Network** | Tiền thử nghiệm của Binance. |
| **Sàn (tiền thật) · Binance mainnet · TIỀN THẬT** | **Tài khoản Binance thật.** |

### 14.1 Bản local ở chế độ paper

![Sàn thử nghiệm](assets/23-san-thu-nghiem.png)

1. Tiêu đề **Sàn thử nghiệm** và nhãn **Chỉ paper**.
2. Thông báo: "Lệnh sàn đang tắt: backend chạy ở chế độ paper."
3. **Cài đặt rủi ro sàn**: Lệnh tối đa, Vị thế tối đa, Tổng vị thế tối đa, Lỗ trong ngày (USDT), Số lệnh mở tối đa.
4. **Cho phép đặt lệnh sàn với tài khoản này**: mặc định tắt; bật cần nhập mật khẩu tài khoản.
5. **Lưu cài đặt rủi ro sàn**.
6. **Dừng lệnh sàn của tôi** (chỉ tài khoản bạn) và **Dừng toàn hệ thống** (kill switch cho mọi người). Mỗi nút đều hỏi xác nhận.

### 14.2 Production: TIỀN THẬT (chỉ để nhận biết, đừng thao tác)

![Sàn tiền thật trên production](assets/24-san-tien-that-production.png)

1. Nhãn **Binance mainnet · TIỀN THẬT** và **CHO PHÉP ĐẶT LỆNH** (tài khoản đang được phép đặt lệnh).
2. Cảnh báo đỏ: lệnh đi tới tài khoản Binance mainnet, lệnh đã khớp không thể hoàn tác; lệnh tay tối đa **20 USDT** mỗi lệnh.
3. Form **Lệnh sàn**: cặp, chiều, loại, số lượng, giá Limit, nút **Đặt lệnh TIỀN THẬT**. Bấm là gửi lệnh thật.
4. Danh sách lệnh sàn (đã làm mờ): trạng thái, số đã khớp, giá trị, nút hủy cho lệnh còn mở. Phía trên bảng là số dư thật và giờ đối soát (đã làm mờ).
5. **Cài đặt rủi ro sàn** của tài khoản thật.
6. **API key**: dùng key mainnet riêng của tài khoản, chỉ hiện 4 ký tự cuối; key lưu mã hóa và không bao giờ hiện lại. Lưu hoặc xóa key cần mật khẩu.
7. **Dừng lệnh sàn của tôi** / **Dừng toàn hệ thống**: chỉ chủ hệ thống dùng khi có sự cố.

Hệ thống còn tự đối soát lệnh với Binance khoảng mỗi phút. Nếu thấy sai lệch, ô hiện nhãn **N SAI LỆCH** và lệnh sàn bị chặn đến khi được xử lý.

---

## 15. Tình trạng luồng dữ liệu thị trường

Phần cuối trang Giao dịch cho biết bộ thu dữ liệu giá (collector) qua WebSocket của Binance có khỏe không.

![Luồng dữ liệu (local)](assets/25-luong-du-lieu.png)

1. Nhãn trạng thái: **CHƯA BẬT**, **TRỰC TIẾP**, **ĐANG BÙ DỮ LIỆU**, **SUY GIẢM** hoặc **MẤT KẾT NỐI**.
2. Khi chưa bật: bộ thu là tùy chọn; nến vẫn được cập nhật bằng cách gọi REST định kỳ nên giá, biểu đồ và lệnh không bị ảnh hưởng.
3. Tóm tắt: số chuỗi đang trực tiếp / đang bù / bị thiếu, số lần kết nối lại, nến đã sửa, tin chưa phát, đang chờ, lỗi chết.
4. **Độ trễ (24h)** ở p50/p95/p99 (một nửa / 95% / 99% sự kiện nhanh hơn mức này) cho ba chặng: **Đóng nến → lưu**, **Chuyển tiếp**, **Tiêu thụ**.

Trên production bộ thu đang bật, nhãn là **TRỰC TIẾP** và độ trễ dưới một giây:

![Luồng dữ liệu (production)](assets/26-luong-du-lieu-production.png)

Người mới chỉ cần nhớ: nhãn **TRỰC TIẾP** là tốt; nếu thấy **thiếu** dữ liệu ở một cặp, bot và lệnh sàn của cặp đó sẽ tạm bỏ qua cho an toàn.

---

## 16. Màn hình Backtest

Bấm **Backtest** trên menu. Backtest chỉ **mô phỏng** trên nến lịch sử, **không gửi lệnh nào** lên sàn.

### 16.1 Bố cục

![Màn hình Backtest trống](assets/27-backtest-tong-quan.png)

1. **Tham số backtest** (cột trái).
2. **Lần chạy gần đây**.
3. Ô kết quả tổng và các chỉ số.
4. Biểu đồ nến kèm điểm mua/bán mô phỏng.
5. **Đường tài sản**.
6. **Sổ lệnh của lần chạy**.

Mặc định là mã **Giả lập (SYNTH)**: bộ dữ liệu mẫu đi kèm để thử nhanh, khung 1d hoặc 15m, khối lượng vị thế cố định. Muốn thử trên coin thật, chọn một cặp Binance.

### 16.2 Điền tham số

![Form backtest](assets/28-backtest-form.png)

1. **Mã**: SYNTH hoặc một trong 10 cặp Binance.
2. **Khung thời gian**: 1m, 15m, 1h, 4h, 1d, 1w.
3. **Chiến lược** (sáu chiến lược cơ bản như bot, cùng các dạng nghiên cứu ở mục này) và tham số của nó. Với cặp coin thật còn có **Tỷ lệ vốn %**: phần vốn dùng cho mỗi lần mua (với Bàn đồng thuận, vốn chia theo bậc 5/8/40%).
4. **Chọn khoảng ngày** (UTC). Không chọn thì dùng 1.000 nến gần nhất. Bên dưới hiện khoảng dữ liệu đã lưu, ví dụ "2025-09-22 đến 2026-12-03, 10,499 nến". Một lần chạy dùng tối đa 10.000 nến.
5. **Vốn ban đầu** (mặc định 10.000).
6. **Tỷ lệ phí** (0.001 = 0,1%).
7. **Chạy backtest** và nút đặt lại về mặc định.

**Danh mục (không bắt buộc)** (ADR 019): thêm tối đa 10 coin khác nhau, bắt đầu bằng coin của lần chạy, để giao dịch **cùng một chiến lược trên một nguồn vốn chung**. Chọn **Tỷ trọng** (**Chia đều** hoặc **Nghịch đảo biến động**: coin biến động mạnh nhận ít vốn hơn) và **Tái cân bằng mỗi (nến)**. Kết quả thêm bảng **Danh mục** cho từng coin (tỷ trọng trung bình, lãi/lỗ ròng, mua và giữ, lệnh khớp) và ma trận **Tương quan lợi nhuận từng nến**. Danh mục không dùng được với SYNTH, Bàn đồng thuận hay walk-forward, và không tái cân bằng khi đang dùng khối lượng theo biến động. Ảnh trong tài liệu chụp trước khi có phần này.

### 16.3 Đọc kết quả

![Kết quả backtest](assets/29-backtest-ket-qua.png)

1. **Tài sản cuối**, **PnL ròng** (và **Gộp** = trước phí), **Tổng phí**, **Sụt giảm tối đa (USDT)**.
2. Chỉ số: **Lợi nhuận %**, **Mua & giữ %** (nếu chỉ mua rồi giữ từ đầu đến cuối), **Sharpe**, **Sortino**, **Sụt giảm tối đa %**, **Tỷ lệ thắng**, **Lượt mua-bán**, **Thời gian giữ vị thế %**.
3. Khoảng dữ liệu thật sự đã dùng.
4. **Độ vững thống kê** (mục 16.5).
5. Biểu đồ nến với nhãn **BUY/SELL** tại đúng thời điểm khớp mô phỏng.
6. **Đường tài sản**: chuyển giữa **Tài sản ròng** và **PnL ròng**.
7. **Sổ lệnh của lần chạy** (mục 16.6).
8. Lần chạy mới xuất hiện ở **Lần chạy gần đây**.

Cách đọc nhanh: so **Lợi nhuận %** với **Mua & giữ %**. Ví dụ trong ảnh: chiến lược lỗ 0,85% trong khi mua và giữ BTC lỗ 23,6%: chiến lược lỗ ít hơn nhiều nhưng **vẫn lỗ**, Sharpe âm. Đừng chỉ nhìn một con số.

### 16.4 Walk-forward (tối ưu rồi kiểm tra ngoài mẫu)

![Form walk-forward](assets/30-walk-forward-form.png)

1. Walk-forward cần **Chọn khoảng ngày**.
2. Bật **Walk-forward**, nhập **Số nến huấn luyện** (50–900), **Số nến kiểm tra** (10–500), **Tối ưu theo** (Sharpe hoặc Lợi nhuận), và danh sách giá trị cần thử cho từng tham số, cách nhau bằng dấu phẩy (ví dụ SMA nhanh "5, 7, 10, 15"). Tổng nến huấn luyện + kiểm tra không quá 1.000. Bàn đồng thuận không hỗ trợ walk-forward.
3. **Chạy backtest**.

Ý tưởng: hệ thống chọn bộ tham số tốt nhất trên đoạn "huấn luyện", rồi giao dịch đoạn "kiểm tra" **kế tiếp** (dữ liệu nó chưa thấy) bằng bộ đó, rồi trượt cửa sổ đi tiếp. Đây là cách phát hiện **overfit** (tham số chỉ khớp với quá khứ).

![Kết quả walk-forward](assets/31-walk-forward-ket-qua.png)

1. Kết luận: xanh "Kết quả ngoài mẫu vẫn giữ được", vàng "yếu hơn nhiều… nhiều khả năng bị overfit", hoặc đỏ "Chiến lược thua lỗ ngoài mẫu" (như ảnh).
2. **Sharpe trong mẫu (TB)**, **Sharpe ngoài mẫu**, **Hiệu suất (ngoài / trong)**, **Cửa sổ có lãi**, **Số bộ tham số đã thử**.
3. Bảng từng cửa sổ kiểm tra: tham số được chọn, kết quả huấn luyện và kết quả kiểm tra.

Khi bật walk-forward, biểu đồ, đường vốn và sổ lệnh phía dưới chỉ tính trên các nến **kiểm tra**.

### 16.5 Độ vững thống kê

![Độ vững thống kê](assets/32-do-vung-thong-ke.png)

1. Kết luận, ví dụ "Sharpe không phân biệt được với 0: kết quả có thể chỉ do may mắn."
2. **Khoảng Sharpe** và **Khoảng lợi nhuận %** từ phân vị 5 đến 95 sau 500 lần lấy mẫu lại (seed cố định, chạy lại cho cùng kết quả).
3. **Xác suất Sharpe ≤ 0** và **Sụt giảm tối đa % khi đổi thứ tự lệnh** (trung vị / phân vị 95): nếu thứ tự lãi lỗ xui hơn thì có thể sụt sâu tới đâu.
4. **Xác suất có lợi thế thật** (deflated Sharpe): đã trừ hao việc thử nhiều bộ tham số. Con số thấp (6,4% như ảnh) nghĩa là gần như không có bằng chứng chiến lược có lợi thế.

### 16.6 Sổ lệnh và lần chạy gần đây

![Sổ lệnh của lần chạy](assets/33-so-lenh-lan-chay.png)

1. Ba tab: **Lệnh khớp**, **Tài sản** (từng nến: giá đóng, vị thế, tiền mặt, đỉnh, sụt giảm), **Thông tin** (ID lần chạy, tệp đầu vào, SHA-256, cảnh báo chỉ là mô phỏng).
2. Cột **Giờ tín hiệu** (nến đóng sinh tín hiệu) và **Giờ khớp** (nến kế tiếp, nơi lệnh mô phỏng khớp), đơn vị, giá, giá trị, phí, tiền sau lệnh.
3. **Chiều** BUY/SELL.

![Lần chạy gần đây](assets/34-lan-chay-gan-day.png)

1. Mỗi lần chạy được lưu: mã, khung, chiến lược, vốn, trạng thái (**đang chờ / đang chạy / thành công / thất bại**). Bấm vào để mở lại kết quả.

---

## 17. Màn hình Kiến thức (RAG)

Bấm **Kiến thức** trên menu. Đây là thư viện hỏi đáp: hệ thống cào các trang web công khai bạn thêm vào, chia thành đoạn, rồi khi bạn hỏi thì AI (Gemini trên Vertex AI) trả lời **chỉ dựa trên các đoạn tìm được và có trích dẫn**.

![Kiến thức](assets/35-kien-thuc.png)

1. Trạng thái: **Firecrawl** (công cụ cào web) và **Gemini (Vertex AI)** đã cấu hình hay chưa, số **Nguồn sẵn sàng** và số **Đoạn**. Ảnh chụp ở local nên cả hai là "chưa cấu hình".
2. **Hỏi thư viện kiến thức**: gõ câu hỏi (3–1.000 ký tự) về một khái niệm giao dịch rồi bấm **Hỏi**. Ghi chú: chỉ mang tính giáo dục, không phải lời khuyên đầu tư; AI **không thể đặt lệnh**.
3. **Lịch sử câu hỏi** của tài khoản bạn.
4. **Nguồn kiến thức**: dán một URL HTTPS công khai, bấm **Thêm nguồn**. Bảng nguồn có trạng thái (đang chờ / đang cào / sẵn sàng / thất bại), số đoạn, lần cào gần nhất, nút **Cào lại** và **Xóa**. Các nguồn được tự cào lại mỗi tuần (Chủ nhật, 03:00).

---

## 18. Lộ trình tập luyện gợi ý

1. **Đọc thị trường (không cần đặt lệnh)**: chọn BTCUSDT, xem thanh giá, sổ lệnh, biểu đồ 15m và 1h. Bật "Phân tích độ lệch MA" và đọc dòng xu hướng.
2. **Lệnh paper đầu tiên**: đặt **Market Mua** khoảng 50–100 USDT. Xem tab **Lịch sử lệnh**, **Lịch sử khớp**, **Tài sản**; chú ý phí 0,1%.
3. **Lệnh Limit**: đặt Mua Limit thấp hơn giá hiện tại. Xem số USDT **Đang khóa** ở tab Lệnh mở, rồi bấm **Hủy**.
4. **Cắt lỗ**: sau khi có coin, đặt **Bán Stop-Limit** dưới giá mua.
5. **Rủi ro**: chỉnh **Lệnh tối đa** xuống thấp, thử một lệnh to hơn để thấy hệ thống chặn.
6. **Backtest**: chạy Cắt SMA trên BTCUSDT 1h; so với **Mua & giữ**; đọc **Sụt giảm tối đa** và **Độ vững thống kê**.
7. **Walk-forward**: chọn khoảng ngày, thử vài giá trị SMA. Nếu kết luận đỏ, đừng tin tham số "đẹp" trong quá khứ.
8. **Bot paper**: tạo bot **Bàn đồng thuận** với **Tài khoản paper**, khung 1h. Để chạy vài ngày, xem lịch sử sự kiện.
9. **Chỉ khi đã hiểu hết** và là chủ tài khoản: mới cân nhắc sandbox. Không bật mainnet nếu chưa có quyết định rõ ràng của chủ tài khoản. Bot live chỉ chấp nhận năm chiến lược walk-forward có nghiên cứu phù hợp được duyệt; consensus bị từ chối. Giới hạn 10/50 USDT không chặn mọi khoản lỗ.

---

## 19. Câu hỏi thường gặp

**Lệnh paper có ảnh hưởng tới Binance không?** Không. Lệnh paper chỉ nằm trong cơ sở dữ liệu của QuantTrading; giá và sổ lệnh thì lấy từ Binance thật.

**Làm sao biết mình đang dùng tiền thật?** Chỉ ô **Sàn** và bot chọn **Binance mainnet (tiền thật)** dùng tiền thật. Dấu hiệu: tiêu đề **Sàn (tiền thật)**, nhãn **Binance mainnet · TIỀN THẬT**, nút **Đặt lệnh TIỀN THẬT**, nhãn đỏ **tiền thật** trên bot. Bot live cần nghiên cứu walk-forward được duyệt; consensus bị từ chối. Ô **Lệnh Spot**, tab Bot với **Tài khoản paper** và màn hình **Backtest** đều là tiền ảo. Ảnh hướng dẫn có thể chưa phản ánh giao diện/cổng hiện tại.

**Vì sao bot của tôi chưa làm gì?** Bot chỉ phản ứng với **nến đóng sau khi bot chạy**. Với khung 1h, bạn có thể phải đợi tới một giờ cho lần kiểm tra đầu, và nhiều giờ hoặc nhiều ngày mới có tín hiệu.

**Lệnh bị từ chối, đọc ở đâu?** Thông báo hiện ngay dưới form. Các lý do hay gặp: số dư không đủ; dưới 5 USDT; vượt **Lệnh tối đa** hoặc **Vị thế tối đa**; đã chạm **Lỗ trong ngày**; giao dịch đang bị **dừng**.

**Backtest lãi thì bot có lãi không?** Không chắc. Hãy xem **walk-forward** và **Độ vững thống kê**. Nếu "Xác suất có lợi thế thật" thấp, rất có thể kết quả chỉ do may mắn.

**Có thể bán khống (short) hay dùng đòn bẩy không?** Không. Hệ thống chỉ có spot: bạn chỉ bán được coin mình đang có.

---

*Tài liệu chỉ mang tính giáo dục, không phải lời khuyên đầu tư.*
