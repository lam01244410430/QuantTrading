# Roadmap: alpha research

**Status:** A6c implemented. A6 is complete for supported bots; logistic bots
remain out of scope. ADR 038 later changes rotation runtime parity semantics:
spot parity uses the fixed-budget runtime shadow conditional on observed fills,
separate from compounding research performance. Each phase lands as its own PR
and updates this file, an ADR where an architectural choice changes, `.memory/` and
`logs/session-history.md` in the same PR. It follows
[roadmap-quant](roadmap-quant.md) (Q1–Q6: validation, history, robustness,
sizing, portfolio, research gate), which made results trustworthy; this
roadmap is about finding results worth trusting.

No phase here places real-money orders or changes which strategies the
mainnet path accepts. New strategies reach paper bots first; adding one to the
exchange/live venue is a separate, explicit owner decision.

## Baseline (main at `bac8d66`)

| Area | Code | Current behaviour | Gap |
| --- | --- | --- | --- |
| Signals | `backend/strategies.py` | Five single-coin rules on closes only: `sma_cross`, `rsi_reversion`, `ma_deviation`, `breakout`, `momentum`, plus `consensus` of the first three. | Every signal is a classic technical rule; none was chosen because it was measured to predict returns. |
| Inputs | `candles` | OHLCV per symbol and interval. Strategies read closes only. | Volume, ranges and other coins are unused; no non-price data. |
| Research | `walk_forward.py`, `robustness.py` | Tests whether a given rule's parameters hold out of sample. | No tool measures a signal's predictive power by itself (information coefficient, decay, quantile spread) before it becomes a rule. |
| Cross-section | `portfolio.py` | Several coins each follow their own signal on shared cash. | Coins are never compared with each other, so cross-sectional effects (relative momentum) cannot be traded. |
| Combination | — | One rule per bot. | No way to combine weak signals into one score. |

Evidence for the gap: SMA cross on BTCUSDT 1d, 2021–2026, out-of-sample
Sharpe 0.33 with a 5–95% interval of −0.37 to 1.10 and a 39.8% deflated-Sharpe
probability after six trials (production, Q3 check).

## Phases

| Phase | Theme | Deliverable | Exit criteria |
| --- | --- | --- | --- |
| A1 | Signal research lab | A feature library on OHLCV (momentum, reversal, volatility, volume, MA gap, RSI, range position) and a study run that measures each feature's information coefficient against forward returns: time-series and cross-sectional IC, t-stat on non-overlapping samples, IC decay over horizons, quantile spread, in-sample vs out-of-sample, false-discovery correction across all tests. | Features at bar t use only bars ≤ t and targets start at the next open (tests); fixed input gives identical output; a shuffled-target control finds nothing after correction. |
| A2 | Cross-sectional rotation | A portfolio strategy that ranks coins by a feature every R bars and holds the top k (long only, equal or inverse-volatility weight), with an absolute filter (feature > 0) and a Bitcoin trend regime filter; walk-forward over lookback, k and R. | With k = all coins and no filter it reproduces a periodically rebalanced equal-weight portfolio; ranks use only bars ≤ t. |
| A3 | Multi-factor score | A composite score: features z-scored, weighted by their train-window IC (sign-constrained), frozen for the test window inside walk-forward. Usable as the A2 ranking feature and as a single-coin threshold strategy. | Weights depend only on train bars (test); one-feature composite equals that feature. |
| A4 | Machine-learning signal | A regularised logistic model on A1 features predicting the sign of the forward return, trained in purged walk-forward folds with an embargo of the horizon; probability threshold to trade. A3 is its benchmark. | Deterministic with a fixed seed; purge and embargo covered by a test; every tried configuration counts in the deflated Sharpe. |
| A5 | Non-price data | Binance public data beyond spot prices: taker buy volume from klines and USD-M funding-rate history as A1 features. Open interest is out of scope. | Each value is available to a bar only after its publication time (test); backfill is resumable and gap-checked like Q2. |
| A6a | Composite score paper bots | Paper-only bots for frozen A3 composite signals selected by a matching succeeded single-coin walk-forward run. | Bot and backtest decisions match on the same bars; exchange/live composite bots remain out of scope. |
| A6b | Signal decay monitoring | Compare a bot's live results and its signal's rolling IC with the research run, and include a daily Telegram status section and decay warning. | Monitoring is read-only; warnings repeat each UTC day while decay persists and cannot change bot orders or frozen signal specs. |
| A6c | Rotation decay monitoring | Extend read-only decay and decision parity monitoring to rotation bots, including the paper hedge leg. | First live rebalance phase matches the bot; spot and hedge parity are zero-mismatch on synthetic rotation candles. |

