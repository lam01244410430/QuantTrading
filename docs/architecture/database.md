# Database schema

Source of truth: [Alembic revisions](../../backend/migrations/versions), through `0041_candle_outbox_stream_id`. Columns below are non-null unless marked nullable; `timestamptz` is a timestamp with time zone. Compose runs `alembic upgrade head` and then `backend.seed`.

| Table | Columns and constraints |
| --- | --- |
| `admins` | `username varchar(128)` PK; `password_hash varchar(128)`. |
| `admin_sessions` | `id varchar(64)` PK (digest of JWT session ID); `username varchar(128)` → `admins.username` (cascade delete); `expires_at timestamptz` (indexed). |
| `candles` | Composite PK `exchange varchar(32), market varchar(32), symbol varchar(16), timeframe varchar(8), open_ts timestamptz`; `open, high, low, close, volume numeric`; nullable `taker_buy_volume numeric`; `is_closed boolean`; `signal smallint`. TimescaleDB hypertable partitioned by `open_ts`. |
| `funding_rates` | Composite PK `(symbol varchar(16), funding_time timestamptz)`; `rate numeric`. Public USD-M funding prints are inserted idempotently and backfilled independently of candle interval. |
| `backtest_runs` | `id uuid` PK; `username varchar(128)` → `admins.username` (cascade delete); `status varchar(12)`; `created_at timestamptz DEFAULT now()`; nullable `started_at timestamptz`; `request jsonb`; nullable `result jsonb, error varchar(64)`. Index `(username, created_at, id)`. |
| `alpha_studies` | `id uuid` PK; `username varchar(128)` → `admins.username` (cascade delete); `status varchar(12)`; `created_at timestamptz DEFAULT now()`; nullable `started_at timestamptz`; `request jsonb`; nullable `result jsonb, error varchar(64)`. Index `(username, created_at, id)`. Added by migration `0029_alpha_studies`; uses the same queued-job lifecycle as backtests. |
| `candle_outbox` | `id uuid` PK; `exchange varchar(32), market varchar(32), symbol varchar(16), timeframe varchar(8), open_ts timestamptz` jointly unique (matching candle identity, not a SQL FK); nullable `published_at timestamptz`; nullable `stream_message_id varchar(64)` for the latest Redis Stream publication (migration `0041`); `created_at timestamptz DEFAULT now()` (relay-lag origin). Rows are routed by `(exchange, market)` to one Redis stream per source. |
| `processed_candle_events` | Composite PK `event_id uuid` (FK → `candle_outbox.id`), `consumer_group varchar(64) DEFAULT 'paper-strategy'`; `processed_at timestamptz DEFAULT now()`. One row per group and event. |
| `market_series_state` | Composite PK `exchange, market, symbol, timeframe`; `status varchar(12)` constrained to `backfilling`/`live`/`gap`; nullable `last_closed_open_ts timestamptz` (collector cursor: last closed bar applied in order); `updated_at timestamptz DEFAULT now()`. |
| `paper_orders` | `event_id uuid` PK and FK → `candle_outbox.id`; `side varchar(4)` constrained to BUY/SELL; `signal_time timestamptz`; `quantity numeric` constrained > 0. |
| `paper_fills` | `order_id uuid` PK and FK → `paper_orders.event_id`; `fill_time timestamptz`; `price numeric` constrained > 0; `fee numeric`, backfilled before enforcing non-null in `0004`. |
| `paper_balances` | Composite PK `(username varchar(128), asset varchar(16))`; username → admins (cascade); `free numeric >= 0`, `locked numeric >= 0`. Lazily seeded with 10000 USDT. |
| `paper_trade_orders` | `id uuid` PK; `username` → admins (cascade); `symbol varchar(16)`; `side BUY/SELL`; `type MARKET/LIMIT/STOP_LIMIT`; `quantity numeric > 0`; nullable positive `limit_price`, `stop_price`, and `triggered_at`; nullable `bot_id` → `paper_bots.id` (`SET NULL`); prices required by order type; reservation/status/fill fields. Owner/time/id descending listing index. |
| `paper_risk_settings` | `username` PK → admins (cascade); `max_order_notional_usdt numeric > 0 DEFAULT 5000`; `max_position_pct numeric` in `(0,100] DEFAULT 50`; `daily_loss_limit_usdt numeric > 0 DEFAULT 500`; `max_hedge_margin_pct numeric` in `(0,100] DEFAULT 25`; `halted boolean DEFAULT false`; nullable `halted_at`; `updated_at timestamptz DEFAULT now()`. Lazily created per paper account. |
| `paper_account_movements` | `id bigint` PK; unique `event_key varchar(160)`; `username varchar(128)` (no FK); nullable `bot_id uuid`, `order_id uuid` (no FK, so the trace survives bot/order deletion); `occurred_at timestamptz`; `kind varchar(24)` constrained to `spot_settlement`/`hedge_open`/`hedge_funding`/`hedge_close`; `free_delta, locked_delta numeric` (USDT cash deltas actually applied); `fee_usdt numeric >= 0 DEFAULT 0`; versioned `detail jsonb`. Indexes `(username, occurred_at, id)` and `(bot_id, occurred_at)`. Migration `0033`. |
| `paper_equity_snapshots` | Composite PK `(username, day)`; username → admins (cascade); `day date` is the UTC calendar day; `equity_usdt numeric`; `created_at timestamptz DEFAULT now()`. One immutable day-start equity snapshot per user and UTC day. |
| `paper_bots` | `id uuid` PK; `username` → admins (cascade); name, allowlisted symbol, interval, strategy constrained to supported strategies including `composite`, JSONB params, nullable JSONB `signal_spec` (frozen components, decimal-string weights, z-score window and thresholds for A3 composite bots; migration `0031`), JSONB `state` (consensus entry price, voters, last halving; migration `0020`), positive order notional, positive `capital_usdt` (the bot's own paper capital for per-bot accounting, backfilled from order notional; migration `0038`), nullable `risk_pct` in `(0,100]` (volatility sizing; migration `0022`), nullable `research_run_id` → backtest_runs (set null; migration `0023`), running/stopped status, nonnegative position quantity, nullable candle baseline, and timestamps. Index `(username, created_at)`. |
| `paper_bot_events` | `id uuid` PK; `bot_id` → `paper_bots.id` (cascade); candle open time; action BUY/SELL/REJECTED; nullable order ID → `paper_trade_orders.id` (`SET NULL`); nullable detail; creation time. Unique `(bot_id, candle_open_ts)`. |
| `paper_bot_intents` | `id uuid` PK; `bot_id` → `paper_bots.id` (cascade); exchange/market/symbol/timeframe/candle identity; action BUY/SELL; status pending/placed/rejected/expired/cancelled; nullable order ID → `paper_trade_orders.id` (`SET NULL`); nullable detail; nullable `target_notional numeric` and `policy_version varchar(64)` for rotation delta intents (migration `0035`); created/executed timestamps. Unique `(bot_id, exchange, market, symbol, timeframe, open_ts, action)`. |
| `candle_dead_letters` | Composite PK `stream varchar(128), consumer_group varchar(64) DEFAULT 'paper-strategy', message_id varchar(64)`; nullable, indexed `event_id uuid` (no FK); `error_code varchar(32)`; `deliveries integer`; `recorded_at timestamptz DEFAULT now()`. |
| `knowledge_sources` | `id uuid` PK; unique `url text`; nullable `title text`; status constrained to pending/ingesting/ready/failed; nullable `error varchar(64)`, `content_sha256 varchar(64)`, and `embedding_model varchar(128)`; `ingest_generation integer NOT NULL DEFAULT 0`; `chunks_count integer DEFAULT 0`; nullable `last_crawled_at timestamptz`; `created_by` → `admins.username`; `created_at timestamptz DEFAULT now()`. Index `(status,last_crawled_at)`. |
| `knowledge_chunks` | `id uuid` PK; `source_id` → `knowledge_sources.id` (cascade); `ord integer`; `text text`; `embedding vector(768)`; unique `(source_id,ord)`. HNSW embedding index uses `vector_cosine_ops`. |
| `knowledge_queries` | `id uuid` PK; `username` → `admins.username` (cascade); `question text`; `answer text`; `citations jsonb`; `model varchar(128)`; `created_at timestamptz DEFAULT now()`. Index `(username,created_at)`. |
| `training_trades` | Account/sandbox-scoped position and closed round-trip ledger; JSON details hold signal/news snapshots, fill-derived costs, and the lesson. A partial unique index prevents two active records for the same account and pair. |
| `training_orders` | Durable order IDs and settlement state. At most one pending exchange order per training trade. Not part of the manual exchange order mirror. |
| `training_state`, `training_news` | Latest worker status, selected universe, and validated sentiment snapshot, each keyed by sandbox. Added with the ledger in migration `0026_testnet_training`. |
| `ops_alerts` | PK `key varchar(96)` (`collector.heartbeat`, `worker.heartbeat`, `backup.heartbeat`, `stream.consumer_lag`, `stream.outbox_backlog`, `stream.dead_letters.<consumer group>`, `candles.stale.<tf>`, `bot.decision_overdue.<bot id>`), `kind` (`telemetry`/`data`/`process`/`decisions`), `severity` (`warning`/`critical`), `status` (`open`/`resolved`, `resolved_at` set iff resolved), `detail jsonb`, `opened_at`, `last_seen_at`, `reopen_count`. Migration `0037`; written only by `backend/ops_health.py` ([ADR 041](../../.adr/041-ops-alerts.md)). `changed_at` is the last opened/reopened/resolved or material kind/severity-change time (a detail-only refresh does not move it); Telegram and SSE snapshots use it (migration `0039`). |
| `telegram_state` | One row (`id = 1`, migration `0025`): `cursor timestamptz` up to which alerts were sent and `report_day date` of the last daily report. Written only by `backend/telegram.py`. |

The manual Binance paper desk's balance/order tables are independent from synthetic replay's `paper_orders` and `paper_fills`. Binance candles reach `candle_outbox` only through the stream collector, for `QT_STREAM_OUTBOX_TIMEFRAMES`, and are relayed to `qt:candles:binance:spot`, never to the synthetic stream; processed exchange rows older than `QT_OUTBOX_RETENTION_DAYS` are pruned. An outbox event can be processed without generating a replay order; an order can exist without a fill. Redis carries delivery and job state, not the canonical record of a fill or a backtest result.

Migration `0008_paper_bots` adds the bot and event tables, plus nullable
`paper_trade_orders.bot_id` with `ON DELETE SET NULL`.

Migration `0009_knowledge` enables the `vector` extension if needed and adds
the shared knowledge-source library, 768-dimensional embeddings, HNSW cosine
search index, and per-user query history.

Migration `0031_composite_bots` adds nullable `paper_bots.signal_spec` and
allows the `composite` strategy; downgrade deletes composite bots before
dropping the column and restoring the prior strategy constraint.

Migration `0033_paper_account_movements` adds the append-only movement
journal. From that migration onward, every paper balance movement is
journaled in the same transaction as the balance change, under the balance
lock, so per-owner row order matches accounting order and a rollback leaves
no row: spot settlement batches (`spot:{order_id}:{first_seq}-{last_seq}`),
hedge open/close (`hedge_open:`/`hedge_close:{hedge_position_id}`, the
lifecycle ID being uuid5 of bot ID + `opened_ts`), and hedge funding batches
(`hedge_funding:{hedge_position_id}:{watermark_ms}`, recording the prints
used, the pre-clamp amount and the amount actually applied; stop/delete
hedge closes journal with their reason like any other close). The journal
is observe-only: it records amounts the existing settle paths already move
and never changes them. Reserve placement/release (free ↔ locked) is not
journaled; the reconciler audits the free/locked split from open-order
reserves plus open hedge margin. History before `0033` — earlier spot
fills and any hedge opened before journaling, including its margin lock —
has no journal rows and cannot be reconstructed from fills and hedge state
alone; reconciliation of such accounts needs a baseline (balances,
reserves, open hedge, journal marker, checksum) taken at or after the
migration, and bundles carrying only legacy hedge history report a
coverage gap instead of claiming full-account verification.

Migration `0035_rotation_delta_intents` adds nullable `target_notional` and
`policy_version` to paper bot intents. Existing non-rotation and pre-migration
rotation intents keep NULLs and retain their legacy full-position execution
semantics; only newly written rotation delta intents carry target provenance.
