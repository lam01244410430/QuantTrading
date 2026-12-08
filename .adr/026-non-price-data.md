# ADR 026 — Non-price data: taker buy volume and funding rate (Alpha A5)

Status: accepted

## Context

A1–A4 features use only OHLCV. Binance publishes two public series that carry
order-flow and positioning information with deep history:

- Spot klines field 9, taker buy base asset volume (the WebSocket kline field `V`).
- USD-M perpetual funding rates, `GET https://fapi.binance.com/fapi/v1/fundingRate`.
  The history starts on 2019-09-10 for BTCUSDT. The production host can reach it;
  this was checked from the EC2 instance on 2026-12-08.

Open interest history (`/futures/data/openInterestHist`) only serves the latest
30 days: a 2020 `startTime` returns `-1130 parameter 'startTime' is invalid`.
That is too short for walk-forward research, so open interest is **out of scope**.

## Decision

### Storage

- Migration `0030`:
  - adds the nullable column `candles.taker_buy_volume NUMERIC`;
  - creates `funding_rates(symbol VARCHAR(16), funding_time TIMESTAMPTZ, rate NUMERIC NOT NULL, PRIMARY KEY(symbol, funding_time))`.
  - The downgrade drops both.
- `market.parse_klines` stores `taker_buy_volume` from field 9 when the row has at
  least 10 fields, and NULL otherwise. The collector's `parse_kline` stores field `V`.
  Invalid values (non-finite, negative, or greater than `volume`) are stored as
  NULL; they don't reject the candle.
- `save_history` adds `taker_buy_volume` to the columns that its existing upsert
  updates. A separate repair statement sets `taker_buy_volume` only on stored
  closed rows where it IS NULL. It never rewrites OHLCV on a closed row.

### Backfill (same worker job as Q2, sharing the `PAGES_PER_TICK` budget)

- **Taker repair.** After the existing extend and gap passes for each series, find
  the oldest closed row in the target window with NULL `taker_buy_volume`. Fetch one
  page starting at that bar and apply the repair statement. A page that fills
  nothing adds `(symbol, interval, "taker")` to `done`. It is resumable because
  progress is read from the table.
- **Funding.** Funding is per symbol and not per interval, and it covers all 10
  `market.SYMBOLS`.
  - Page forward with `limit=1000` from the last stored `funding_time + 1 ms`. An
    empty table starts at `2019-09-01T00:00:00Z`.
  - A page with fewer than 1000 rows means the series is caught up for this tick.
  - The upsert is `ON CONFLICT DO NOTHING`, so repeating a page changes nothing.
  - **Gap check:** consecutive prints more than 8 h 1 min apart are a hole. Fetch
    `[previous + 1 ms, next − 1 ms]` once; if that returns nothing, add
    `(symbol, "funding", previous)` to `done`.
  - A symbol with no perpetual (an error response, or an empty first page) adds
    `(symbol, "funding")` to `done`. Failures log like Q2 and never raise.

### Features (added to `features.FEATURES` and `StudyFeatureName`; usable in A1–A4)

- `taker_buy_ratio`, period 1–500:
  `Σ taker_buy_volume / Σ volume` over bars `t − period + 1 … t`. It is None if any
  bar in the window has NULL taker volume or if the volume sum is 0.
- `funding_rate`, period 1–500: the arithmetic mean of every funding print with
  `close_ms(t − period) < funding_time ≤ close_ms(t)`, where
  `close_ms(t) = open_ms(t) + step − 1`. In words, these are the prints published
  during the last `period` bars, up to the close of bar t.
  - It is None if no print falls in the window.
  - It is None if the window starts before the symbol's first stored print, or if
    there is no stored print at all.
  - With 8 h funding, `period` must be at least 32 on 15m bars, 8 on 1h, 2 on 4h and
    1 on 1d for the window to contain a print.

### Availability and lookahead

Decisions are made at the close of bar t and filled at the open of bar t + 1 (A1–A4).

- **Taker volume** is part of bar t itself, so it is known at its close.
- **Funding:** a print is used only if `funding_time ≤ close_ms(t)`, so a print
  stamped at the next bar's open is not available to bar t.
- **Test:** changing or deleting any print after `close_ms(t)` leaves every feature
  value at bars ≤ t unchanged.

### Loading

- Research paths attach funding prints with one helper,
  `async def attach_funding(connection, symbol, interval, rows) -> list[dict]`. These
  paths are A1 studies, plus rotation, composite and logistic backtests that use
  `funding_rate`. The helper returns the rows as dicts with the prints that each bar
  needs, and loads funding only when a requested feature needs it.
- Plain strategy backtests, SYNTH and bots are unchanged. For SYNTH, both features
  are None.

## Consequences

- Existing candles start with NULL taker volume until the repair pass reaches them,
  at about 1000 bars per page and 20 pages per tick shared with Q2. Until then,
  `taker_buy_ratio` is undefined on those bars, and the existing A1–A4
  undefined-value rules apply.
- The feature list grows from 8 to 10 in every feature selector.
- No new external host for the spot paths. `fapi.binance.com` is new and is used
  only by the funding backfill.
