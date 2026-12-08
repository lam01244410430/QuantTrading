# 10. Bản đồ mã nguồn

## Thư mục cấp cao nhất

| Thư mục | Vai trò |
| --- | --- |
| `.adr/` | Quyết định kiến trúc đã ghi lại và lịch sử sửa đổi. |
| `.agent/` | Quy tắc và hướng dẫn làm việc trong repo. |
| `.github/` | Workflow CI và cấu hình GitHub. |
| `.memory/` | Ngữ cảnh dự án và tiến độ giữa các phiên làm việc. |
| `.skills/` | Quy trình tác nghiệp cho agent. |
| `.git/` | Metadata và lịch sử Git của bản checkout. |
| `.venv/` | Môi trường Python cục bộ; không phải mã sản phẩm. |
| `backend/` | FastAPI, worker, giao dịch paper/exchange, nghiên cứu, dữ liệu và migrations. |
| `deploy/` | Tệp hỗ trợ triển khai/vận hành. |
| `docs/` | Hướng dẫn, kiến trúc, ADR liên quan và tài liệu dự án. |
| `fixtures/` | CSV fixture cho demo ngoại tuyến. |
| `logs/` | Nhật ký phiên làm việc của dự án. |
| `quanttrading/` | Engine backtest ngoại tuyến dùng thư viện Python chuẩn. |
| `tests/` | Kiểm thử engine ngoại tuyến và đầu ra kỳ vọng. |
| `web/` | Ứng dụng Next.js, BFF, component, test web và e2e. |

Ở repo root, `README.md` là hướng dẫn tổng quan, `Makefile` cung cấp demo, `docker-compose.yml` định nghĩa stack local, và `pyproject.toml`/các requirements mô tả cấu hình Python.

## Các module `backend/`

| Module | Vai trò |
| --- | --- |
| `__init__.py` | Đánh dấu package Python. |
| `alpha_study.py` | Tính feature study, IC, decay, spread, kiểm định và điều chỉnh nhiều phép thử. |
| `arq_settings.py` | Khai báo hàm worker, cron, timeout và cấu hình Redis cho ARQ. |
| `auth.py` | Xác minh mật khẩu, tạo và xác thực phiên quản trị/JWT. |
| `bots.py` | Tạo bot, xử lý sự kiện nến, tạo intent và gửi lệnh theo venue. |
| `candle_store.py` | Lưu nến, sửa dữ liệu lịch sử và ghi outbox cho nến đóng. |
| `coin_backtest.py` | Mô phỏng một chiến lược trên nến Binance Spot. |
| `collector.py` | Collector WebSocket, thứ tự nến đóng và sửa lỗ hổng. |
| `composite.py` | Điểm đa yếu tố và trọng số IC theo fold (ADR 024). |
| `credentials.py` | Mã hóa và chọn credential exchange. |
| `database.py` | Bảng SQLAlchemy, metadata và kết nối cơ sở dữ liệu. |
| `events.py` | Sự kiện SSE giúp dashboard biết lúc cần tải lại dữ liệu. |
| `exchange.py` | Adapter REST Binance Spot có chữ ký và kiểm soát mode/sandbox. |
| `export_openapi.py` | Xuất OpenAPI từ ứng dụng FastAPI. |
| `features.py` | Tính feature nghiên cứu A1/A5 trên chuỗi giá. |
| `firecrawl.py` | Kết nối dịch vụ Firecrawl cho nguồn Knowledge. |
| `history.py` | Backfill lịch sử nến/funding và tìm khoảng trống. |
| `knowledge.py` | Nạp nguồn, tạo đoạn/embedding, tìm kiếm và hỏi đáp có trích dẫn. |
| `knowledge_cli.py` | CLI cho tác vụ Knowledge. |
| `live.py` | Lệnh sàn, giới hạn rủi ro, credential, đối soát và kill switch. |
| `login_throttle.py` | Giới hạn tốc độ đăng nhập theo client và toàn hệ thống. |
| `logistic.py` | Tín hiệu logistic walk-forward (ADR 025). |
| `main.py` | Khởi động FastAPI, middleware và các tuyến API. |
| `market.py` | Ký hiệu thị trường, REST giá công khai và phân tích nến. |
| `metrics.py` | Thước đo hiệu quả backtest coin/danh mục. |
| `paper.py` | Đọc và xử lý sự kiện replay paper. |
| `paper_cli.py` | CLI cho các bước replay paper trong Compose. |
| `portfolio.py` | Backtest nhiều coin trên vốn chung (ADR 019). |
| `robustness.py` | Bootstrap, Monte Carlo thứ tự lệnh và deflated Sharpe. |
| `rotation.py` | Mô phỏng luân chuyển top-k giữa các coin (ADR 023). |
| `runs.py` | Lưu vòng đời run, hàng đợi, serialize và giới hạn job. |
| `schemas.py` | Pydantic request/response, kiểu dữ liệu và miền giá trị. |
| `seed.py` | Tạo dữ liệu khởi tạo/admin cục bộ. |
| `settings.py` | Cấu hình Vertex AI/Firecrawl từ môi trường. |
| `sizing.py` | Định cỡ lệnh theo biến động ATR (ADR 018). |
| `strategies.py` | Tín hiệu cho sáu chiến lược rule-based. |
| `streams.py` | Outbox relay, Redis Streams, consumer và sức khỏe stream. |
| `studies.py` | Lưu study alpha và quản lý tác vụ nghiên cứu. |
| `synthetic.py` | Nạp và lọc chuỗi fixture `SYNTH`. |
| `telegram.py` | Gửi thông báo và báo cáo PnL dạng chỉ đọc. |
| `trading.py` | Tài khoản, lệnh, risk, fill và trạng thái paper. |
| `training.py` | Engine huấn luyện giao dịch Spot sandbox. |
| `training_news.py` | Thu thập và cập nhật tín hiệu/tin sandbox training. |
| `training_schemas.py` | Kiểu request/response cho training. |
| `training_store.py` | Lưu trạng thái, lệnh và giao dịch sandbox training. |
| `user_stream.py` | Nhận cập nhật lệnh qua Binance user-data stream. |
| `vertex.py` | Client/protocol cho Vertex AI, embedding và mô hình sinh. |
| `walk_forward.py` | Tối ưu grid, tạo fold và tính verdict ngoài mẫu. |
| `worker.py` | Thực thi backtest/study, đồng bộ lịch sử và tác vụ định kỳ. |

