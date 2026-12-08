# 03. Kiến trúc

Trong sơ đồ, BFF là máy chủ Next.js trung gian, API là giao diện gọi dịch vụ, worker là tiến trình chạy việc nền. Các từ kỹ thuật khác được giải thích trong [bảng thuật ngữ](02-kien-thuc-nen.md#hạ-tầng-phần-mềm).

## Sơ đồ thành phần

```mermaid
flowchart LR
    Browser["Trình duyệt"] -->|cookie cùng nguồn| BFF["Next.js BFF"]
    BFF -->|bearer nội bộ| API["FastAPI riêng tư"]
    API --> DB["PostgreSQL + TimescaleDB"]
    API --> Redis["Redis"]
    Redis --> ARQ["Hàng đợi ARQ"]
    Redis --> Streams["Redis Streams"]
    ARQ --> Worker["Worker và cron"]
    DB --> Worker
    Worker --> DB
    Worker --> Public["Binance Spot API công khai"]
    Collector["Collector WebSocket"] -->|REST sửa khoảng trống| Public
    Public --> Collector
    Collector --> DB
    DB --> Outbox["PostgreSQL outbox"]
    Outbox --> Streams
    Streams --> Worker
    API -->|tìm kiếm nội dung| Firecrawl["Firecrawl"]
    API -->|embedding và trả lời| Vertex["Vertex AI"]
    Worker -->|tác vụ định kỳ| Vertex
    Caddy["Caddy: cổng công khai duy nhất"] --> BFF
    API -. "Testnet hoặc Demo khi được cấu hình" .-> Sandbox["Binance sandbox"]
    API -. "mainnet có khóa và cổng an toàn" .-> Mainnet["Binance Spot mainnet"]
    subgraph Host["Thiết kế triển khai: một EC2 chạy Docker Compose"]
        Caddy
        BFF
        API
        DB
        Redis
        ARQ
        Streams
        Worker
        Collector
        Outbox
        Firecrawl
        Vertex
    end
```

Sơ đồ thể hiện vai trò dự kiến của các thành phần trong mã, không phải bằng chứng rằng một dịch vụ đang được triển khai. ADR 004 ghi rõ thiết kế EC2 đơn chưa được triển khai. Theo thiết kế này, chỉ Caddy mở cổng công khai; web, API, cơ sở dữ liệu và Redis nằm trong mạng nội bộ.

## Vai trò các thành phần

- **Trình duyệt và Next.js BFF:** Trình duyệt gọi các tuyến API cùng nguồn trên ứng dụng Next.js. BFF giữ cookie `HttpOnly`, kiểm tra CSRF cho yêu cầu ghi và chuyển bearer token đến FastAPI. Token và địa chỉ API riêng không được đưa vào mã chạy trên trình duyệt. Đây là quyết định ADR 002.
- **FastAPI:** Xác thực phiên quản trị, kiểm tra yêu cầu, chạy quy tắc rủi ro và ghi nhận trạng thái. API chỉ được BFF tin cậy trong cấu hình triển khai; nó không phải máy chủ công khai độc lập.
- **PostgreSQL/TimescaleDB:** Lưu nến, tài khoản mô phỏng, lệnh, lần chạy nghiên cứu, trạng thái bot và outbox. Cơ sở dữ liệu là nguồn trạng thái có thể truy vấn lại.
- **Redis và ARQ:** ARQ đưa các backtest, study và việc nạp tri thức vào hàng đợi để worker xử lý ngoài yêu cầu HTTP. `backend/arq_settings.py` cũng định lịch đồng bộ thị trường, sửa lịch sử, đối soát exchange, Telegram, huấn luyện và nạp lại tri thức.
- **Redis Streams và outbox:** Khi nến đóng, sự kiện được ghi cùng giao dịch cơ sở dữ liệu rồi relay sang Redis Streams. Consumer có thể nhận lại sự kiện sau khi khởi động lại; mã dùng khóa sự kiện để tránh xử lý lặp. ADR 003 chọn Streams thay cho Pub/Sub vì Pub/Sub không lưu sự kiện khi consumer ngừng hoạt động.
- **Collector:** Tiến trình tùy chọn giữ một WebSocket công khai cho các cặp/khung thời gian. Nến chỉ đóng khi sàn xác nhận; khi phát hiện lỗ hổng, collector tạm dừng chuỗi, sửa qua REST rồi phát lại dữ liệu theo thứ tự. Mặc định vẫn là REST polling; collector cần được bật rõ ràng theo ADR 009.
- **Binance:** REST công khai cung cấp nến và sổ lệnh. Testnet/Demo và mainnet dùng adapter ký yêu cầu riêng; mainnet cần các cờ môi trường xác nhận rõ ràng và giới hạn ở chương 08.
- **Firecrawl và Vertex AI:** Firecrawl lấy nội dung nguồn công khai đã được thêm. Vertex AI tạo embedding và trả lời dựa trên các đoạn có trích dẫn. Knowledge RAG là trợ lý tra cứu, không được phép đặt lệnh.
- **Biểu đồ:** ADR 001 chọn TradingView Lightweight Charts vì nó hỗ trợ nến giá và điểm đánh dấu lệnh tốt hơn một thư viện biểu đồ tổng quát.
- **Caddy và EC2:** ADR 004 chọn một máy chủ EC2 chạy Docker Compose và Caddy để kết thúc HTTPS, do BFF cần biết peer mạng thực để giới hạn đăng nhập. Một máy chủ đơn không có tính sẵn sàng cao; ADR là thiết kế, không phải trạng thái triển khai.

## An toàn phiên và thông tin xác thực

FastAPI phát JWT cho phiên quản trị, còn BFF giữ token trong cookie `HttpOnly`; mã trình duyệt không đọc bearer token. Mặc định cơ chế giới hạn đăng nhập cho phép tối đa 10 yêu cầu mỗi địa chỉ trong 60 giây và 120 yêu cầu toàn hệ thống trong cùng cửa sổ. BFF và FastAPI chỉ tin đúng proxy được cấu hình.

Khóa API sàn, nếu người vận hành bật venue phù hợp, được mã hóa AES-256-GCM ở trạng thái lưu trữ. Mã khóa là write-only: API không trả lại giá trị khóa hoặc ghi chúng vào log. Các biện pháp này giảm lộ thông tin nhưng không thay thế cấu hình mạng, quyền API tối thiểu và kiểm tra vận hành.

## Luồng paper: đặt một lệnh

```mermaid
sequenceDiagram
    actor U as Nguoi_dung
    participant W as Next_BFF
    participant A as FastAPI
    participant D as PostgreSQL
    participant B as Binance_Public
    U->>W: Gui lenh paper
    W->>W: Kiem tra cookie va CSRF
    W->>A: Chuyen yeu cau kem bearer
    A->>D: Kiem tra so du va gioi han rui ro
    A->>B: Lay do sau so lenh cong khai
    B-->>A: Cac muc gia bid va ask
    A->>D: Ghi lenh, fill, phi va so du trong giao dich
    D-->>A: Trang thai da commit
    A-->>W: Ket qua paper
    W-->>U: Hien thi trang thai
```

Paper không gửi lệnh lên tài khoản Binance. Giá và thanh khoản tham chiếu lấy từ sổ lệnh công khai; cách khớp cụ thể được giải thích ở chương 06.

## Luồng backtest

```mermaid
sequenceDiagram
    actor U as Nguoi_dung
    participant W as Next_BFF
    participant A as FastAPI
    participant R as Redis_ARQ
    participant K as Worker
    participant D as PostgreSQL
    U->>W: Gui cau hinh backtest
    W->>A: Tao yeu cau
    A->>D: Luu run trang thai queued
    A->>R: Dua job vao hang doi
    A-->>W: Tra run id
    R->>K: Giao job
    K->>D: Doc nen da dong
    K->>K: Mo phong, tinh phi va chi so
    K->>D: Luu ket qua va trang thai
    W->>A: Lay lai run theo id
    A->>D: Doc ket qua
    A-->>W: Tra ket qua
    W-->>U: Hien thi bao cao
```

## Luồng bot phản ứng với nến đóng

```mermaid
sequenceDiagram
    participant B as Binance_Public_WS
    participant C as Collector
    participant D as PostgreSQL_Outbox
    participant R as Redis_Stream
    participant K as Bot_Consumer
    participant P as Paper_or_Exchange_Executor
    B-->>C: Kline voi co x bang true
    C->>D: Luu nen dong va outbox cung giao dich
    D->>R: Relay candle.closed
    R->>K: Giao su kien theo nhom consumer
    K->>K: Tinh tin hieu va chong xu ly lap
    K->>P: Tao intent neu quy tac cho phep
    P-->>K: Ket qua hoac ly do tu choi
```

Luồng cuối chỉ áp dụng khi collector và consumer stream được cấu hình. Ở mặc định REST/cron, worker kiểm tra nến theo lịch thay vì nhận sự kiện ngay khi WebSocket đóng nến.
