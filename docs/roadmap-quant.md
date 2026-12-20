# Roadmap: from rule-based bots to a quantitative research workflow

**Status:** Phases Q1 ([ADR 014](../.adr/014-walk-forward-validation.md)), Q2 ([ADR 015](../.adr/015-deep-candle-history.md)), Q3 ([ADR 017](../.adr/017-statistical-robustness.md)), Q4 ([ADR 018](../.adr/018-volatility-sizing.md)), Q5 ([ADR 019](../.adr/019-portfolio-backtest.md)), Q6 ([ADR 020](../.adr/020-research-gate.md)), and Q9 ([ADR 033](../.adr/033-execution-cost-calibration.md)) are implemented. ADR 034–040 add the Quant-evolution governance contracts for snapshot fingerprints, factor-panel inference, pre-registration, rotation freeze/evaluate separation, delta-aware runtime execution and forward validation. Those contracts are not research approval: no real Q7-A batch has been reserved or measured, no holdout has been opened, and no scaling or live authorization follows from them. Each phase lands as its own
PR and updates this file, an ADR where an architectural choice changes,
`.memory/` and `logs/session-history.md` in the same PR. This roadmap sits
beside [roadmap-live](roadmap-live.md), which covers market streams,
execution fidelity and exchange orders.

These research and backtest phases do not themselves place orders. The
separate mainnet path supports manual orders and walk-forward-researched bots
under the fixed caps and approval gate in ADR 017; using it remains an
explicitly opt-in real-money action.

## Current evolution status (2026-12-20)

The active Quant-evolution sequence is documented in
[quant-evolution-execution-plan](quant-evolution-execution-plan.md). Its
current contract layers are:

- [ADR 034](../.adr/034-research-snapshot-fingerprint-v2.md) through
  [ADR 036](../.adr/036-q7a-preregistration-ledger.md): offline canonical
  research snapshots, factor-panel inference and hash-chained
  pre-registration/ledger infrastructure. These are measurement controls, not
  completed evidence.
- [ADR 037](../.adr/037-rotation-freeze-holdout-separation.md): rotation
  parameters and comparator timing are frozen before holdout evaluation;
  opening H1/H2/H3 remains a separate explicit owner action.
- [ADR 038](../.adr/038-rotation-runtime-delta-risk.md): paper/testnet
  rotation execution uses fixed total-budget target notionals, delta-aware
  increase/trim intents and reduce-only risk controls. Operator API state may
  expose allocation/risk diagnostics, but they are labelled
  `operational_observation` unless a frozen research artifact independently
  approves them. Code implementation does not imply production deployment.
- [ADR 039](../.adr/039-forward-validation-protocol.md): existing J1/R2b paper
  bots are evidence only under the registered minimum-sample, intervention,
  comparator and authority rules.
- [ADR 040](../.adr/040-paper-account-hedge-cap.md): paper hedge concentration
  is capped across the whole account at a configurable margin percentage;
  existing hedges are grandfathered while new oversized opens reject instead of
  resizing.

The historical phase table below remains useful context, but the execution
plan and ADRs above are the current source of truth for the upgrade gate.

## Baseline (main at `ee984b2`)

| Area | Code | Current behaviour | Gap |
| --- | --- | --- | --- |
| Strategies | `backend/strategies.py` | `sma_cross`, `rsi_reversion`, `ma_deviation` with hand-picked parameters. | Parameters are never searched or validated. |
| Backtests | `backend/coin_backtest.py`, `backend/worker.py` | One symbol, one parameter set, the latest contiguous ≤ 1000 closed bars, next-open fills, fee and fixed-bps slippage. | The whole sample is in-sample; no train/test split. |
| Metrics | `quanttrading/metrics.py`, `backend/metrics.py` | Return, max drawdown, Sharpe, Sortino, win rate, exposure, buy & hold. | Point estimates only; no confidence interval or multiple-testing correction. |
| History | `backend/market.py` | 500 bars backfilled per new series, then incremental. | Too short for stable statistics on 4h/1d. |
| Sizing | `allocation_pct` | Fixed share of cash per entry. | Not related to volatility or risk. |
| Portfolio | — | One bot or backtest per symbol. | No cross-asset allocation, correlation or portfolio-level metrics. |

## Phases

