# 09. Cài đặt và chạy

Thuật ngữ Docker Compose, API key và các thành phần hạ tầng được giải thích trong [bảng thuật ngữ](02-kien-thuc-nen.md#hạ-tầng-phần-mềm).

## 1. Chạy demo ngoại tuyến

Demo không khởi động dashboard và không kết nối Binance. Cần Python 3.10 trở lên; phần backtest ngoại tuyến chỉ dùng thư viện chuẩn. Lệnh chuẩn trong Makefile:

```sh
make demo
```

README cũng cho phép chạy trực tiếp cùng fixture:

```sh
python -m quanttrading.backtest fixtures/fixture_v1_basic.csv --out out --html
```

Mở `out/report.html`. Demo `SYNTH` cho hai fill, tổng phí 10,23 và vốn cuối 10.199,77. Đây là dữ liệu tổng hợp để kiểm tra đầu-cuối, không phải lịch sử giao dịch thật.

## 2. Chạy dashboard bằng Docker Compose

Compose mặc định dùng paper mode. Tạo file môi trường mẫu và giới hạn quyền đọc:

```sh
cp backend/.env.example backend/.env
chmod 600 backend/.env
```

Đặt các mật khẩu và secret riêng trong `backend/.env`; không đưa file này vào commit hoặc gửi cho người khác:

- `QT_POSTGRES_PASSWORD` và `QT_REDIS_PASSWORD`: có thể tạo mỗi giá trị bằng `openssl rand -hex 32`. Redis yêu cầu đúng 64 ký tự hex thường và phải dùng nhất quán khi khởi động/test.
- `QT_ADMIN_PASSWORD`: tối thiểu 12 ký tự.
- `QT_JWT_SECRET`: ít nhất 32 byte; có thể tạo riêng bằng `openssl rand -hex 32`.
- `QT_CREDENTIALS_KEY`: tùy chọn cho tính năng lưu khóa exchange, cần 32 byte dạng Base64; `.env.example` gợi ý `openssl rand -base64 32`. Chưa dùng venue exchange thì để trống.

Khởi động stack và xem trạng thái:

```sh
docker compose --env-file backend/.env up --build --wait
docker compose --env-file backend/.env ps --all
```

Mở dashboard tại `http://127.0.0.1:3000`. API FastAPI ở `http://127.0.0.1:8000` chỉ để BFF gọi trong cấu hình local; PostgreSQL và Redis không mở cổng host. Mode mặc định paper không cần khóa sàn. Không đặt khóa mainnet vào môi trường chạy thử.

Để chạy kiểm tra Compose theo lệnh trong README:

```sh
QT_DISABLE_WORKER_CRON=1 QT_MARKET_SYNC_ENABLED=0 QT_HISTORY_BACKFILL=0 \
  docker compose --env-file backend/.env up -d --build --wait postgres redis api worker
QT_DISABLE_WORKER_CRON=1 QT_MARKET_SYNC_ENABLED=0 QT_HISTORY_BACKFILL=0 \
  docker compose --env-file backend/.env --profile test run --rm tests
```

Khi dùng lệnh đó, worker vẫn xử lý backtest được đưa vào hàng đợi; các cron đồng bộ thị trường bị tắt để không tranh chấp dữ liệu kiểm tra.

## 3. Kiểm thử mã

README chỉ định cài bộ test gốc rồi chạy pytest:

```sh
python -m pip install -r requirements-dev.txt
python -m pytest
```

README nêu Ruff trong các bước CI nhưng không đưa lệnh Ruff cục bộ trong README/Makefile; vì yêu cầu tài liệu không tự tạo lệnh, hãy xem workflow CI hiện hành nếu cần gọi Ruff bằng tay.

Các lệnh web được README công bố:

```sh
cd web
npm ci
npm run typecheck
npm test
npm run build
```

README còn mô tả test trình duyệt với Chromium:

```sh
npx playwright install --with-deps chromium
npm run e2e
```

## 4. Môi trường triển khai

Xem [Hướng dẫn triển khai AWS](../deploy-aws.md) để biết thiết kế Docker Compose, Caddy, proxy và backup. Tài liệu triển khai ghi rõ đây là phương án thiết kế, không phải bằng chứng ứng dụng đã được triển khai hoặc khôi phục thử thành công.
