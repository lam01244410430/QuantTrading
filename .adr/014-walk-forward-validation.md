# ADR 014: Walk-forward validation of strategy parameters

## Status

Accepted.

## Decision

Coin backtests can search a parameter grid and validate the choice out of
sample (`backend/walk_forward.py`, `walk_forward` on `POST /backtests`).

- Folds are rolling: `train_bars` then `test_bars`, stepping by `test_bars`,
  aligned so the last test window ends on the newest bar.
- Each fold takes the grid point with the best train-window objective
  (Sharpe, or return). A flat curve counts as Sharpe 0; the first grid point
  wins a tie.
- The reported run is one simulation across all test windows that switches to
  each fold's parameters at its boundary. An open position is carried over and
  managed by the next fold's rule, so fees and cash are continuous.
- A fold's out-of-sample figures run from the close before its test window to
  the window's last close. The first window starts flat at its first close.
- A request is refused when `train_bars` is less than twice the longest
  indicator warm-up in the grid, so every candidate makes decisions in every
  train window, and when `train_bars + test_bars` exceeds the 1000 loaded bars.
- Indicators are computed once per parameter set over the whole series
  (`strategies.indicators`) and read per bar (`strategies.decide`). They
  depend only on earlier closes, so a train window never sees a test bar.
  `strategies.signal` is unchanged and remains what bots call.
- The search runs in the existing backtest job. Its size is capped at request
  time (`combinations x folds x train_bars <= 250000`) to fit the job timeout.

## Consequences

- A walk-forward result is not comparable with a plain run of the same
  request: it covers only the test windows.
- With at most 1000 bars per series the folds are few; deeper history is
  phase Q2 of the [quant roadmap](../docs/roadmap-quant.md).
- A passing result is evidence about the past, not a forecast. Nothing here
  starts or changes a bot.
