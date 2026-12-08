# ADR 022: Signal research study (alpha roadmap A1)

## Status

Accepted.

## Context

Every strategy so far is a classic technical rule whose parameters are then
validated (ADR 014, 017). Nothing measures whether an input predicts returns
before it becomes a rule. A study answers that for a set of features, coins
and horizons, with an in-sample/out-of-sample split and a correction for the
number of tests.

## Decision

### Storage, API, worker

- Table `alpha_studies` (migration `0029`), same columns as `backtest_runs`
  (`id`, `username`, `status`, `created_at`, `started_at`, `request`,
  `result`, `error`). A study has no equity curve or fills, so it does not
  share `backtest_runs` and its run list, the Q6 picker or `BacktestResult`.
- `POST /studies` (202), `GET /studies?limit=` (1–100, default 20),
  `GET /studies/{id}`; same owner, queue TTL, job timeout, expiry and reaper
  rules as backtests. ARQ job `run_study`.
- Bars: per symbol exactly as a coin backtest loads them (date range, or the
  newest gap-free ≤ 1000 bars), then aligned to the open times every symbol
  has (`portfolio.align`). A gap fails the study with `data_gap`; fewer than
  200 aligned bars with `insufficient_data`.

### Request

| Field | Rule |
| --- | --- |
| `symbols` | 1–10 distinct Binance symbols. |
| `interval` | `15m`, `1h`, `4h`, `1d`. |
| `start_time`, `end_time` | Optional pair, as on backtests (≤ 10 000 bars). |
| `features` | 1–8 distinct `{name, period}`. |
| `horizons` | 1–4 distinct integers, 1–100 bars. |
| `split_pct` | 50–90, default 70: share of bars that is in sample. |

### Features

Value at bar t uses bars ≤ t only; undefined (null) until enough bars exist.
`c`, `h`, `l`, `v` are close, high, low, volume; `r_i = ln(c_i / c_{i-1})`.

| Name | Period p | Value at t |
| --- | --- | --- |
| `momentum` | 1–500 | `c_t / c_{t-p} - 1` |
| `volatility` | 2–500 | sample standard deviation of `r_{t-p+1} … r_t` |
| `vol_adj_momentum` | 2–500 | `momentum / volatility` (same p); null if volatility is 0 |
| `ma_gap` | 2–500 | `c_t / mean(c_{t-p+1} … c_t) - 1` |
| `rsi` | 2–100 | Wilder RSI, as `strategies.indicators("rsi_reversion")` |
| `range_position` | 2–500 | `(c_t - min l) / (max h - min l)` over bars `t-p+1 … t`; null if the range is 0 |
| `volume_ratio` | 2–500 | `v_t / mean(v_{t-p} … v_{t-1})`; null if that mean is 0 |
| `atr_share` | 2–100 | mean true range of bars `t-p+1 … t` (true range uses the previous close) divided by `c_t` |

### Target

Forward return of horizon H at bar t: `o_{t+1+H} / o_{t+1} - 1`, i.e. bought
at the next open like every backtest fill and sold H bars later at the open.
Defined while `t + 1 + H` is a bar.

### Split

With n aligned bars, `k = floor(n × split_pct / 100)`. In sample: bars t with
`t + 1 + H ≤ k - 1`, so no in-sample target touches out-of-sample prices.
Out of sample: bars `t ≥ k`. Each (feature, horizon, mode) is measured on both
segments separately.

### Two modes, one statistic

Each produces a per-bar series `x_t` over the segment's bars where it is
defined; IC is its mean.

- **Time series** (`time_series`, any symbol count): per symbol, the
  segment's valid (feature, target) pairs are ranked separately (average
  ranks for ties) and the ranks standardised to mean 0 and population
  standard deviation 1; a symbol with a constant side is skipped. `x_t` is
  the mean over symbols of `z_feature × z_target` at bar t, so the mean of
  `x_t` is the pooled Spearman correlation and the per-bar averaging
  clusters the dependence between coins at the same moment.
- **Cross section** (`cross_section`, only when ≥ 3 symbols): `x_t` is the
  Spearman correlation across the symbols valid at bar t (average ranks);
  bars with fewer than 3 valid symbols or a constant side are skipped.

Per segment:

- `ic`: mean of `x_t`. `hit_rate`: share of `x_t > 0`. `samples`: count of
  `x_t`.
- `t_stat`: on the non-overlapping subsample of `x_t` (bars t with
  `(t - t0) mod H = 0`, `t0` the segment's first bar index), `mean / (s /
  √m)` with sample standard deviation s; null if m < 3 or s = 0. `p_value`:
  two-sided Student t with m − 1 degrees of freedom.
- `spread_pct`: mean forward return of the top bucket minus the bottom
  bucket, in percent. Cross section: per bar the `floor(N/3)` highest and
  lowest feature values among the N valid symbols, averaged over bars. Ties at
  a bucket boundary share the remaining slots equally. Time series: per symbol,
  buckets are the top and bottom 20% of that symbol's
  **in-sample** feature values (the same cut-offs are used out of sample),
  averaged over all symbol-bars in each bucket, then top minus bottom.

### Multiple testing and verdict

Benjamini–Hochberg q-values over the in-sample p-values of every row of the
study (null p-values count as 1). Verdict per row:

- `confirmed`: in-sample q ≤ 0.10, and out of sample the IC has the same
  sign with a one-sided p ≤ 0.05 in that direction.
- `in_sample_only`: in-sample q ≤ 0.10 but not confirmed.
- `none`: otherwise.

Rows are sorted by verdict (confirmed, in_sample_only, none), then by
absolute out-of-sample IC, descending. A negative confirmed IC is a usable
signal traded the other way (e.g. short-term reversal).

### Cost

Pure Python on floats (features rank, they do not account). Features are
computed once per (symbol, feature), not per horizon. The request budget
`symbols × bars × features × horizons ≤ 3 200 000` keeps the worst case
inside the job timeout.

## Consequences

- A1 produces evidence, not trades: no strategy, bot or order path reads a
  study. A2–A3 use the same feature library.
- Spearman ignores magnitude and the bucket spread ignores costs; a
  confirmed feature still has to survive a costed walk-forward backtest.
- The time-series statistic treats symbols as one pooled sample per bar; with
  one symbol it is the ordinary Spearman correlation.
