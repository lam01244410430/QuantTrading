# ADR 028: Research Lab, backtest manifests and deflated-Sharpe approval

## Status

Implemented with a proposed approval threshold of 0.5 pending Lam's confirmation.

## Context

The walk-forward report records how parameters perform across test windows.
Chapter 5 also needs a final chronological holdout and sensitivity to trading
costs. Stored backtests already carry a canonical input hash and can record
the configuration and code version alongside it. ADR 020's approval gate can
use the deflated-Sharpe probability that the worker already reports.

## Decision

- Research Lab runs offline. It sets aside the final bars before walk-forward
  selection, freezes the most frequent fold parameters and uses the latest
  tied fold to break a tie. It records the SHA-256 of the train/test data and
  the UTC freeze time, then simulates the holdout once using the original
  costs. It scans the frozen parameters on the train/test data. Each break-even
  is the largest non-losing value on the grid at the original value of the
  other cost. An absent slice or a slice with only losses yields null.
- Each successful worker backtest records a versioned manifest with the
  canonical JSON configuration hash, the summary's input hash, a UTC timestamp
  and the code version. The version comes from `QT_CODE_VERSION` or Git and
  falls back to `unknown`. The worker stores the manifest in `backtests.result`
  JSONB, so this requires no database schema change or migration.
- The research gate keeps the existing verdict, gap, fold, fill, cost and
  freshness order. It then requires at least one recorded trial and a valid
  deflated-Sharpe probability. Missing statistics return
  `research_no_deflated_sharpe`. Values below 0.5 return
  `research_deflated_sharpe_low`. The proposed threshold of 0.5 needs Lam's
  confirmation. A value above 0.5 means the true Sharpe has a greater than 50%
  probability of exceeding the benchmark for the best expected skill-less
  trial. The proposed comparison includes equality at the boundary.

## Consequences

- The recorded SMA-cross evaluation on BTCUSDT daily bars for 2021–2026 had
  out-of-sample Sharpe 0.33, a 5th–95th percentile interval of −0.37 to 1.10,
  and 39.8% deflated-Sharpe probability after six trials. It would fail the
  proposed statistical check. [Alpha research baseline](../docs/roadmap-alpha.md#baseline-main-at-bac8d66)
- Existing bot admission calls apply the gate to saved research at creation
  and start. Runs without the required statistics fail approval. Order
  execution, trading signals, sizing, default costs and paper admission are
  unchanged.
