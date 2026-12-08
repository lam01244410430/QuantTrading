# ADR 024: Multi-factor composite score (alpha roadmap A3)

## Status

Accepted.

## Context

A1 (ADR 022) measures single features; A2 (ADR 023) trades one feature's
cross-sectional ranking. Individual features are weak. A3 combines several
into one score whose weights are learned only from past bars, and trades it
two ways: as the A2 ranking (cross-section) and as a single-coin threshold
strategy (time series).

## Decision

### Score definition (`CompositeScore`)

| Field | Rule |
| --- | --- |
| `components` | 1–6 entries `{feature, period, direction}`: an A1 feature, a period in its A1 range, `high` (default) or `low`. `(feature, period)` pairs are distinct. `d_i` = +1 for `high`, −1 for `low`. |
| `weighting` | `equal` (default): `w_i = 1 / n`. `ic`: learned per walk-forward fold (below); needs `walk_forward`. |
| `ic_horizon` | 1–100, default 5. Forward-return horizon h used to estimate IC weights. |

Feature values are `features.compute` on each symbol's full series, so a
value at bar t uses bars ≤ t only. Weights are applied to z-scores:

- **Cross-section (rotation).** At bar t, the candidates `C_t` are the symbols
  with every component defined. For each component,
  `z_{i,s} = (x_{i,s} − mean_C) / std_C` with the population standard
  deviation over `C_t`; if `|C_t| = 1` or the deviation is 0, every
  `z_{i,s} = 0`. `score_s = Σ w_i d_i z_{i,s}`.
- **Time series (single coin).** With `L = zscore_bars`,
  `z_i(t) = (x_i(t) − mean) / std` over the last L values
  `x_i(t − L + 1 … t)`, all of which must be defined; sample standard deviation
  (L − 1); a deviation of 0 gives `z_i(t) = 0`. `score(t) = Σ w_i d_i z_i(t)`,
  defined when every component's z is.

### IC weights (`weighting = "ic"`)

For a fold whose train window is bars `[a, b)`:

- Forward return `r_s(t) = open(t + 1 + h) / open(t + 1) − 1` (A1's
  `_forward_returns`). Pairs use `a ≤ t ≤ b − h − 2`, so every open they read
  is inside the train window.
- Cross-section: `IC_i` is the mean over those bars of the Spearman
  correlation across symbols of `d_i x_{i,s}(t)` with `r_s(t)`, on bars with at
  least 3 valid symbols (A1's `_cross_section_records`). Rotation with `ic`
  therefore needs at least 3 symbols.
- Time series: `IC_i` is the Spearman correlation over the pairs of
  `d_i z_i(t)` with `r(t)`.
- An undefined `IC_i` counts as 0. ICs at or below 1e-12 count as 0 (rounding).
  Sign constraint:
  `w_i = max(IC_i, 0) / Σ_j max(IC_j, 0)`. If the sum is 0 the fold has no
  weights and no score: rotation selects nothing in that test window, and the
  single-coin strategy opens nothing and closes an open position at its first
  decision in that window, where fold membership is by fill bar as in ADR 014:
  a decision at the close before the test window's first bar already uses that
  window's weights.
- Weights depend only on bars before `b`. They are estimated once per fold
  (per grid candidate when the grid changes `zscore_bars`), used for that
  fold's training simulations and frozen for its test window.

### Rotation with a composite ranking

`rotation.feature = "composite"` with `rotation.composite: CompositeScore`.

- `period` must be absent, `direction` must be `high` (the components carry
  their own directions) and `absolute_filter` must be false.
- Selection, weighting, regime filter, fills and output are ADR 023's, with
  `score_s` as the feature value. The plain-run anchor is the first bar where
  every symbol has every component defined (plus the regime SMA and ATR
  shares as in ADR 023).
- `walk_forward.grid` keys may only be `top_k` and `rebalance_bars`. Fold
  assignment and training follow ADR 023.

### Single-coin composite strategy

`composite: CompositeStrategy` on `POST /backtests`:
`{score: CompositeScore, zscore_bars, entry, exit}`.

| Field | Rule |
| --- | --- |
| `zscore_bars` | 10–500, default 100. |
| `entry` | Decimal string in −3 … 3, default `"0.5"`. |
| `exit` | Decimal string in −3 … 3, default `"0"`; `exit ≤ entry`. |

- `strategy`, `params`, `portfolio`, `rotation` and `risk_pct` must be absent.
  SYNTH is not supported.
- Decision at the close of bar t: when flat and `score(t) > entry`, BUY; when
  long and `score(t) < exit` or the score is undefined, SELL; otherwise hold.
  Fills are `simulate_coin`'s (next open, fees, slippage, `allocation_pct`)
  through its `decide_at` hook.
- `walk_forward.grid` keys may only be `zscore_bars`. Fold assignment,
  training, objective and tie rule are `walk_forward.walk_forward`'s
  (ADR 014).

### Validation shared by both

- `weighting = "ic"` requires `walk_forward`.
- Train length: `longest = max(component periods)`, plus `zscore_bars − 1`
  (largest grid value) for the single coin, and the regime SMA and ATR
  warm-up as in ADR 023 for rotation. Then `train_bars ≥ 2 × longest`, and
  with `ic` also `train_bars ≥ 2 × longest + ic_horizon + 1`.
- At runtime a fold whose train window yields no IC pair for some component
  fails the run with `insufficient_data`.
- Walk-forward limits: rotation keeps ADR 023's budget; single-coin composite
  searches are limited to 125,000 simulation units.

### Output

`BacktestResult.composite: CompositeReport`:

- `mode` (`cross_section` or `time_series`), `components`, `weighting` and
  `ic_horizon`.
- `weights`: the weights in use. These are the fixed weights for `equal`, and
  the last fold's for `ic`.
- `folds`: for walk-forward runs, one entry per fold:
  `{test_start, ics: [str | null], weights: [str]}`; otherwise null. Both
  arrays always have one entry per component, in component order. `ics` is
  all null for `equal` weighting (nothing is estimated) and holds null where an
  IC is undefined. A fold with no positive IC has `weights` all `"0"`.
- Top-level `weights` also has one entry per component; when the last fold
  has no positive IC it is all `"0"`.

Q3 robustness counts the grid combinations as trials.

Composite runs cannot be linked to bots (`research_mismatch`); A6 decides how
they reach paper bots.

## Consequences

- With one component and `equal` weighting, the composite rotation makes
  exactly the fills of an A2 rotation on that feature, period and direction:
  the cross-sectional z-score preserves order, and ties keep request order.
  The single-coin score equals `d × z(feature)`.
- IC weights are a point estimate on one train window. Whether they beat
  equal weights is an empirical question that the walk-forward report answers;
  A4 uses this as its linear benchmark.
- Long only, spot only.
