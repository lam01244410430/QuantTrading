# ADR 019: Portfolio backtest

## Status

Accepted.

## Decision

A coin backtest accepts an optional `portfolio` (`symbols`, `weighting`,
`rebalance_bars`) and then runs `backend/portfolio.py: simulate_portfolio`.

- Every symbol follows the run's strategy and parameters on its own closes;
  all of them share one cash balance. Signals fill at the next open with the
  same fee and slippage as a coin run.
- The run uses the bars every symbol has (`align`), so one index is one moment
  for all of them. `history` reports that shared coverage.
- An entry spends at most `min(cash, equity × weight) × allocation_pct`, then
  `risk_pct` as in ADR 018. Sells of a bar fill before its buys.
- `equal` gives each symbol `1 / n`. `inverse_volatility` weights by
  `1 / atr_share` at the signal bar, normalised over all symbols; until every
  symbol has 15 bars there is no weight and no entry.
- With `rebalance_bars`, every that many bars each held symbol without a signal
  is traded back to `equity × weight × allocation_pct`, winners first. Flat
  symbols are not bought: the strategy decides what is held. Rebalancing is
  refused together with `risk_pct`, which would otherwise be undone.
- With one symbol the result equals `simulate_coin` field for field (test).
  With several, an equity point's `close` is an equal-weight buy-and-hold index
  of the symbols and `position_units` the invested value in units of it, so
  `cash + position_units × close = equity` still holds and buy & hold is the
  equal-weight basket.
- `portfolio` in the result: per symbol fills, net PnL, mean weight and buy &
  hold, plus the Pearson correlation of per-bar close returns. Fills carry
  `symbol` and `kind` (`signal` or `rebalance`). Round trips are counted per
  symbol. The trade-order Monte Carlo (ADR 017) measures a trip's profit
  against the whole account, since each coin holds only a part of it.
- `consensus` (tier sizing, Bitcoin guard), walk-forward and SYNTH refuse
  `portfolio`. No bot uses it; nothing here places an order.

## Consequences

- Stored results from before this change have no `portfolio`, `symbol` or
  `kind`; all three are optional.
- A coin listed later shortens the whole run to its history.
- Rebalance trades pay fees; there is no drift band.
