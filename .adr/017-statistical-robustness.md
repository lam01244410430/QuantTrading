# ADR 017: Statistical robustness of coin backtests

> Numbering note: two legacy ADR files share number 017. This document is the
> statistical-robustness decision; the other is
> [capped live/mainnet strategy bots](017-mainnet-consensus-bots.md). The
> filenames are stable and must be used in new references because renumbering
> either file would break external links.

## Status

Accepted.

## Decision

Every finished coin backtest carries a `robustness` report
(`backend/robustness.py`), computed in the backtest job after the simulation.

- Bootstrap: 500 circular block resamples of the run's per-bar returns, block
  length about n^(1/3) bars. The report gives the 5th and 95th percentile of
  the annualised Sharpe and of the total return, and the share of resamples
  with Sharpe at or below zero.
- Monte Carlo: the run's round-trip trade returns, fees included, are
  compounded in 500 random orders; the report gives the median and 95th
  percentile max drawdown. Needs at least two round trips.
- Deflated Sharpe (Bailey and Lopez de Prado, 2014): the probability that the
  true Sharpe exceeds the best one expected from skill-less tries. The number
  of tries is the walk-forward grid size, and their spread is the variance of
  the train Sharpe across the grid, averaged over folds
  (`WalkForwardReport.sharpe_variance`). A plain run has one try, which makes
  this the probabilistic Sharpe ratio against zero.
- The seed is fixed (`robustness.SEED`), so the same run always reports the
  same figures. These are statistics, not accounting, and use floats.
- No report when the run has fewer than 30 bar returns or a flat curve.
  SYNTH runs have none.
- For a walk-forward run the curve is the stitched test windows, so the
  interval is the out-of-sample one. The dashboard says the Sharpe is
  distinguishable from zero only when the whole 5–95% range is positive.

## Consequences

- A 10000-bar run spends about four more seconds in the job.
- The walk-forward test windows were not used to pick parameters, so deflating
  their Sharpe by the grid size is conservative.
- Orders, bots and exchange access are unchanged.
