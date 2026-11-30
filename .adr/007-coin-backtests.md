# ADR 007: Historical coin backtests

## Status

Accepted.

## Decision

Keep the canonical `quanttrading/` simulator and its `ohlc-signal/v2`
integer-unit behavior unchanged. Add a separate backend simulator for
allowlisted Binance Spot coins, using closed public candles, the existing
pure SMA/RSI signals, fractional Decimal quantities, and next-bar-open fills.
Attach additive performance metrics to both coin and SYNTH results.

Coin backtests are historical simulations only. They do not access exchange
credentials, private endpoints, or live/testnet order execution.

## Consequences

The dashboard and BFF expose coin selection, strategy parameters, allocation,
and metrics while retaining the existing SYNTH request defaults and result
compatibility. Runs with insufficient closed-candle warmup fail explicitly.
