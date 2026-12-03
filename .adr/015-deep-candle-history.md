# ADR 015: Deep candle history and date-range backtests

## Status

Accepted.

## Decision

The worker backfills years of closed Binance Spot candles and coin backtests
can run on a chosen date range (`backend/history.py`, `start_time`/`end_time`
on `POST /backtests`).

- A cron job (`backfill_history`, once a minute) spends at most 20 REST
  requests of 1000 bars. Per series it first extends history backwards to a
  target depth (1d 5 years, 4h 3 years, 1h 2 years, 15m 1 year), then asks
  again for every hole inside that depth.
- Progress is the `candles` table itself: the next page ends just before the
  oldest stored bar, and pages are upserted, so a restart resumes and a
  repeated page changes nothing. What the exchange has no bars for (before the
  listing, or an exchange outage) is remembered only in the worker process and
  costs one request per series or hole after a restart.
- Backfilled bars are stored without candle events, like seeded history, so
  bots and the paper executor never act on them.
- `QT_HISTORY_BACKFILL=0` or `QT_MARKET_SYNC_ENABLED=0` turns the job off.
- A date range is UTC Unix seconds, end exclusive, at most 10000 bars of the
  chosen interval. Without a range a run keeps the earlier rule: the latest
  1000 bars, cut to the newest stretch without a hole.
- A ranged run uses every stored bar in the range. Holes the exchange cannot
  fill stay holes; the result's `history` (`first_time`, `last_time`, `bars`,
  `missing_bars`) says what was used, and `GET /candles/coverage` says what is
  stored for a series.
- Walk-forward windows are checked against the bars in the range instead of
  1000. The search-size cap of ADR 014 is unchanged.
- `simulate_coin` reads indicators from one precomputed series instead of
  calling `strategies.signal` on every prefix; decisions are identical and a
  10000-bar run takes under a second.

## Consequences

- The dashboard chart endpoint accepts `limit` up to 10000 so a ranged run's
  candles can be drawn.
- Roughly 600k rows are added for the 10 symbols; the first full backfill
  takes about half an hour of one-minute ticks.
- Orders, bots and exchange access are unchanged.
