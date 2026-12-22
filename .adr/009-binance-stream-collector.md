# ADR 009: Stream collector for Binance candles

## Status

Accepted. Amends [ADR 005](005-binance-public-market-data-paper-trading.md):
public Binance candles may now also arrive over an unsigned WebSocket.

## Decision

Run one `collector` process per exchange. It keeps a single combined
WebSocket (`wss://data-stream.binance.vision/stream`) for every allowlisted
symbol and timeframe and treats a bar as closed only when the exchange says
so: the kline `x` flag on the socket, or a later bar in a REST page. The
local clock never closes a bar in the collector.

Each series has a cursor in `market_series_state`. A closed bar is applied
only when it is exactly one interval after the cursor; otherwise the series
pauses, pages `/api/v3/klines?startTime=` from the cursor and replays the
buffered socket messages. A hole REST cannot fill leaves the series in `gap`
and emits nothing further until it is repaired or an operator accepts it.

Open bars are mutable previews, not evidence: the WebSocket read loop keeps only
the newest pending open bar in memory and a separate flusher persists the set in
one transaction. Closed bars reuse the candle/outbox transaction. The relay routes
new unpublished outbox rows by `(exchange, market)` to one Redis stream per source
in open-time batches. Relay pauses at the configured stream-entry ceiling rather
than amplifying Redis memory; PostgreSQL keeps the unpublished backlog safely.
Processed events and dead letters are keyed by consumer
group so several groups can consume one event. Consumer-group pending entries are
the retry mechanism; republication of already-published rows is a slower recovery
sweep for Redis loss, not part of hot consumer lag. Retention trims by `MINID`
below every group's pending and unread entries; PostgreSQL stays authoritative.

A WebSocket session must stay up for `QT_COLLECTOR_RECONNECT_STABLE_SECONDS`
(default 60 s) before reconnect backoff resets. Otherwise reconnect sleep grows
exponentially from 1 s to 60 s with the existing 0.5-1.0 jitter, so a session that
receives one message and immediately drops cannot flap at one-second intervals.

The collector is opt-in (`COMPOSE_PROFILES=stream`) and REST polling remains
the default until `QT_MARKET_SOURCE=stream`.

## Consequences

Exchange candles produce ordered, gap-free `candle.closed` events that Phase 3
bots can consume. The stack gains a `websockets` dependency and a long-lived
process to monitor (`GET /api/v1/ops/stream-health`). The product boundary is
unchanged: no exchange credentials, signed endpoints, or testnet/live orders.
