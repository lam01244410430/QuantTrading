# Phương án deploy cảnh báo collector/worker (ADR 041)

Tài liệu chuẩn bị, **chưa thực hiện**. Deploy production, bật stream collector và nối Telegram là ba
quyết định riêng của Lam. Không lệnh nào dưới đây đổi bot, lệnh, khoá hay bí mật, và không bật live.

## 0. Phạm vi

| Thành phần | Nguồn | Migration |
|---|---|---|
| Stream health theo heartbeat, bảng `ops_alerts`, cron `ops_health`, panel "Cảnh báo vận hành" | PR #107 (`4f6ed6a`) | `0037_ops_alerts` |
| Chi phí theo fold và theo bot (nếu đã merge) | PR #108 | không có |
| Vốn riêng từng bot (nếu đã merge) | PR #109 | `0038_paper_bot_capital` |

Cả hai migration chỉ **thêm** bảng/cột; service `migrate` của Compose tự chạy `alembic upgrade head`
trước api/worker/collector. Code cũ chạy được trên schema mới (cột `capital_usdt` cho phép NULL, check
`> 0` bỏ qua NULL), nên rollback code không cần downgrade.

**Lỗ hổng cần xác nhận trước:** repo chỉ có `deploy/deploy-aws.sh` (đọc AWS Secrets Manager
`quanttrading/prod`, ghi `/etc/quanttrading/prod.env`, thêm `docker-compose.gcp.yml` khi có
`deploy/gcp-wif.json`). Production hiện tại chạy trên GCP và repo không có script deploy GCP. Người
deploy phải xác nhận host GCP dùng cùng `prod.env` và cùng bộ file Compose như mục 2.

## 1. Kiểm tra trước deploy

1. Lam đã duyệt deploy, và đã quyết riêng: có bật stream (mục 4) không, có nối Telegram (mục 5) không.
2. Ghi commit đang chạy: `git -C /opt/quanttrading rev-parse HEAD`.
3. Sao lưu DB: `sudo ./deploy/backup-postgres.sh` và xác nhận file backup mới.
4. Kiểm tra migration hiện tại, kỳ vọng `0041_candle_outbox_stream_id` khi deploy main hiện tại:
   `docker compose <files> --env-file /etc/quanttrading/prod.env run --rm migrate python -m alembic -c backend/alembic.ini current`
5. Chụp trạng thái chỉ đọc để so sau deploy (qua API đã đăng nhập):
   `GET /api/v1/paper/bots` (status, `last_candle_open_ts`, position, hedge trong state),
   `GET /api/v1/paper/orders` (số lệnh, lệnh mới nhất), `GET /api/v1/paper/risk`, `GET /api/v1/ops/stream-health`.
6. Không có bot nào sắp tới mốc quyết định trong 10 phút tới (J1 4h xử lý sau close 4h; bot 1d sau
   00:00 UTC). Deploy giữa hai mốc để worker bắt kịp ngay khi lên lại.
7. Xác nhận live vẫn tắt mà không in giá trị: `sudo grep -c '^QT_EXCHANGE_MODE=live' /etc/quanttrading/prod.env`
   và `sudo grep -c '^QT_LIVE_TRADING=.' /etc/quanttrading/prod.env` đều phải in `0`.
8. Dung lượng đĩa đủ cho build: `df -h /`.

## 2. Lệnh deploy (chỉ chạy khi Lam duyệt)

`<files>` = `-f docker-compose.yml -f docker-compose.prod.yml -f docker-compose.gcp.yml`.

Không bật stream (giữ như hiện tại):

```sh
cd /opt/quanttrading && git fetch origin && git checkout <commit main đã duyệt>
sudo COMPOSE_PROFILES= ./deploy/deploy-aws.sh          # nếu host dùng script
# hoặc, host GCP dựng tay với prod.env có sẵn (phải source provenance trước):
source ./deploy/export-revision.sh
sudo -E COMPOSE_PROFILES= docker compose <files> --env-file /etc/quanttrading/prod.env up --build -d --wait
```

Lưu ý `deploy-aws.sh` **mặc định bật** `COMPOSE_PROFILES=stream`; muốn không bật phải truyền
`COMPOSE_PROFILES=` rỗng như trên. Provenance không được ghi vào `prod.env` để tránh một file cũ
làm sai lệch commit thật; nếu deploy tay mà quên `source ./deploy/export-revision.sh`, endpoint sẽ báo
`revision=null` thay vì bịa hoặc giữ commit cũ.

## 3. Kiểm tra sau deploy

1. `docker compose <files> --env-file /etc/quanttrading/prod.env ps`: mọi service `healthy`, chỉ
   cổng 80/443 publish.
2. Migration: `alembic current` = `0041_candle_outbox_stream_id` (gồm `0037_ops_alerts`, `0038_paper_bot_capital`, `0039_ops_alert_changed_at`, `0040_stream_unpublished_index`).
3. `GET /api/v1/ops/deployment`: `revision` đúng commit đã duyệt, `dirty=false`, `deployed_at` là thời điểm deploy này và `migration_revision` trùng migration hiện tại. Nếu `revision=null`, script deploy không export được provenance và phải xem lại bước deploy trước khi tin kết quả kiểm chứng.
4. `GET /api/v1/ops/audit-log?limit=5` trả newest-first audit rows; dùng `action`/`before_id` khi cần đối chiếu intervention hoặc control đã ghi. Không được xuất hiện password/secret/token/api_key dạng plaintext trong `detail`.
5. `GET /healthz` trả 200.
6. `GET /api/v1/ops/stream-health` khi **không** bật stream: `collector.connected=false`,
   `collector.heartbeat_age_seconds=null`, series báo `stale`. Đây là trạng thái đúng.
