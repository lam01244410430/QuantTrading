# ADR 033: Paper execution-cost calibration

## Status

Accepted.

## Context

Coin backtests fill at the next candle open and take fee and slippage inputs.
Paper bot market orders instead walk public depth and may fill after the
decision candle. The dashboard has no measured execution-cost feedback to
inform new backtest assumptions.

## Decision

- Add authenticated, owner-scoped `GET /api/v1/paper/execution-costs` with
  `lookback_days` defaulting to 90 and bounded from 1 to 365. The same-origin
  BFF exposes `GET /api/paper/execution-costs`.
- Sample only linked `paper_bot_intents` and `paper_trade_orders` for the
  caller: spot-market intents, filled MARKET orders, positive filled quantity,
  non-null fill price, and `filled_at` inside the requested lookback. Manual
  orders have no linked bot intent and are excluded. Hedge futures intents,
  rejected or unlinked intents, and non-MARKET orders are excluded.
- The reference is the `open` of the Binance Spot candle for the same symbol
  and interval at `intent.open_ts + INTERVALS[interval]`. It may still be an
  open candle. A missing or unusable reference excludes that fill and
  increments `excluded_no_reference`.
- BUY slippage is `10000 × (fill_price / reference_price − 1)`; SELL slippage
  is `10000 × (1 − fill_price / reference_price)`. Positive values mean cost.
  This implementation shortfall is measured against the backtest's next-open
  fill and includes depth walk and latency drift. Fee rate is
  `order.fee / (fill_price × filled_quantity)`; delay is
  `filled_at − (intent.open_ts + interval)`.
- Return an overall summary and summaries by symbol/interval. Slippage
  mean/median/p10/p90 use linear interpolation at rank `(n − 1) × p` between
  adjacent sorted observations. Standard error is sample standard deviation
  divided by `sqrt(n)` and is null for fewer than two fills. Fee rates are
  decimal strings with eight places; slippage bps and median delay seconds
  are decimal strings with two places.
- Suggestions are null unless at least 30 fills have a reference price.
  `suggested_fee_rate` is the observed mean fee rate at eight places;
  `suggested_slippage_bps` is `max(0, mean slippage)`, rounded to two places
  and capped at 1000 bps. Both use the decimal formats accepted by
  `BacktestRequest`.
- For non-SYNTH backtests, the form shows the 90-day summary or the
  `fills/30` insufficient-sample message. A user must explicitly select
  “Use measured values”; no suggestion is applied automatically.
- Calibration is advisory and read-only. It does not change paper bots,
  orders, risk controls, or saved runs. Historical runs retain their original
  cost assumptions in their request and manifest; using a suggestion affects
  only a new backtest submitted from the form.

## Consequences

- Backtest cost assumptions can be informed by the caller's own recent paper
  bot fills rather than a fixed default.
- The next-open reference keeps the comparison aligned with the backtest
  execution model, while the observed shortfall includes paper depth walk and
  elapsed-time drift.
- Fills without a matching reference candle do not influence summaries, and
  small samples never produce suggestions.
- The measured mean is not a guarantee of future execution cost. Suggestions
  require explicit user action and cannot place or alter orders.
