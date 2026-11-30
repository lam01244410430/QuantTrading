# Database schema

Source of truth: [Alembic revisions](../../backend/migrations/versions) `0001_synthetic_slice` → `0002_synthetic_paper` → `0003_candle_dead_letters` → `0004_paper_fill_fee`. Columns below are non-null unless marked nullable; `timestamptz` is a timestamp with time zone. Compose runs `alembic upgrade head` and then `backend.seed`.

| Table | Columns and constraints |
| --- | --- |
| `admins` | `username varchar(128)` PK; `password_hash varchar(128)`. |
| `admin_sessions` | `id varchar(64)` PK (digest of JWT session ID); `username varchar(128)` → `admins.username` (cascade delete); `expires_at timestamptz` (indexed). |
| `candles` | Composite PK `exchange varchar(32), market varchar(32), symbol varchar(16), timeframe varchar(8), open_ts timestamptz`; `open, high, low, close, volume numeric`; `is_closed boolean`; `signal smallint`. TimescaleDB hypertable partitioned by `open_ts`. |
| `backtest_runs` | `id uuid` PK; `username varchar(128)` → `admins.username` (cascade delete); `status varchar(12)`; `created_at timestamptz DEFAULT now()`; nullable `started_at timestamptz`; `request jsonb`; nullable `result jsonb, error varchar(64)`. Index `(username, created_at, id)`. |
| `candle_outbox` | `id uuid` PK; `exchange varchar(32), market varchar(32), symbol varchar(16), timeframe varchar(8), open_ts timestamptz` jointly unique (matching candle identity, not a SQL FK); nullable `published_at timestamptz`. |
| `processed_candle_events` | `event_id uuid` PK and FK → `candle_outbox.id`. |
| `paper_orders` | `event_id uuid` PK and FK → `candle_outbox.id`; `side varchar(4)` constrained to BUY/SELL; `signal_time timestamptz`; `quantity numeric` constrained > 0. |
| `paper_fills` | `order_id uuid` PK and FK → `paper_orders.event_id`; `fill_time timestamptz`; `price numeric` constrained > 0; `fee numeric`, backfilled before enforcing non-null in `0004`. |
| `candle_dead_letters` | Composite PK `stream varchar(128), message_id varchar(64)`; nullable, indexed `event_id uuid` (no FK); `error_code varchar(32)`; `deliveries integer`; `recorded_at timestamptz DEFAULT now()`. |

An outbox event can be processed without generating an order; an order can exist without a fill. Redis carries delivery and job state, not the canonical record of a fill or a backtest result.