Order: A1 → A2 → A3 → A4 → A5 → A6a → A6b → A6c. A1 comes first because every later phase
needs a way to tell a predictive signal from noise; A3 comes before A4 so the
model has a linear benchmark to beat; A5 adds data only once the lab can judge
whether it helps.

## Phase A1 — Signal research lab (implemented)

- `backend/features.py`: named, parameterised features computed in one pass
  per series, Decimal-free (float) because they rank rather than account.
- `backend/alpha_study.py`: forward returns from the next bar's open, IC per
  symbol and per bar, non-overlapping t-stats, decay, quantile spread,
  in-sample/out-of-sample split and Benjamini–Hochberg q-values.
- Storage and API: own table `alpha_studies` (migration `0029`) and
  `POST/GET /studies`, `GET /studies/{id}`, queued on the same ARQ worker as
  backtests; a study has no equity curve, so it does not share
  `backtest_runs`. Definitions in [ADR 022](../.adr/022-alpha-study.md).
- UI: a "Signal research" view with a study form, a study list and a report
  table ranking features by verdict and out-of-sample IC.

## Phase A2 — Cross-sectional rotation (implemented)

- `backend/rotation.py`: `simulate_rotation` and walk-forward on aligned series
  with A1 features, using next-open fills and the ADR's selection, weighting
  and rebalance rules; definitions in [ADR 023](../.adr/023-rotation.md).
- API and worker: strict `rotation` requests on `POST /backtests`, aligned
  history checks, portfolio and rotation reports, and bounded walk-forward
  search. Rotation research links were initially refused by bot admission;
  A6c later admits matching rotation runs to paper/testnet bots. Rotation on
  the live/mainnet venue remains refused.
- UI: "Rotation" in the Backtests strategy list, localized rotation fields and
  walk-forward grids, plus a rotation report beside the portfolio report.

## Phase A3 — Multi-factor composite score (implemented)

- `backend/composite.py`: direction-aware component z-scores, equal or
  sign-constrained information-coefficient weights, single-coin threshold
  simulation, and fold-frozen walk-forward scoring. IC uses only training
  pairs; weights are fixed for each test fold.
- `backend/rotation.py` and the backtest worker: composite scores can rank
  aligned symbols in rotation or drive a single-coin strategy. Bot research
  links for composite runs were initially refused; A6a later admits matching
  single-coin composite runs to paper-only bots. Composite exchange/live bots
  remain out of scope.
- UI: shared component editor, localized single-coin and rotation forms,
  composite weight/fold reports, and strict client-side request validation.
- Definitions and output encodings are in
  [ADR 024](../.adr/024-composite-score.md).

## Phase A4 — Logistic model signal (implemented)

- `backend/logistic.py`: NumPy L2 logistic regression over z-scored A1
  features, trained and selected inside purged walk-forward folds. The
  horizon-based embargo prevents training labels from reaching the test
  window; probability thresholds drive long-only, next-open fills.
- The backtest worker dispatches the strict `logistic` request to this
  walk-forward path. Reports include per-fold model diagnostics and pooled
  accuracy/log-loss against the fold positive-rate baseline. Logistic runs
  cannot be linked as bot research.
