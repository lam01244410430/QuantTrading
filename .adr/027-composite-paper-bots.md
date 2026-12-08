# ADR 027: Composite-score paper bots

## Status

Accepted.

## Context

A3 (ADR 024) scores a single coin by z-scored A1/A5 features and trades
`score > entry` / `score < exit`, with weights and the z-score window chosen per
walk-forward fold. Q6 (ADR 020) links a bot to the walk-forward run behind its
parameters. Until now composite, rotation and logistic runs could not be linked
(`research_mismatch`). A6 lets an A3 single-coin composite signal run as a paper
bot, frozen exactly as the newest walk-forward window chose it, so its live
decisions can later be compared with the research (A6b: decay monitoring).

## Decision

- New bot strategy `composite` (migration `0031`: strategy check constraint
  gains `'composite'`; new nullable column `paper_bots.signal_spec JSONB`;
  downgrade deletes composite bots, drops the column and restores the old
  constraint, like migration `0020`).
- A composite bot is **paper only**. `venue` `exchange` or `live` is refused
  by the request schema with `composite: paper bots only`. Rotation (A2,
  several coins) and logistic (A4) runs stay unattachable: rotation needs a
  multi-coin bot, and A4 did not beat its baseline on production data.
- Weights are frozen at the 4-decimal precision of the stored report, so a
  score within rounding of a threshold can differ from the backtest's
  full-precision weights.
- Request: `{strategy: "composite", name, symbol, interval,
  order_notional_usdt, research_run_id}`. `research_run_id` is required
  (`composite: research run is required`); `params` and `risk_pct` are not
  accepted (`composite: parameters come from the research run`,
  `composite: risk_pct is not supported`).
- The run must be this user's succeeded walk-forward run with
  `request.composite` set and no `rotation`, of the same symbol and
  interval; otherwise `research_not_found` / `research_mismatch` (409), as
  in ADR 020. Its approval result is shown but does not block a paper bot.
- At creation the server freezes the signal from the run into
  `signal_spec`:

  ```
  signal_spec = {
    components: request.composite.score.components,   # feature, period, direction
    weights: result.composite.weights,  # the last fold's weights as reported (4 decimals)
    zscore_bars: walk_forward.folds[-1].params.zscore_bars,
    entry: request.composite.entry, exit: request.composite.exit,
  }
  params = {"zscore_bars": signal_spec.zscore_bars}
  ```

  Later edits or deletion of the run do not change a running bot; deleting
  the run only clears `research_run_id` as in ADR 020.
- Decision at each newly closed bar (`composite.composite_signal(spec, bars,
  position_open)`, shared by the bot and the backtest code path):
  features from `features.compute` over the given bars, `rolling_zscores`
  with `spec.zscore_bars`, `time_series_scores` with `spec.weights`, then the
  A3 rule on the newest bar: flat and `score > entry` → BUY; holding and
  (`score < exit` or score undefined) → SELL. If the weights sum to zero
  (every IC had the wrong sign) the score is always undefined: the bot never
  enters and exits a held position.
- The bot loads the newest 1,500 closed bars of its series (other strategies
  keep 500), cut to the newest gap-free run as today. The largest valid spec
  needs 500 (period) + 500 (z-score window) + 2 bars. Window features
  (momentum, volatility, MA gap, range position, volume ratio, taker-buy
  ratio, funding) equal the backtest's values at the same bar; Wilder-smoothed
  RSI and ATR share depend on all earlier bars and are approximations over
  1,500 bars.
- `funding_rate` components attach funding prints with the A5 rule
  (`attach_funding`, moved from `worker.py` to `backend/funding.py` so bots
  and the worker share it).
- Sizing and execution are unchanged: `order_notional_usdt` per entry and the
  existing paper intents, orders and risk halts.
- `GET /paper/bots` returns `signal_spec` for composite bots (null for
  others).

## Parity

Replaying N ≤ 1,500 contiguous bars one at a time through `bots.decide` gives
the same BUY/SELL bars as a backtest of the same bars with the frozen weights
and z-score window, because every feature is causal and both use the same
`composite_signal` path. A test checks this on a seeded random series that
produces several entries and exits.

## Consequences

- A composite signal can run in paper trading with exactly the weights its
  research chose, and nothing else changes for existing bots.
- Real money or sandbox trading of composite signals needs a separate owner
  decision and ADR.
- A6b (next) compares a bot's live decisions, returns and the live rolling
  IC of its score with the linked run, and flags decay.