| Phase | Theme | Deliverable | Exit criteria |
| --- | --- | --- | --- |
| Q1 | Parameter search and walk-forward validation | Grid search over a strategy's parameters; rolling train/test folds; the dashboard reports in-sample vs out-of-sample metrics per fold and stitched. | Deterministic for a fixed input; test bars never influence the chosen parameters (covered by a test); a run finishes inside the job timeout. |
| Q2 | Deep history | Paged REST backfill of years of 15m/1h/4h/1d candles per symbol, gap-checked; backtests choose a date range instead of "last 1000 bars". | ≥ 3 years of 1d and ≥ 1 year of 1h for all 10 symbols in production; backfill is resumable and idempotent. |
| Q3 | Statistical robustness | Bootstrap confidence interval for Sharpe and return, Monte Carlo reshuffle of trade order for drawdown, deflated Sharpe for the number of parameter sets tried. | Fixed seed gives identical output; the walk-forward report shows whether out-of-sample Sharpe is distinguishable from zero. |
| Q4 | Risk-based sizing | Volatility-targeted position size (ATR / realised volatility) as an alternative to `allocation_pct`, in backtests and paper bots through the same function. | Backtest and paper bot produce the same quantity for the same bars (parity test). |
| Q5 | Portfolio backtest | Several symbols on one capital base: equal-weight and inverse-volatility allocation, periodic rebalance, correlation matrix, portfolio Sharpe/drawdown. | Single-symbol portfolio reproduces the existing coin backtest exactly. |
| Q6 | Research-to-bot gate | Exchange/live bots require a linked, matching, recent walk-forward run that passes verdict, fold, fill and cost thresholds; the UI shows approval state and reason. | Paper bots remain unaffected by approval; consensus exchange/live bots are refused because consensus has no walk-forward run. |
| Q9 | Execution-cost calibration | Measure shortfall, fees and fill delay from recent owner-scoped paper bot MARKET fills; expose optional backtest fee/slippage suggestions. | Suggestions require at least 30 referenced fills, satisfy backtest input formats, and are applied only by explicit user action. |

Order: Q1 → Q2 → Q3 → Q4 → Q5 → Q6. Q2 comes before Q3 because resampling
on ≤ 1000 bars gives intervals too wide to be useful. Q9 adds a read-only,
post-execution calibration loop; it does not modify bots, orders, or saved runs.

## Phase Q1 — Parameter search and walk-forward

- `backend/walk_forward.py`: `fold_starts` and `walk_forward`, built on
  `simulate_coin` (new `start` and `decide_at` arguments) and
  `schemas.parameter_grid`. Decimal accounting.
- Objective: Sharpe by default, or return; ties go to return, then to the
  earliest grid point, so results are deterministic.
- Folds: rolling `train_bars` then `test_bars`, stepping by `test_bars`,
  ending on the newest bar. Bars before a window warm up the indicators, so
  signals are valid from the first bar of a test window.
- Report per fold: chosen parameters, in-sample and out-of-sample return,
  Sharpe, max drawdown and fills; overall: the stitched out-of-sample run,
  mean in-sample Sharpe, out-of-sample Sharpe and their ratio.
- API: `walk_forward` on `POST /backtests`, in the existing job; the search
  size is capped at request time.
- UI: a walk-forward option in the Backtests form (`web/src/components/walk-forward.tsx`)
  and a report card with a verdict and the fold table.

## Phase Q5 — Portfolio backtest

- `backend/portfolio.py`: `simulate_portfolio`, `align` and `correlations`.
  One strategy, several symbols, one cash balance; entries capped at the
  symbol's weight of the equity.
- Weighting: equal or inverse volatility (ATR share at the signal bar).
  Optional rebalance of held symbols every `rebalance_bars` bars.
- Report: per-symbol net PnL, mean weight, buy & hold and fills; correlation
  matrix of bar returns; portfolio Sharpe, drawdown and the Q3 robustness
  figures on the shared equity curve.
- API: `portfolio` on `POST /backtests`; refused for SYNTH, `consensus` and
  walk-forward, and `rebalance_bars` with `risk_pct`.
- UI: coin chips, weighting and rebalance interval in the Backtests form
  (`web/src/components/portfolio.tsx`) and a portfolio card.
- Exit criterion: `test_one_symbol_reproduces_the_coin_backtest`.

## Phase Q6 — Research-to-bot gate

- `research_run_id` on `POST /paper/bots` (migration `0023`): a succeeded
  walk-forward run of the same symbol, interval, strategy and `risk_pct` whose
  last window chose the bot's parameters; otherwise 409.
- Exchange/live bots require `good`, at least four folds and ten out-of-sample
  fills, fee rate ≥ 0.001, slippage ≥ 5 bps, and a run and last test fold no
  older than 30 days. The gate runs at creation and again before start.
- Bots expose the out-of-sample report, verdict, approval state and rejection
  reason. Paper bots may link research but are not blocked by approval.
- UI: a walk-forward run picker in the Bots form that fills the parameters,
  requires a linked run for exchange/live venue, and shows approval state and
  reason on each bot card.
- `consensus` cannot link research and remains refused on exchange/live venue
  with `research_required`; walk-forward-supported strategies may use live
  under ADR 017's fixed entry and capital caps.

## Phase Q9 — Execution-cost calibration

- `backend/execution_costs.py` samples linked paper-bot intent and filled
  MARKET-order pairs for the authenticated owner. Spot fills are measured
  against the open of the same symbol/interval candle at the next interval;
  manual orders, futures hedge intents and fills without a reference candle do
  not enter the summary.
- Reports overall and per-symbol/interval slippage distribution, standard
  error, mean fee rate and median delay. Quantiles use linear interpolation at
  rank `(n − 1) × p`; shortfall is relative to the backtest next-open fill and
  includes depth walk and latency drift.
- The dashboard's non-SYNTH backtest form offers measured fee and slippage
  values only after 30 referenced fills and applies them only after an
  explicit click. This is advisory; it never changes orders, bots, risk
  controls, or historical run requests/manifests.
