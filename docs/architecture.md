# QuantTrading architecture and rollout

## First PR: local, synthetic vertical slice

Next.js App Router (browser and same-origin BFF) → private FastAPI →
PostgreSQL with the TimescaleDB extension. Durable admin sessions, backtest
runs/results and candles live in PostgreSQL, not SQLite or the frontend
filesystem. The BFF owns its HttpOnly cookie and forwards a bearer JWT.
Charts use TradingView Lightweight Charts to render candles, markers at
simulated fill timestamps and equity/PnL. See the [API contract](api-contract.md).

Local Compose provides FastAPI, TimescaleDB, Redis and the ARQ worker. ARQ
queues backtests rather than running them on API requests; the worker uses
the canonical offline Python engine read-only. Seeded synthetic data only.
The canonical fixture and its standalone Python CLI are unchanged. No
collector/strategy/executor, schedules, external data feeds, account
registration, billing, credential collection, or exchange connections were
part of the first slice.

## Second PR: synthetic replay and paper execution

The on-demand local stages are `replay → relay → strategy → execute`.
The collector uses only the fixture-derived 15m series, backfills gaps from
that same source, and writes a unique close event alongside each candle in
one PostgreSQL transaction. A restarted relay retries unpublished rows and
republishes rows still neither processed nor quarantined after 120 seconds
(configurable with `relay --relay-ack-timeout`). Duplicates carry the same
event ID. Redis uses AOF with one-second fsync; the outbox retry covers
stream writes lost before fsync. The Redis Streams group reclaims
entries idle for at least 30 seconds. The strategy commits its processed
event ID and optional one-unit paper order atomically before acknowledging.
Invalid events do not stop later deliveries. After three deliveries by
default (configurable with `strategy --max-deliveries`), the consumer
records their error code in PostgreSQL before acknowledging them.
The executor fills at the next replayed bar's open, or leaves the order
unfilled if that bar is absent; reruns cannot create a second fill.
There is no external feed or order submission, user bot configuration,
background schedule, or candle stream connection to the dashboard.

## Owner-approved addition: public Binance data and manual paper trading

The current worker polls Binance's unsigned Spot kline endpoint via
`QT_BINANCE_API_URL` (default `https://data-api.binance.vision`) for the
allowlisted USDT symbols at 1m, 15m, 1h, 4h, 1d and 1w. A minute cron runs at
second 5, syncs at most five series concurrently unless
`QT_MARKET_SYNC_ENABLED=0`, then matches paper orders. New series request 500
bars and existing series request 3. Closed
candles are immutable on conflict; exchange candles are stored as
`binance/spot`, are visible with the latest open bar, and never enter the
synthetic replay outbox. Market summaries and price reads use PostgreSQL; the
HTTP request path does not call Binance.

The browser uses the same-origin BFF for market selection, candles, public
depth/trades/ticker, virtual account-scoped MARKET/LIMIT/STOP_LIMIT orders,
balances and history. The 0.1% fee is
charged in USDT; math uses Decimal and 8-place quantization. Orders fill against
the public depth snapshot through the shared `quanttrading/execution.py`
model: MARKET and marketable LIMIT orders walk the book as taker, using at
most 25% of each level per pass; resting orders fill at their limit as maker
once the opposite side trades through it, and may be `partially_filled`.
STOP_LIMIT orders trigger on the latest 1m close and then reach the book as
taker. Every execution is a `paper_trade_fills` row. This is simulated
matching on displayed liquidity, not an execution guarantee
([ADR 010](../.adr/010-realistic-execution.md)). `paper_balances` and `paper_trade_orders` are separate
from replay's `paper_orders` and `paper_fills`.

Dashboard backtests now support historical Binance Spot coin simulations
alongside SYNTH. The canonical offline engine, fixture and synthetic result
semantics remain SYNTH-only and unchanged.

## Later PRs: persistent exchange streams and automated strategies

