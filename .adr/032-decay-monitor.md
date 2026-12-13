# ADR 032: Bot decay monitor

## Status

Accepted.

## Context

Q6 (ADR 020) links a bot to the walk-forward run behind its parameters, and A6a
(ADR 027) freezes a composite signal from such a run. Nothing yet checks whether
the signal still behaves after the bot starts. A6b adds a read-only monitor that
compares a bot's live period with its research run and flags decay. A6c extends
the same monitor to multi-symbol rotation bots, including the paper hedge.

## Decision

- `GET /paper/bots/{id}/monitor` returns `BotMonitor`, computed on read from
  stored candles, the bot, its intents and the linked run. No new table, no
  migration, and no effect on trading: the monitor never stops a bot or places,
  changes or cancels an order.
- Scope: bots with a linked, succeeded, owner-matched walk-forward run and
  strategy `sma_cross`, `rsi_reversion`, `ma_deviation`, `breakout`,
  `momentum`, `composite` or `rotation`. A bot without a linked run (consensus
  always, or a deleted, failed or mismatched run) gets `status = "no_research"`.
  Strategies outside the supported set get `status = "unsupported"`. Every
  metric is null in either gated state.
- **Live window:** the bot's closed candles with `open_ts >= live_start`,
  where `live_start` = the open of the candle in progress at
  `paper_bots.created_at` (the first candle the bot decides on, per
  `_baseline_open`), up to the newest closed candle,
  capped at the newest 1,500 live bars. Indicator warm-up uses up to 1,000
  bars before `live_start`. If the live window has a gap (missing bars), the
  monitor uses only the newest gap-free run and reports `gap = true`.
- **Shadow backtest:** the research decision rule replayed over the live window
  with the research run's costs and sizing (`fee_rate`, `slippage_bps`,
  `allocation_pct`, `starting_capital`, `risk_pct`), through `simulate_coin`
  with `start = live_start` index:
  - plain strategies: `strategy` and the bot's `params` (equal to the run's
    last-fold parameters by ADR 020);
  - composite: `decide_at` from `composite_signal`'s scoring path with the
    bot's frozen `signal_spec` (ADR 027).
  - rotation: align all configured symbols with the worker's `align()` helper,
    reconstruct `RotationRequest` from the frozen `rotation_spec` and bot
    parameters, then call `simulate_rotation` with `start` at the live-start
    index and a cadence-aligned `anchor`. The anchor shift preserves the bot's
    original `first_live_open + k * rebalance_bars * interval` cadence when
    the live window slides; without a shift, the first live candle is the
    first scheduled rebalance.
    After a gap, the bot measures from its last actual rebalance, so parity
    across a gap is approximate; `gap = true` flags it.
    Hedge-enabled rotations attach funding with `attach_funding` and build
    `funding_btc` from the configured hedge symbol's funding buckets exactly
    as the worker does.
  Reported: `live_bars`, `live_return_pct`, `live_sharpe` (annualised with
  `BARS_PER_YEAR[interval]`, as in the research report), `live_fills`, and the
  Sharpe comparison use the shadow equity curve for both single-coin and
  rotation simulations.
- **Decision parity:** shadow BUY/SELL decision bars versus the bot's
  `paper_bot_intents` (`open_ts`, `action`) in the same window.
  `decisions_matched`, `decisions_missed` (shadow decided, bot did not),
  `decisions_extra` (bot decided, shadow did not), and the first 10
  differences `{time, expected, actual}`. Only strategy intents count:
  intents whose `open_ts` is a candle open, whatever their status or detail
  (an exchange fill sets `detail = "exchange"`), except risk exits. Risk exits
  (`detail` `stop_loss` / `btc_guard`, keyed at check time) are excluded and
  counted as `risk_exits`. The newest closed bar is excluded because its
  next-open fill has not happened yet. Single-coin parity compares the action
  label. Rotation parity compares the per-timestamp multiset
  `(action, symbol, leg)`: shadow `signal` fills are spot, `hedge_open` and
  `hedge_close` fills are hedge, and `rebalance` fills are excluded because
  bots do not resize held positions. Actual futures-market intents are hedge;
  other rotation intents are spot. Rotation differences include `symbol` and
  `leg` (`spot` or `hedge`), and `hedge_actions` counts actual hedge intents in
  the parity window. It is null for non-rotation bots and rotations without an
  enabled hedge, and an integer (including zero) for hedge-enabled rotations.
  Stops, restarts, risk halts, risk exits or failed orders can cause
  differences; parity is reported, not part of the decay rule.
- **Return decay test:** with research out-of-sample Sharpe `S_R`
  (`walk_forward.out_of_sample_sharpe`), live Sharpe `S_L`, `n` live bars and
  `B = BARS_PER_YEAR[interval]`:

  ```
  sharpe_z = (S_L − S_R) · sqrt(n / B)
  ```

  Under no decay a per-bar Sharpe estimate has standard error ≈ 1/sqrt(n), so
  `sharpe_z` is approximately standard normal. `S_L` undefined (no variance,
  e.g. never in the market) counts as 0.
- **IC decay test (composite only):** `h = signal ic_horizon`, taken from
  the run's `request.composite.score.ic_horizon`. Score `s_t` = the frozen
  composite score; target = `alpha_study._forward_returns(bars, h)`
  (open t+1 to open t+1+h, so no lookahead).
  - `live_ic` = Spearman (`alpha_study._spearman`) of `(s_t, target_t)` over
    live bars where both are defined.
  - `research_ic` = the same on the run's out-of-sample period (from the first
    fold's `test_start` to the last fold's `test_end`), with the same frozen
    spec over the stored candles.
  - `ic_z = (live_ic − research_ic) · sqrt(m / h)`, with `m` the live pairs;
    `/h` corrects for overlapping h-bar targets.
  - Non-composite bots, including rotation: all IC fields null.
- **Status:**
  - `insufficient_data` if `n < 30` live bars (composite IC also needs `m ≥ 30`;
    with fewer pairs only the IC fields are null);
  - else `decay` if `sharpe_z < −2` or `ic_z < −2`;
  - else `ok`.
  `reasons` lists which test fired (`sharpe`, `ic`). Thresholds are module
  constants `MONITOR_MIN_BARS = 30`, `MONITOR_Z = −2`.
- Numbers are decimal strings with 4 decimals (z and IC), as in study reports.
- UI: each bot card in the Bots panel has a "Decay monitor" line. It loads the
  monitor on demand (button) and shows:
  - the status badge (`ok` / `decay` / `insufficient data` / `no research` / `unsupported`);
  - live bars;
  - live versus research Sharpe with `sharpe_z`;
  - live versus research IC with `ic_z` (composite);
  - decision parity counts, including optional hedge actions;
  - rotation difference symbols and a hedge tag when the leg is hedge.
  EN/VI/ZH.

## Daily Telegram report

The worker adds a read-only A6b monitor section to its daily UTC Telegram report
after 00:05. A decay warning repeats each UTC day while a bot remains decaying;
there is no transition state or migration. The report never changes bots,
intents or orders.

## Consequences

- A user sees when a bot's live behaviour falls significantly below its
  research, and whether the bot actually made the research rule's decisions.
- The tests are approximate (normal approximation, overlapping targets
  corrected by `h`), and a warning is not proof of decay: 1 in about 44
  windows flags by chance with `z < −2`.
- The monitor measures the signal on candles, not execution: fill prices,
  depth and fees of the actual paper orders are not compared (cost
  calibration is separate work).
