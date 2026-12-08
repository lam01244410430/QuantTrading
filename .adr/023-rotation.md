# ADR 023: Cross-sectional rotation (alpha roadmap A2)

## Status

Accepted.

## Context

A1 (ADR 022) measures whether a feature ranks coins by their future return.
A2 trades that ranking: every R bars, hold the k coins with the best feature
value, on one capital base, with the costs, walk-forward and robustness
checks every coin backtest already has.

## Decision

### Request

`rotation` on `POST /backtests`, instead of `strategy`/`params`/`portfolio`:

| Field | Rule |
| --- | --- |
| `symbols` | 2–10 distinct coins; the first is the run's `symbol`. |
| `feature` | An A1 feature name. |
| `period` | Within that feature's A1 range. |
| `direction` | `high` (default) holds the highest values, `low` the lowest. |
| `top_k` | 1 to the number of symbols. |
| `rebalance_bars` | 1–500, default 7. |
| `weighting` | `equal` (default) or `inverse_volatility`. |
| `absolute_filter` | Default false. Only for signed features (`momentum`, `vol_adj_momentum`, `ma_gap`): hold a coin only if its value is > 0 (`high`) or < 0 (`low`). |
| `regime_sma` | Optional, 2–500. Needs `BTCUSDT` among the symbols. |

`strategy`, `params`, `portfolio` and `risk_pct` must be absent. Fees,
slippage, `allocation_pct`, date ranges and `walk_forward` apply as on other
runs. Rotation runs cannot be linked to bots (`research_mismatch`); A6
decides how rotation reaches paper bots.

### Simulation (`backend/rotation.py`)

The series are aligned (`portfolio.align`); feature values come from
`features.compute` on each symbol's full series, so the value at bar t uses
bars ≤ t only.

- **Rebalance bars.** Decisions are taken at the close of bars
  `t = anchor + j × R` with `t ≤ n - 2`. The anchor of a plain run is the
  first bar at which every symbol's feature, the BTC SMA (if set) and, for
  `inverse_volatility`, every ATR share (`sizing.atr_share` over bars ≤ t)
  are defined. Nothing trades between rebalance bars.
- **Selection at t.**
  - Regime: if `regime_sma` is set and the BTC close is below the mean of
    the last `regime_sma` BTC closes (bars `t - q + 1 … t`), select nothing.
  - Otherwise the candidates are the symbols whose feature is defined at t
    and, for `inverse_volatility`, whose ATR share is > 0.
  - With `absolute_filter`, candidates also need the value's sign to match
    `direction`.
  - Candidates are sorted by value, descending for `high` and ascending for
    `low`, with ties kept in request order. The first `top_k` are selected.
- **Weights.** Equal: `1 / top_k` for each selected coin. Inverse
  volatility: `(|selected| / top_k) × (1 / atr_s) / Σ (1 / atr)` over the
  selected coins. If fewer than k coins are selected, the rest stays in cash.
- **Orders.** Each target is `equity_t × w_s × allocation_pct / 100`, where
  `equity_t` is cash plus the holdings valued at close t. Orders fill at the
  open of t + 1 with slippage and fees, using `simulate_portfolio`'s rebalance
  arithmetic (quantities rounded down to the quantity quantum, buys capped by
  cash).
  - Sells go first. A held coin that is not selected is sold entirely; a
    selected coin above its target sells the excess.
  - Buys follow in rank order, each `min(cash, target - value)`.
  - A fill that opens or closes a position has kind `signal`; any other fill
    is `rebalance`. Round trips therefore count from entry to exit.
- **Output.** A normal `BacktestResult` with contract `coin-rotation/v1`.
  `portfolio.rebalances` counts rebalance fills, as in portfolios;
  `rotation.decisions` counts rebalance bars.
  - The equity curve's `close` is the equal-weight buy-and-hold index, as in
    portfolios.
  - `portfolio` carries `weighting`, `rebalance_bars`, rebalance-bar count,
    per-coin P&L, average weight and correlations.
  - The new `rotation` report has `feature`, `period`, `direction`, `top_k`,
    `absolute_filter`, `regime_sma`, `average_holdings` (mean number
    selected per rebalance bar), `cash_rebalances` (rebalance bars that
    selected nothing), `held_rebalances` (per symbol, how many rebalance bars
    selected it) and `last_selection`.

### Walk-forward

- `walk_forward.grid` keys may only be `period`, `top_k` and
  `rebalance_bars`; every value must be valid for the request.
- At most 24 combinations, and `combinations × folds × train_bars × symbols`
  ≤ 1 000 000.
- Folds use `fold_starts` on the aligned bars, and the objective and tie
  rule are the same as for coin walk-forward (the first grid point wins a
  tie).
- **Training.** Each training simulation runs on its window with anchor =
  the train start. Feature values still come from the full series.
- **Testing.** One continuous simulation runs from the first test bar. A
  decision at bar t uses the fold of the test window that contains t. In test
  window j, rebalance bars are `window_start_j + i × R_j`, so every window
  decides on its first bar with its own parameters, and with R = 1 every test
  bar is a decision. `WalkForwardReport` is reused, and `params` holds the
  chosen grid values.
- Robustness (Q3) counts the combinations as trials.

## Consequences

- With `top_k` = all symbols, no filter, equal weight, zero fees and zero
  slippage, the run is an equal-weight portfolio rebalanced every R bars
  (parity test).
- Rotation is long only and spot only. Shorting the bottom of the ranking is
  out of scope.