The following stream-and-bot design is future work; this feature uses REST
polling and a manual paper desk only. It is delivered as Phase 1 (streams)
and Phase 3 (bots) of the [live roadmap](roadmap-live.md); see the planned PR
sequence below.

Three independent processes: market-data collector → strategy worker →
**paper executor**. The collector maintains one multiplexed WebSocket per
exchange for subscribed 15m streams where supported and uses the exchange's
explicit close flag, not an inference from the local clock. It will use REST
gap backfill on startup/reconnect and reconciles missing bars before
resuming strategy processing for an affected series.

Persist candles in PostgreSQL/TimescaleDB with unique identity
`(exchange, market, symbol, timeframe, open_ts)`. In the transaction that
commits the closed candle, insert a unique outbox row for that candle
identity. A relay publishes new unpublished candle-closed events to Redis
**Streams** in open-time batches, not Pub/Sub. A crash between publish and
marking the outbox sent can deliver duplicates, so consumers persist
deduplication alongside their side effects, then acknowledge. Consumer-group
pending entries provide retry; exchange relays record the latest Redis Stream
message id on the outbox row, so the slow recovery sweep can republish only
when that entry is missing or a group cursor passed it without a pending
delivery. Consumer lag alone does not amplify the stream. Legacy rows without
an id require positive loss evidence (empty stream or unknown group lag).
Relay pauses at the configured stream-entry ceiling; PostgreSQL retains the
unpublished backlog safely. Use consumer groups, pending-message recovery,
and, before a persistent external feed, configure safe stream retention
and monitor relay lag and missed gaps. The local replay has a finite source
and does not trim pending work. Redis can
cache 200 recent closed candles per series; PostgreSQL is authoritative and
repairs cache misses. Do not silently run a strategy on a known gap.

The strategy worker evaluates active bots for the series against closed
candles and emits idempotent paper-order intents (identified by bot, candle
identity, and action). The paper executor persists order/fill outcomes
idempotently; retries cannot simulate duplicate executions. Notifications
can then update the dashboard through an authenticated BFF-mediated event
connection. ARQ's backtest queue is independent of the candle Streams.

Measure candle persistence, outbox and consumer lag, strategy computation,
and time to persisted paper fill with p50/p95/p99 and replay metrics.
Example 15-minute timings or exchange proximity are not guarantees.

## Planned PR sequence

The Third, Fourth and Fifth PRs are implemented; the later ones are planned only. Details, tables
and exit criteria are in the [live roadmap](roadmap-live.md). Phase 2 comes
next; Phase 4 needs separate owner approval.

- **Third PR (Phase 1, implemented): persistent market streams.** See
  [ADR 009](../.adr/009-binance-stream-collector.md). The opt-in Compose
  service `collector` (`COMPOSE_PROFILES=stream`, `python -m
  backend.collector`) runs alongside REST polling until
  `QT_MARKET_SOURCE=stream` turns polling off. A `collector` process
  keeps one combined Binance WebSocket, uses the kline close flag, backfills
  gaps over REST on startup/reconnect and marks unrepairable series as `gap`.
  It reuses `save_candle`, `candle_outbox`, Redis Streams consumer groups and
  `MAX_DELIVERIES = 3` dead letters, routes exchange events to
  `qt:candles:binance:spot`, trims streams only below every active group's pending
  or unread work (and not at all while an expected group is missing), and reports
  relay/consumer lag p50/p95/p99 plus the newest dead-letter rows needed for
  remediation.
- **Fourth PR (Phase 2, implemented): realistic matching and parity.** A shared stdlib
  execution model (`quanttrading/execution.py`) adds maker/taker fees,
  slippage and order-book walking with partial fills for paper orders,
  `reject` handling for `E101_INSUFFICIENT_CASH`, and Sortino. Default
  offline outputs stay byte-identical; short/fractional signals need
  `ohlc-signal/v3`.
