# ADR 011: Bot intents, the `paper-bots` stream group and account events

## Status

Accepted. Amends [ADR 006](006-paper-strategy-bots.md) (bots no longer place orders
directly from the minute tick) and builds on
[ADR 009](009-binance-stream-collector.md).

## Decision

A bot decision and its order are two steps joined by a `paper_bot_intents`
row, unique on `(bot_id, exchange, market, symbol, timeframe, open_ts,
action)`.

- **Decide** (`bots.decide`): under the bot's row lock, read the newest
  closed candle in PostgreSQL, advance `last_candle_open_ts`, evaluate the
  strategy and insert the intent. Both the minute tick and the `paper-bots`
  consumer group on `qt:candles:binance:spot` call it, so they deduplicate
  against each other. In the stream path the intent commits in the same
  transaction as the group's processed marker, before `XACK`.
- **Execute** (`bots.execute_intents`): claim one pending intent with
  `FOR UPDATE SKIP LOCKED`, place the order through `trading._place_order`
  (the manual-order risk gate), and commit the order, the bot position, the
  bot event and the intent status together. A crash leaves the intent
  `pending`; a retry cannot place a second order. Intents close as `placed`,
  `rejected`, `expired` (candle older than two intervals) or `cancelled`
  (bot stopped).

A stream event is only a trigger: the bot decides on the newest closed candle
in the database, not on the event payload. Late, duplicated or reordered
events therefore cannot make a bot trade an old candle, which also covers the
relay re-publish ordering noted in the Third PR review.

`QT_BOTS_SOURCE=stream` makes the collector run the `paper-bots` group. The
minute tick always runs the same decide/execute functions as a fallback.

Dashboard events are Server-Sent Events from `GET /api/v1/events`, proxied by
the BFF at `/api/events` with the session cookie. They carry no account data,
only a name (`ready`, `order.updated`, `order.filled`, `bot.event`,
`risk.halted`), and the UI refetches through the existing routes.

## Differences from the roadmap

- No separate `strategy_worker.py` or `paper_executor.py` process: the
  handler and executor live in `backend/bots.py` and run inside the collector
  and the ARQ worker, which keeps one deployment unit fewer.
- No `SKIPPED` bot event on a gap: the bot does not advance past the candle
  and logs a warning, so it evaluates that candle once the series is live
  again instead of dropping it.
- No `qt:notify:<username>` Redis stream and no `Last-Event-ID` replay.
  Events are derived by comparing committed PostgreSQL state once a second,
  and every (re)connect starts with `ready`, on which the client refetches.
  Nothing has to be published by each writer and nothing can be missed, at
  the cost of one small query per second per open dashboard.

## Consequences

- An order appears up to one event-loop pass after the candle closes in
  stream mode, and within a minute in cron mode.
- An intent whose execution keeps failing stays `pending` until its candle
  is two intervals old, then expires.
- The event stream ends after ten minutes; `EventSource` reconnects.