7. `GET /api/v1/ops/alerts` sau một lượt quét (cron giây 25 mỗi phút), kỳ vọng cảnh báo
   `collector.heartbeat`, `kind=telemetry`, `severity=warning`, `candles_fresh=true`. Nếu backup
   đã cấu hình nhưng chưa chạy lại bằng script có heartbeat, một cảnh báo `backup.heartbeat`
   `severity=warning` là đúng nghĩa "chưa chứng minh được backup" và cần chạy smoke backup sau deploy;
   sau backup thành công và một lượt quét ops nó phải resolve. Không được có `candles.stale.*`, `worker.heartbeat` hay
   `bot.decision_overdue.*`; nếu có thì đó là sự cố thật.
8. So với ảnh chụp mục 1.5: số lệnh, position, hedge, status bot không đổi; `last_candle_open_ts`
   chỉ tiến lên theo lịch nến.
9. Theo dõi tới mốc quyết định kế tiếp của một bot 15m: bot xử lý đúng nến, không sinh cảnh báo overdue.
10. Có PR #109: `GET /api/v1/paper/bots/capital` trả mỗi bot với `capital_usdt = order_notional_usdt`.

Rollback: checkout commit ở mục 1.2 rồi chạy lại lệnh mục 2. Không downgrade migration.

## 4. Bật stream collector (quyết định riêng)

Bước an toàn đầu tiên là chạy collector **song song**, giữ REST và cron làm nguồn chính
(`QT_MARKET_SOURCE=rest`, `QT_BOTS_SOURCE=cron`, là mặc định). Bot không đổi đường quyết định.

```sh
sudo COMPOSE_PROFILES=stream docker compose <files> --env-file /etc/quanttrading/prod.env up -d --wait collector
```

Kiểm tra trong 5 phút:

- `GET /api/v1/ops/stream-health`: `collector.connected=true`, `heartbeat_age_seconds` < 60,
  `redis.entries` > 0, `redis.groups` có group `candle-monitor` (và `paper-bots` chỉ khi
  `QT_BOTS_SOURCE=stream`); series về `live`, `dead_letters=0`.
- `GET /api/v1/ops/alerts`: `collector.heartbeat` chuyển `resolved` sau lượt quét kế tiếp.
- `docker logs quanttrading-collector-1` không lặp lỗi kết nối.

Khi một series ở trạng thái `gap`, lệnh **sàn** của symbol đó bị từ chối `stream_gap` tới khi
collector vá xong; paper không bị chặn bởi cơ chế này.

Tắt lại: `sudo docker compose <files> --env-file /etc/quanttrading/prod.env stop collector`. Cảnh báo
telemetry `collector.heartbeat` sẽ mở lại sau 3 phút, đúng như thiết kế.

Chuyển `QT_MARKET_SOURCE`/`QT_BOTS_SOURCE` sang `stream` là quyết định sau đó, không nằm trong phương án này.

## 5. Nối cảnh báo vận hành qua Telegram (quyết định riêng)

**Hiện trạng:** worker (`backend/telegram.py`, cron mỗi phút) gửi lệnh bot, lệnh bị từ chối, dừng
giao dịch, báo cáo ngày và **mọi thay đổi trạng thái `ops_alerts`** (mở, mở lại, hồi phục) khi có
`QT_TELEGRAM_BOT_TOKEN` và `QT_TELEGRAM_CHAT_ID` (`docker-compose.yml` truyền sẵn hai biến này):

- Migration `0039_ops_alert_changed_at` thêm `ops_alerts.changed_at`, đặt ở mỗi lần opened/reopened/resolved
  trong `ops_health.record`; một lần quét làm mới alert đang mở không đổi cột này.
- `telegram.alerts()` đọc các dòng có `changed_at` trong cửa sổ con trỏ `(cursor, until]` sẵn có, nên gửi
  lỗi được thử lại ở tick sau và mỗi thay đổi chỉ gửi một lần. Dòng telemetry ghi rõ "(telemetry)" và
  "nến vẫn mới (REST)" để không đọc nhầm thành mất dữ liệu.

Kiểm tra secret có sẵn mà **không in giá trị**:

```sh
sudo grep -c '^QT_TELEGRAM_BOT_TOKEN=.' /etc/quanttrading/prod.env   # phải in 1
sudo grep -c '^QT_TELEGRAM_CHAT_ID=.' /etc/quanttrading/prod.env     # phải in 1
sudo docker compose <files> --env-file /etc/quanttrading/prod.env exec worker \
  python -c "from backend import telegram; print(telegram.configured() is not None)"   # True
```

Không dùng `cat prod.env`, `env`, `printenv`, `docker inspect` hay `docker compose config`: các lệnh này
in giá trị secret. `telegram.send` không log URL chứa token khi lỗi.

Kiểm tra sau khi bật: dừng collector trong mục 4 sẽ tạo một tin "mở" sau khoảng 3 phút và một tin
"hồi phục" khi chạy lại. Chỉ làm khi Lam duyệt kiểm tra vận hành đó.