- **Fifth PR (Phase 3, implemented): bots on the stream.** A `paper-bots` consumer group
  (enabled with `QT_BOTS_SOURCE=stream`; the minute tick stays as fallback)
  writes idempotent intents keyed by bot, candle identity and action; a paper
  executor places them through the shared risk gate. The dashboard receives
  authenticated Server-Sent Events through the BFF.
- **Sixth PR (Phase 4, testnet part): implemented.** `backend/exchange.py`
  (signed Binance Spot REST, testnet host only) and `backend/live.py`
  (pre-trade risk gate, per-user and global kill switches, reconciliation,
  order rate limit, audit log), per [ADR 012](../.adr/012-testnet-exchange-orders.md).
  `QT_EXCHANGE_MODE` defaults to `paper`; `live` needs `QT_LIVE_TRADING=real-money`.
- **User-data stream:** in sandbox mode the worker keeps one WebSocket API
  subscription (`backend/user_stream.py`, `userDataStream.subscribe.signature`)
  and applies each `executionReport` to `live_orders`/`live_fills` as it
  arrives. It never halts or records breaks; a dropped connection reconnects
  with backoff and reconciliation fills the gap.
- **Per-user sandbox keys.** A user can store their own sandbox API key
  (`exchange_credentials`, AES-256-GCM under `QT_CREDENTIALS_KEY`, write-only
  API). `backend/credentials.py` picks the adapter per user: the stored key,
  else the key from the environment. Reconciliation, kill switches, bots and
  the user-data stream work per exchange account; repeated failures of a
  user's own key halt that user only.
- **Mainnet (opt-in).** `QT_EXCHANGE_MODE=live` with
  `QT_LIVE_TRADING=real-money` and its own key variables reaches Binance
  mainnet. Manual orders keep a fixed 20 USDT cap per order; walk-forward-
  researched live bots use a fixed 10 USDT entry and 50 USDT total cap under
  ADR 017/020. Enabling or using this path remains a separate owner-approved
  real-money action.
- **Higher caps or strategies without walk-forward support require separate
  owner approval and code review.**

## Production gates and hosting (not provisioned)

Later hosting: Next.js on Vercel; private FastAPI, workers, TimescaleDB and
Redis in Docker Compose on one or two owner-provisioned VPSs. Only the BFF
can reach FastAPI through protected connectivity; databases/Redis remain
private. Validate backups/restore, isolation, secret rotation, resource
limits, monitoring and network latency before rollout. No deploy or VPS
purchase without owner provisioning and approval.

The backend login-throttle gate is implemented and covered by Compose
tests. Redis limits login attempts per peer and across peers and returns
`429` before scrypt when exhausted. The API also caps concurrent login
work at two per process (scrypt uses about 32 MB per attempt) and fails
closed if Redis is unavailable. Keep Uvicorn proxy-header rewriting
disabled so the app sees the socket peer. Forwarded addresses are ignored
unless that peer matches an explicitly trusted proxy CIDR; only trust
proxies that append or replace the header with the real upstream address.
See the [API contract](api-contract.md). This does not authorize hosting.

Before hosting the BFF, configure its backend-facing address as a trusted
proxy in `QT_TRUSTED_PROXY_CIDRS`. Without that setting, all BFF login
requests share the BFF's peer limit. The BFF must overwrite
`X-Forwarded-For` with the real connecting peer address from its socket;
it must not forward the incoming client's header.

Virtual paper execution is the default order behavior. Binance Spot testnet
orders are opt-in (`QT_EXCHANGE_MODE=testnet`, ADR 012). Mainnet orders exist only behind
`QT_EXCHANGE_MODE=live` plus `QT_LIVE_TRADING=real-money` (ADR 013) and are not deployed;
billing remains out of scope and requires separate owner approval and design. The proposed
design for that approval is Phase 4 of the [live roadmap](roadmap-live.md). This
implementation is not an AWS deployment.