- UI: localized feature editor, required walk-forward grid, probability
  controls, and per-fold diagnostic report.
- Definitions and limits are in
  [ADR 025](../.adr/025-logistic-model.md).

## Phase A5 — Non-price data (implemented)

- Migration `0030_non_price_data` adds nullable candle taker-buy volume and the
  `funding_rates` table. REST klines and the stream collector validate taker
  volume; the history worker repairs NULL values only on closed candles and
  shares its page budget with resumable funding-rate backfill and gap repair.
- `taker_buy_ratio` and `funding_rate` are available to A1 studies and the A2–A4
  research paths. Funding prints are attached in O(n) only when requested and
  only through the corresponding candle close. Plain strategy backtests,
  SYNTH runs and bots remain unchanged.
- The research UI exposes both features with period bounds of 1–500. Funding
  history errors are logged without failing the worker tick.
- Open interest is explicitly out of scope: its historical endpoint is limited
  and does not provide the required durable history. Definitions and loading
  rules are in [ADR 026](../.adr/026-non-price-data.md).

## Phase A6a — Composite-score paper bots (implemented)

- Migration `0031_composite_bots` adds the composite strategy and nullable
  `signal_spec`. A bot freezes the matching run's components, last-fold
  weights, z-score window and entry/exit thresholds; changing or deleting the
  run does not alter the frozen signal.
- The bot and A3 backtest share the same score path. Composite bots use the
  newest 1,500 contiguous closed candles and attach funding only when their
  frozen components request `funding_rate`.
- Composite bots require a succeeded, owner-scoped, single-coin composite
  walk-forward run with matching symbol and interval, but paper approval is
  informational. Composite is paper-only. Rotation bots are supported by A6c;
  logistic bot attachment remains out of scope.
- Definitions are in [ADR 027](../.adr/027-composite-paper-bots.md).

## Phase A6b — Signal decay monitoring (implemented)

- `backend/monitor.py` computes a read-only `BotMonitor` from the linked
  successful walk-forward run, closed candles and strategy intents. No
  migration or trading-path change is required.
- A shadow replay uses `simulate_coin` with the linked request's costs and
  sizing. Composite parity records the frozen-score decision callback along
  the simulated position path; live and research IC use A1 forward returns
  and Spearman correlation with the ADR's overlap correction.
- Live analysis is bounded to the newest 1,500 bars and 1,000 warm-up bars,
  then to the newest gap-free run. Strategy intents are candle-aligned;
  stop-loss/BTC-guard exits are reported separately.
- `GET /paper/bots/{id}/monitor` and the on-demand Bots-panel monitor expose
  status, decay metrics and parity. Missing/deleted research returns
  `no_research`; only unsupported strategies return `unsupported`.
- Definitions are in [ADR 032](../.adr/032-decay-monitor.md).

## Phase A6c — Rotation decay monitoring (implemented)

- Rotation bots use the same owner-matched successful-research gate and
  read-only `BotMonitor` route as other supported bots. The live window uses
  the first-symbol clock and the worker's aligned multi-symbol series.
- `simulate_rotation` reconstructs the frozen request with bot parameters,
  `start = anchor = len(warmup)`, so the first live candle is the first
  rebalance. Hedge-enabled bots reuse worker funding attachment and its
  `funding_btc` buckets; IC remains null for rotation.
- Parity originally matched per-timestamp multisets of `(action, symbol,
  leg)`, labelled `signal` fills spot and hedge open/close fills hedge, and
  excluded rebalance-kind fills and the newest live bar. After ADR 038, spot
  parity is reconstructed by a fixed-budget runtime shadow conditional on
  observed fills, while hedge parity remains research-simulation based.
  `rotation_risk` reductions are counted as risk exits rather than alpha
  parity mismatches. The UI shows symbols, hedge tags and optional
  hedge-action counts.
- The monitor remains observational: no bot, intent, order or execution state
  is changed. Definitions are in [ADR 032](../.adr/032-decay-monitor.md).