Migration cơ sở dữ liệu nằm trong `backend/migrations/`. Kiểm thử backend nằm trong `backend/tests/`.

## `quanttrading/` và kiểm thử ngoại tuyến

| Module | Vai trò |
| --- | --- |
| `__init__.py` | Khai báo package và định dạng `ohlc-signal/v2`. |
| `constants.py` | Contract ID, tên cột, giới hạn và disclaimer. |
| `validation.py` | Kiểm tra CSV cục bộ và tham số CLI. |
| `execution.py` | Phí, slippage và mô hình fill chung. |
| `engine.py` | Sổ cái Decimal, mô phỏng vị thế và đường vốn. |
| `backtest.py` | Giao diện dòng lệnh và điều phối xuất báo cáo. |
| `metrics.py` | Sharpe, Sortino và win rate thuần. |
| `report.py` | Ghi summary, CSV và HTML độc lập. |

`tests/` chứa kiểm thử engine và file expected; các kiểm thử web nằm trong `web/tests/`, một số test component nằm cạnh component, và `web/e2e/` chứa test trình duyệt.

## Các khu vực chính của `web/src/`

| Khu vực/tệp | Vai trò |
| --- | --- |
| `app/page.tsx`, `app/layout.tsx` | Trang dashboard và khung giao diện chung. |
| `app/api/**` | BFF route theo miền auth, market, paper, live, run, study, knowledge, ops và training. |
| `app/training/**` | Trang đọc trạng thái và bảng huấn luyện sandbox. |
| `components/dashboard-client.tsx` | Điều hướng giữa Trade, Backtest, Signal research, Knowledge và Training. |
| `components/trade/**` | Bảng thị trường, biểu đồ, sổ lệnh, form lệnh, risk, bots và hoạt động sandbox. |
| `components/paper-trading-desk.tsx`, `exchange-panel.tsx` | Bàn paper và bảng lệnh exchange/live. |
| `components/walk-forward.tsx`, `portfolio.tsx`, `robustness.tsx` | Form/báo cáo walk-forward, danh mục và độ vững. |
| `components/signal-research.tsx`, `rotation.tsx`, `composite.tsx`, `logistic.tsx` | Study A1 và các hình thức nghiên cứu A2–A4. |
| `components/knowledge-panel.tsx` | Giao diện hỏi đáp và quản lý nguồn Knowledge. |
| `components/login-form.tsx`, `language-switcher.tsx`, `locale-provider.tsx` | Đăng nhập và ngôn ngữ giao diện. |
| `components/ui/**` | Các primitive giao diện dùng chung như nút, thẻ, bảng và input. |
| `lib/backend.ts`, `lib/peer.ts`, `lib/csrf.ts` | Gọi backend từ server, xử lý peer và bảo vệ CSRF ở BFF. |
| `lib/*-contract.ts`, `lib/*-route.ts` | Kiểm tra hợp đồng dữ liệu và hỗ trợ route theo miền. |
| `lib/i18n/**` | Bản dịch và tiện ích quốc tế hóa. |

Không phải module front-end nào cũng là API hay chiến lược; nhiều module chỉ chuyển dữ liệu và hiển thị kết quả đã kiểm tra ở backend.
