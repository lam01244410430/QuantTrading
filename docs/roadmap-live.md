# Roadmap: from REST polling to streamed paper bots and gated live trading

**Status:** Phases 1, 2 and 3 are implemented (see their "As implemented"
sections). Phase 4 is also implemented through follow-up ADRs for the Spot
testnet, opt-in capped manual mainnet orders, and capped walk-forward-approved
mainnet bots; production venue selection remains configuration-controlled and
rotation/composite live trading is not implied. Each phase
lands as its own PR, continuing the "First PR / Second PR" sequence in
[architecture](architecture.md), and updates that file, an ADR, `.memory/`
and `logs/session-history.md` in the same PR.

Order: **Phase 1 → Phase 2** first (data foundation and simulation fidelity),
then **Phase 3 → Phase 4**. Phase 4 places real orders and needs separate,
written owner approval before any code is merged
([architecture § Production gates](architecture.md#production-gates-and-hosting-not-provisioned)).

| Phase | PR | Theme | Real orders? |
| --- | --- | --- | --- |
| 1 | Third PR | Persistent Binance market streams | No |
| 2 | Fourth PR | Depth-aware matching, slippage, backtest/paper parity | No |
| 3 | Fifth PR | Bots on the live stream, realtime dashboard events | No |
| 4 | Sixth PR (+ follow-ups) | Exchange adapter, testnet, guarded live trading | Testnet first, live only after approval |

## Baseline (main at `8c57a77`)

| Area | Code | Current behaviour | Gap this roadmap closes |
| --- | --- | --- | --- |
| Market data | `backend/market.py`, `backend/worker.py` | ARQ cron at second 5 polls `/api/v3/klines` for 10 symbols × 6 timeframes (500 bars for new series, 3 otherwise). `is_closed` is inferred as `close_ms < now`. | Clock-inferred closes, up to ~1 min latency, no gap detection, no events for exchange candles. |
| Delivery pipeline | `backend/paper.py` | Candle + `candle_outbox` row in one transaction, relay to Redis Stream `qt:synthetic:candles`, group `paper-strategy`, XAUTOCLAIM after 30 s, dead letter after `MAX_DELIVERIES = 3`, relay republish after 120 s. Synthetic 15m only. | Exchange candles never enter the outbox; no retention or lag monitoring. |
| Manual paper | `backend/trading.py` | MARKET fills at the latest 1m close (rejected if older than 5 min). LIMIT/STOP_LIMIT match against that close and fill at the limit price. Flat 0.1% fee. | Ignores the order book; no slippage, partial fills or maker/taker fees. |
| Bots | `backend/bots.py`, `backend/strategies.py` | Same minute cron evaluates running bots on DB candles and places MARKET orders through `trading._place_order` (risk gated). | Runs on a poll, not on close events; no intent-level idempotency. |
| Backtests | `backend/coin_backtest.py`, `quanttrading/engine.py` | Coin runs fill at the next bar open, no slippage. The canonical engine raises `E101_INSUFFICIENT_CASH`, signals are `0/1` only (`E016_BAD_SIGNAL`). | Backtest and paper fill semantics differ, so their results are not comparable. |
| Metrics | `backend/metrics.py` | `return_pct`, `max_drawdown_pct`, `sharpe`, `round_trips`, `win_rate`, `exposure_pct`, `buy_hold_return_pct` already exist for dashboard results. `quanttrading/report.py` (offline HTML) shows none of them. | No Sortino; the offline CLI has no metrics. |
| Risk | `paper_risk_settings` | Per-admin max order notional, max position %, daily loss limit, aggregate hedge margin cap, halt/resume. | No global kill switch, no exposure cap across symbols, nothing for real orders. |

## Phase 1 — Persistent market streams (Third PR)

**Goal:** a collector process keeps one multiplexed WebSocket per exchange,
persists candles using the exchange's own close flag, repairs gaps over REST,
and publishes closed-candle events through the existing outbox/Streams path.

### Collector

- New module `backend/collector.py`, entry point
  `python -m backend.collector`, and a single-replica Compose service
  `collector` (same image as `worker`). One process per exchange; Binance is
  the only exchange today.
- One combined-stream connection to `QT_BINANCE_WS_URL` (default
  `wss://data-stream.binance.vision/stream`, the market-data-only host; the
  REST equivalent is already used because `api.binance.com` returns HTTP 451
  from some regions). 10 symbols × 6 timeframes = 60 `<symbol>@kline_<tf>`
  streams on one socket.
- `is_closed` comes only from the kline payload's close flag (`k.x`). The
  local clock is never used to decide that a bar closed. `parse_klines` keeps
  its clock rule only for the REST backfill of the newest (possibly open) bar.
- Open-bar updates upsert the candle at most once per second per series
  (`QT_COLLECTOR_OPEN_BAR_FLUSH_MS`, default 1000), so 1m pricing for manual
  paper orders stays fresh without a write per tick.
- Reconnect with jittered exponential backoff (1 s → 60 s). Binance closes
  connections after 24 h; treat that as a normal reconnect. Every reconnect
  runs the gap backfill below before the series resumes.

### Gap backfill and reconciliation

- New table `market_series_state`
  `(exchange, market, symbol, timeframe)` → `status`
  (`backfilling | live | gap`), `last_closed_open_ts`, `updated_at`.
- On startup and each reconnect, every series goes to `backfilling`. The
  collector pages `/api/v3/klines?startTime=` (≤ 1000 bars per page) from
  `last_closed_open_ts + interval` up to now, writing bars in ascending order.
  New series still seed 500 bars.
- While a series is `backfilling`, its WebSocket messages are buffered and
  applied after the backfill, so closed bars are persisted in order.
- After backfill the collector checks contiguity of the last N bars
  (`QT_GAP_CHECK_BARS`, default 500). A hole that REST cannot fill leaves the
  series in `gap`. Consumers must not evaluate a strategy on a `gap` series
  ("do not silently run a strategy on a known gap").

### Reuse of the existing delivery path

- Keep the candle identity `(exchange, market, symbol, timeframe, open_ts)`
  and the `candle_outbox` unique constraint unchanged.
- Move `save_candle` (candle upsert + outbox insert in one transaction, closed
  bars immutable) from `backend/paper.py` into a shared module so the
  collector, backfill and synthetic replay use one implementation.
- Outbox rows are written only for timeframes that have consumers
  (`QT_STREAM_OUTBOX_TIMEFRAMES`, default `15m,1h,4h,1d`, about 1,270 rows per
  day for 10 symbols). 1m bars are persisted but not published.
- The relay routes rows to a stream per source: `qt:candles:binance:spot` for
  exchange rows, `qt:synthetic:candles` unchanged for replay. Today
  `relay_next` selects any outbox row, so routing must land before exchange
  rows are written.
- `processed_candle_events` becomes per consumer group (add `consumer_group`
  to the primary key, backfilled as `paper-strategy`), so several groups can
  process the same event idempotently. Dead letters keep
  `MAX_DELIVERIES = 3` and the existing `candle_dead_letters` table.
- A minimal `candle-monitor` group consumes `qt:candles:binance:spot`,
  records `processed_at`, and acknowledges. It proves the path end to end and
  feeds the lag metrics before bots move over in Phase 3.
- `scheduled_market_tick` keeps polling REST unless `QT_MARKET_SOURCE=stream`
  (default `rest` in this PR); limit matching, equity snapshots and bots keep
  running from the cron either way.

### Retention

- Redis 7.4 trimming does not respect pending entries, so the relay trims
  with `XTRIM <stream> MINID ~ <id>`, where the ID is the minimum of: the
  oldest pending ID of every group, every group's last-delivered ID, and
  `now - QT_STREAM_RETENTION_HOURS` (default 72). Trimming stops entirely while
  an active expected consumer group is missing, because that group would be
  recreated at `0-0` and still needs every existing entry. A hard cap
  `QT_STREAM_MAX_ENTRIES` (default 100,000) raises an alert and pauses relay;
  it never trims unprocessed work.
- PostgreSQL stays authoritative: the slow recovery sweep runs after
  `QT_STREAM_REPUBLISH_SECONDS` (default 900), but republishes only when the
  recorded `candle_outbox.stream_message_id` is missing or a consumer-group
  cursor passed it without a pending delivery. Ordinary consumer lag is not
  recovery evidence. Pre-migration rows without an id use the conservative
  empty-stream/unknown-lag fallback.
- Outbox rows processed by every group and older than
  `QT_OUTBOX_RETENTION_DAYS` (default 30) are pruned for exchange sources only;
  synthetic rows are referenced by `paper_orders` and are kept.

### Monitoring

- New timestamps: `candle_outbox.created_at` and
  `processed_candle_events.processed_at`.
- Measured stages, p50/p95/p99 over a rolling 24 h window (PostgreSQL
  `percentile_cont`):
  candle close → persisted, persisted → published (relay lag),
  published → processed (consumer lag).
- Live Redis view: `XINFO GROUPS` `lag` and `pending`, oldest pending age.
- Dead letters per active consumer group are ops alerts: monitor dead letters are
  telemetry warnings; `paper-bots` dead letters are process-critical when bots
  consume the stream because those events were permanently skipped. Stream health
  also returns the newest 20 dead-letter rows (group, message/event id, error,
  deliveries and recording time) so remediation starts from evidence rather than
  a bare count.
- Gap counters: series in `gap`, bars repaired by backfill, reconnects.
- Exposed as authenticated `GET /api/v1/ops/stream-health` (BFF route plus a
  small status panel) and a structured log line per minute. Thresholds are set
  from measured baselines; example timings are not guarantees.

### As implemented (Third PR)

- The collector is an opt-in Compose service (`COMPOSE_PROFILES=stream`),
  because the Compose backend tests assert on Binance candle rows and a live
  writer would make them nondeterministic.
- Continuity is enforced by a per-series cursor instead of a look-back check:
  a closed bar is emitted only when it is exactly one interval after the last
  emitted bar, so `QT_GAP_CHECK_BARS` does not exist. A missing bar pauses the
  series, pages REST from the cursor and replays buffered messages.
- REST has no close flag. A REST bar counts as closed only when the exchange
  returned a later bar after it; the newest bar stays open until the
  WebSocket closes it. The collector never uses the local clock for closure.
- A hole REST cannot fill leaves the series in `gap`: later bars are stored
  for charts but emit no events. It is retried on reconnect and every
  `QT_COLLECTOR_GAP_RETRY_SECONDS` (default 300). An operator can accept the
  loss with `python -m backend.collector --accept-gaps`, then restart.
- The cron paper bots skip a series while its state is `gap`.
- `candle_dead_letters` also gained `consumer_group` in its primary key, so
  one group's quarantine does not acknowledge another group's message.
- Seeded history (first 500 bars of a new series) emits no events.
- `close_to_persisted` includes bars repaired by backfill, so it rises after
  an outage.

### Exit criteria

- Compose tests with a fake WebSocket server: close flag only, duplicate
  closed messages create one outbox row, reconnect triggers backfill, a hole
  REST cannot repair leaves the series in `gap`, trimming keeps pending
  entries, per-group dedupe, stream-health percentiles.
- Migration upgrade/downgrade, OpenAPI regenerated, ADR 009 (stream collector
  for Binance candles; amends ADR 005).

## Phase 2 — Realistic matching and backtest parity (Fourth PR)

**Goal:** paper fills and backtests use one execution model, so a strategy's
backtest and its paper run can be compared.

### Shared execution model

- New stdlib-only module `quanttrading/execution.py` (importable by the
  offline engine and the backend):
  - `FeeModel(maker_rate, taker_rate)`; defaults stay 0.001/0.001.
  - `SlippageModel`: `none` (default), `fixed_bps`, `volume_share`
    (adverse bps scaled by order notional ÷ bar quote volume, for backtests),
    `depth` (order-book walk, for paper).
  - `fill(side, quantity, limit, book_or_bar) → [(price, qty, liquidity)]`
    returning partial fills.

### Paper matching (`backend/trading.py`)

- Use the depth snapshot from `LIVE_ENDPOINTS["depth"]` (cached 2 s in
  Redis). Snapshots older than `QT_PAPER_DEPTH_MAX_AGE_S` (default 5) are not
  used: MARKET rejects with `depth_unavailable`, resting orders wait.
- MARKET BUY walks asks, SELL walks bids; the fill price is the VWAP of the
  consumed levels plus the configured slippage.
- LIMIT/STOP_LIMIT: the marketable part walks the book up to the limit price
  (taker fee); the rest rests and fills at the limit price only when the
  opposite best price trades through it (maker fee). STOP_LIMIT triggers keep
  using the latest 1m price.
- Virtual orders do not remove real liquidity, so each pass may use at most
  `QT_PAPER_DEPTH_PARTICIPATION` (default 0.25) of the displayed quantity per
  level; the remainder stays open as a partial fill.
- Schema: `paper_trade_orders.filled_quantity`, status
  `partially_filled`, and a new `paper_trade_fills` table
  `(order_id, seq, price, quantity, fee, liquidity, filled_at)`. Reservations
  are released per fill.

### Offline engine (`quanttrading/engine.py`, `quanttrading/report.py`)

- New `ExecutionConfig` with `slippage_bps` (default 0) and
  `on_insufficient_cash = "raise" | "reject"` (default `raise`). With `reject`
  the attempted fill is recorded as rejected, the position is unchanged, and
  the summary gains `rejected_orders`.
- Defaults must keep `fills.csv`, `equity.csv` and `summary.json`
  byte-identical to the `OUTPUT_SHA` golden checksums in
  `tests/test_backtest.py`.
- Short and partial target sizing (signals other than `0/1`) needs a new
  contract version (`ohlc-signal/v3`) with its own validation codes;
  `ohlc-signal/v2` and `E016_BAD_SIGNAL` stay unchanged.
- Move the pure metric maths from `backend/metrics.py` into
  `quanttrading/metrics.py`, add `sortino` (and keep existing Sharpe,
  win rate), and render a Metrics section in `report.html`. Metrics go into a
  new optional `metrics.json` so existing output checksums do not change.

### Parity

- `coin_backtest.simulate_coin` and paper bots call the same execution model.
  Backtests fill at the next bar open with `fixed_bps`/`volume_share`
  slippage; paper fills use the live book. Each result records its
  `execution_model` so differences are labelled.
- Parity test: replay a stored candle window through the bot path with a fake
  book equal to the next open and compare fills with the backtest.

### Exit criteria

- Golden offline checksums unchanged; new unit tests for book walking,
  participation caps, partial fills, maker/taker fees, `reject` mode,
  Sortino; Compose trading tests; migration up/down; OpenAPI and API contract
  updated; ADR 010.

### As implemented (Fourth PR)

- `quanttrading/execution.py` (`FeeModel`, `SlippageModel`, `walk_book`,
  `resting_fill`, `bar_fill`, `totals`, `vwap`) and `quanttrading/metrics.py`
  (Sharpe, Sortino, win rate) are stdlib-only and used by the offline CLI,
  `backend/coin_backtest.py`, `backend/metrics.py` and `backend/trading.py`.
- Paper orders fill against the public depth snapshot (2 s Redis cache, 20
  levels). MARKET and marketable LIMIT orders walk the book as taker; a
  resting order fills at its limit as maker once the opposite side trades
  strictly through it; a STOP_LIMIT that has just triggered reaches the book
  as taker. Each pass uses at most `QT_PAPER_DEPTH_PARTICIPATION` (0.25) of a
  level. MARKET orders the capped book cannot fill completely are rejected
  with `409 insufficient_liquidity`; without a two-sided snapshot MARKET is
  `503 depth_unavailable` and resting orders wait.
- Fees and slippage: `QT_PAPER_MAKER_FEE_RATE`, `QT_PAPER_TAKER_FEE_RATE`
  (0.001 each) and `QT_PAPER_SLIPPAGE_BPS` (0, taker fills only, never past
  the limit).
- Migration `0011_paper_fills`: `filled_quantity`, status `partially_filled`,
  table `paper_trade_fills`; `GET /api/v1/paper/orders/{id}/fills`.
- Offline CLI: `--slippage-bps`, `--on-insufficient-cash {raise,reject}`,
  `--metrics` (writes `metrics.json`), `--periods-per-year`. Defaults keep
  `fills.csv`, `equity.csv` and `summary.json` byte-identical.
- Coin backtests accept `slippage_bps` and report `execution_model`
  (`next_open` or `next_open+fixed_bps:N`) and `sortino`.
- Differences from the plan: there is no separate
  `QT_PAPER_DEPTH_MAX_AGE_S` (the 2 s cache TTL bounds snapshot age); only
  `none`, `fixed_bps` and `volume_share` slippage exist for bars; the
  `ohlc-signal/v3` short/fractional contract is not started; the parity test
  compares backtest fills with paper taker fills on a one-level book at the
  next open rather than replaying through the HTTP API.

## Phase 3 — Automated strategies on the live stream (Fifth PR)

**Goal:** bots react to closed-candle events from Phase 1 instead of the
minute cron, with idempotent intents, and the dashboard updates in real time.

### Strategy worker and paper executor

- `backend/strategy_worker.py`: consumer group `paper-bots` on
  `qt:candles:binance:spot`. For each event it loads running bots for that
  series, checks `market_series_state.status = live` and contiguous warmup
  history, then evaluates `strategies.signal`.
- On a `gap` series the event is acknowledged with a `SKIPPED` bot event
  (`candle_gap`); bots never trade on a known gap.
- New table `paper_bot_intents` with a unique key
  `(bot_id, exchange, market, symbol, timeframe, open_ts, action)`. The
  intent and the per-group processed marker commit in one transaction before
  `XACK`.
- Paper executor (`backend/paper_executor.py`): claims pending intents with
  `FOR UPDATE SKIP LOCKED`, places the order through
  `trading._place_order` (same risk gate as manual orders), and stores the
  `order_id` on the intent. Retries cannot create a second order.
- `run_paper_bots` writes the same intents, so cron and stream paths
  deduplicate against each other during the switch. `QT_BOTS_SOURCE=cron|stream`
  selects the active path; the cron path is removed after one stable release.
- Baseline rules from ADR 006 stay: create/start baselines the newest closed
  candle, halt stops bots, resume does not restart them.

### Dashboard events

- FastAPI `GET /api/v1/events` (Server-Sent Events, bearer auth, scoped to the
  signed-in admin) and a BFF route that proxies it with the session cookie;
  the browser never talks to FastAPI directly.
- Notifications go to a per-user Redis Stream `qt:notify:<username>` (capped
  with `MAXLEN ~ 1000`) and resume with `Last-Event-ID`. Event types:
  `bot.event`, `order.updated`, `order.filled`, `risk.halted`.
- The UI keeps its current polling as a fallback and refetches state after
  a reconnect; events only trigger refreshes. Check Caddy and
  `web/server.mjs` for streaming flush and idle timeouts.

### Exit criteria

- Measured candle close → persisted paper fill p50/p95/p99; duplicate
  delivery, crash between intent and order, and gap-skip tests; BFF event
  route tests; ADR 011.

### As implemented (Fifth PR)

- `paper_bot_intents` (migration `0012_paper_bot_intents`) with the unique
  identity above. `bots.decide` writes intents from both the minute tick and
  the `paper-bots` group (`streams.consume_bots`, run by the collector when
  `QT_BOTS_SOURCE=stream`); `bots.execute_intents` claims them with
  `FOR UPDATE SKIP LOCKED` and commits order, position, bot event and intent
  status together.
- A bot always decides on the newest closed candle in PostgreSQL, so
  duplicated, late or reordered stream events are harmless.
- `GET /api/v1/events` and the BFF route `/api/events` send refresh hints;
  the Trade view refetches on them and keeps polling.
- Differences from the plan (no separate worker processes, no `SKIPPED`
  event, no Redis notify stream or `Last-Event-ID` replay, no latency
  percentile test) are recorded in
  [ADR 011](../.adr/011-stream-bots-and-account-events.md).

## Phase 4 — Live trading (Sixth PR and follow-ups; owner approval required)

**Gate:** written owner approval; Phases 1–3 running in production with
stream-health thresholds met; an ADR approved before merge. The owner must
confirm that the hosting region and the Binance account jurisdiction permit
API trading. Until then, the boundary in
[architecture](architecture.md#production-gates-and-hosting-not-provisioned)
stays: no exchange credentials, no testnet or live orders.

### Exchange adapter (`backend/exchange.py`)

- `ExchangeAdapter` protocol: `place_order`, `cancel_order`, `get_order`,
  `open_orders`, `balances`, `my_trades`, `user_stream()`, `exchange_info()`.
  A `PaperAdapter` wraps the existing paper path so bots and the desk use one
  interface.
- `BinanceSpotAdapter`: signed REST (HMAC-SHA256 or Ed25519), `recvWindow`,
  server-time offset sync, user data stream for `executionReport`, REST
  polling fallback. Honour `X-MBX-USED-WEIGHT` / order-count headers and back
  off on 429/418.
- `newClientOrderId` is derived from the intent ID, so a retry after a
  timeout queries the order instead of submitting it again.
- Validate `LOT_SIZE`, `PRICE_FILTER` and `NOTIONAL` filters from
  `exchangeInfo` before submission.
- `QT_EXCHANGE_MODE=paper | testnet | live` (default `paper`). Testnet uses
  `https://testnet.binance.vision`. Live also requires the exact acknowledgement
  `QT_LIVE_TRADING=real-money`, a per-user enable flag, and no active kill
  switch.
- Live orders and fills use separate tables (`live_orders`, `live_fills`),
  as paper uses tables separate from replay.

### Credentials

- API keys: trade permission only, withdrawals disabled, IP-restricted to the
  host's egress IP.
- Stored encrypted (AES-256-GCM) with a master key from the secret store
  (AWS SSM Parameter Store SecureString / KMS), or from env for a single-admin
  host. Write-only API; keys are never returned or logged.

### Risk guardrails (required before any real order)

- Extend `paper_risk_settings` (or a sibling `live_risk_settings` with the
  same shape): `max_position_notional_usdt`, `max_total_exposure_usdt`,
  `max_open_orders`, existing `daily_loss_limit_usdt`, `live_enabled`.
- Global `trading_controls` row: `global_halt`, `reason`, `set_by`, `set_at`.
- One pre-trade check function for paper and live: halt flags, symbol
  allowlist, per-order and per-position notional, total exposure, daily loss,
  price band against the current mid (`QT_MAX_PRICE_DEVIATION_PCT`), exchange
  filters.
- Kill switch, per user and global: rejects new orders, cancels open
  exchange orders per symbol, stops bots. Flattening positions is a separate,
  confirmed action.
- Automatic halt when the stream is unhealthy for a traded series, the
  reconciliation job finds a break, or the exchange adapter keeps failing.

### Reconciliation

- ARQ job every minute and at startup: compare internal open orders, fills
  and balances with `openOrders`, `myTrades` and account balances. The exchange
  is the source of truth for live state.
- Breaks go to `reconciliation_breaks`; a break above
  `QT_RECONCILE_TOLERANCE` halts that user and notifies the dashboard.

### Security model

- Keep: the BFF overwrites `X-Forwarded-For` with the socket peer,
  `QT_TRUSTED_PROXY_CIDRS` trusts only the BFF, login throttle with
  fail-closed Redis, Uvicorn `--no-proxy-headers`, CSRF checks on BFF
  mutations.
- Add: Redis rate limits on order and cancel endpoints per user (reuse the
  `backend/login_throttle.py` pattern), password re-confirmation for enabling
  live mode and changing keys, and an append-only `audit_log` for every live
  mutation.

### Disclaimers and UI

- Update the `README.md` and `DESIGN.md` disclaimers in the PR that enables
  testnet, and again for live. Until then they keep saying no orders are
  placed.
- The trade view shows a persistent PAPER / TESTNET / LIVE mode indicator
  using `DESIGN.md` tokens.

### Rollout

1. Adapter, credentials, guardrails and reconciliation behind
   `QT_EXCHANGE_MODE=testnet`; soak on testnet with bots.
2. Live with minimal limits for the owner account only.
3. Raise limits after reconciliation has run clean for an agreed period.

## Cross-cutting per PR

- Update [architecture](architecture.md), [API contract](api-contract.md)
  and `backend/openapi.json` when schemas change, plus a numbered ADR,
  `.memory/` and `logs/session-history.md`.
- Compose backend tests, root `pytest` (offline golden checksums), web
  typecheck/Vitest/build where affected, and migration upgrade → downgrade →
  upgrade.
- Deploy and verify on the AWS host after merge, with a PostgreSQL backup
  first ([deploy guide](deploy-aws.md)).
