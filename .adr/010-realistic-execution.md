# ADR 010: Shared execution model and depth-aware paper matching

## Status

Accepted. Amends [ADR 005](005-binance-public-market-data-paper-trading.md)
(paper fills no longer use the 1m close) and
[ADR 007](007-coin-backtests.md) (coin backtests may add slippage).

## Decision

Fee, slippage and fill arithmetic lives in `quanttrading/execution.py`, a
standard-library module used by the offline engine, the coin backtest and the
paper desk. Risk metrics (Sharpe, Sortino, win rate) live in
`quanttrading/metrics.py`.

Paper orders fill against the public Binance depth snapshot. An order that
arrives marketable walks the book as taker; an order already resting fills at
its own limit as maker only when the opposite best price trades strictly
through it. Because virtual orders do not consume real liquidity, one pass
may use at most 25% of each displayed level; the rest of a LIMIT order stays
`partially_filled`, and a MARKET order that cannot fill completely is
rejected rather than partially executed. Every execution is a row in
`paper_trade_fills`. Without a two-sided snapshot MARKET orders are rejected
and resting orders wait. STOP_LIMIT triggers still use the latest 1m price.

The offline engine takes an `ExecutionConfig`. Its defaults reproduce the
original output byte for byte; slippage, `reject` handling of
`E101_INSUFFICIENT_CASH` and `metrics.json` are opt-in and add fields only
when used.

## Consequences

- Paper and backtest results are comparable: a backtest fill equals a paper
  taker fill on a book whose best price is the next open (tested).
- Paper fills now depend on the depth endpoint being reachable.
- A resting order at exactly the best opposite price does not fill until the
  market moves through it, which is deliberately conservative.
- Bars carry no book, so backtests model slippage in basis points only.
- Short and fractional signals still need a new `ohlc-signal/v3` contract.
