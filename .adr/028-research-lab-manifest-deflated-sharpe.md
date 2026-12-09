# ADR 028: Research Lab, backtest manifests and deflated-Sharpe approval

## Status

Implemented with an approval threshold of 0.6. Lam confirmed 0.5 on 2026-12-10
and raised it to 0.6 the same day for a stricter gate.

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
  `research_no_deflated_sharpe`. Values below 0.6 return
  `research_deflated_sharpe_low`. The threshold was 0.5 when Lam confirmed it on
  2026-12-10, then raised to 0.6 the same day for a stricter gate. A value at
  or above 0.6 means the true Sharpe has at least a 60% probability of
  exceeding the benchmark for the best expected skill-less trial. The
  confirmed comparison includes equality at the boundary.

## Consequences

- The recorded SMA-cross evaluation on BTCUSDT daily bars for 2021–2026 had
  out-of-sample Sharpe 0.33, a 5th–95th percentile interval of −0.37 to 1.10,
  and 39.8% deflated-Sharpe probability after six trials. It would fail the
  confirmed statistical check, and fails the raised 0.6 threshold by a wider
  margin. [Alpha research baseline](../docs/roadmap-alpha.md#baseline-main-at-bac8d66)
- Existing bot admission calls apply the gate to saved research at creation
  and start. Runs without the required statistics fail approval. Order
  execution, trading signals, sizing, default costs and paper admission are
  unchanged.
