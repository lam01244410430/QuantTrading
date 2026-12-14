# ADR 031: Hedge execution for paper rotation bots (J1)

## Status

Accepted — implements the paper half of `docs/design-short-hedge.md`
(ADR 030 §7.1) on branch `feat/hedge-execution`. Lam chose J1 on
2026-12-11 02:11 CST (hedge 25%, confirm 1) and the merge review of
main `a5491d3` found two blockers this ADR closes: (1) the worker never
attached funding data for hedge runs via the API, so the engine refused
them; (2) the bot layer had no hedge logic at all, so a created bot
would have silently run long-only like R2b.

## Context

Round 6 (docs/research-deflated-sharpe-results-round6.md) passed all
four pre-registered criteria for J1–J4. J1 is the best overall:
OOS Sharpe 1.0427, deflated 71.37% at N=66, 10/15 folds profitable,
verdict "good", holdout −9.59%. J1's config: rotation over 10 symbols
(BTCUSDT, ETHUSDT, BNBUSDT, SOLUSDT, XRPUSDT, DOGEUSDT, ADAUSDT,
TRXUSDT, LINKUSDT, AVAXUSDT), momentum, grid period [20, 60], top_k 2,
rebalance 7, equal weighting, absolute filter, regime SMA 200; hedge
short BTCUSDT perpetual 25% of capital, confirm 1 bar, stop 10%,
futures taker fee 0.0005, no trailing/partial/overlay; capital 10,000
USDT. The backtest code for that config is on main `a5491d3`; nothing
in it executes a hedge outside a backtest.

## Decision

### 1. Worker: fund the hedge run (`backend/worker.py`)

- `_needs_funding` returns True when `rotation.hedge.enabled`, even
  though the feature is `momentum` — the engine raises "hedge requires
  funding data" without funding, and funding is a property of the hedge
  leg, not of the long feature.
- `run_backtest` passes the attached BTC buckets as `funding_btc` to
  `simulate_rotation` / `walk_forward_rotation` (the hedge symbol's
  buckets from the aligned series). A disabled hedge still passes
  `None` and runs byte-identical to before. No other worker behaviour
  changes; the research gate, the verdict rule and trial counting are
  untouched.

### 2. Paper hedge execution (`backend/bots.py`, paper venue only)

State machine in `_decide_rotation`, mirroring the engine:

- **Open** — only at a rebalance bar, only with no longs left after
  that rebalance (sells issued in the same decide count as gone), only
  with no hedge open and no hedge intent already waiting, and only
  after `hedge_confirm_bars` consecutive BTC closes below the regime
  SMA. One hedge per bot, no pyramiding.
- **Close** — checked on every new candle, stop first (closed-bar high
  ≥ entry × (1 + `hedge_stop_pct`)), then reclaim (close ≥ SMA). The
  close reason sticks in state, so a close intent cancelled before it
  settles is recreated on the next tick instead of silently dropping
  the stop.
- **Funding** — accrued on every new candle while the hedge is open,
  print by print from `funding_rates` (positive rate pays the short),
  watermarked so a late-arriving print is still settled. A funding
  charge is floored at the free balance and `funding_pnl` records what
  actually moved.

Intents and fills (design §7.1):

- Hedge intents use the existing BUY/SELL actions with
  `market="futures"` and `detail="hedge_open"` / `"hedge_close"`. The
  `market` column has no check constraint, so no migration was needed.
- `_execute` routes them to a paper-only simulated fill that never
  touches `trading._place_order` or any exchange call: the open locks
  `hedge_pct` of the bot's capital, capped by shared paper USDT
  (`min(shared free+locked USDT, order_notional_usdt)`), as 1x isolated
  margin in the paper USDT balance and pays the futures taker fee. The
  open rule ensures there are no spot holdings. The close releases the
  margin with realised P&L less the close fee and settles funding through
  now. The fill price is the latest 1m close
  (`trading._required_price`); an unknown price leaves the intent
  pending instead of booking a made-up fill.
- The hedge lives in bot state under `hedge` (open: entry/qty/notional/
  margin/opened_ts/funding_pnl/funding_last_ms; flat: last close reason/
  price/time/realised P&L), never in `state.positions`; `position_qty`
  stays zero. Hedge events are recorded with the same detail as the
  intents.
- **Exchange/live venues reject hedge intents**
  (`hedge_futures_unavailable`). There is no futures adapter and no
  futures key in this branch — a testnet hedge bot is a separate,
  Lam-approved step (design §7.2).
- **Bot stop / delete** (design §4.3, third close trigger): stopping a
  bot settles its open hedge at the current price (latest 1m close,
  falling back to the latest closed bar at the bot's interval); without
  any price the hedge stays open in state and resumes on restart.
  Deleting a bot with an uncloseable hedge fails 409 `hedge_open`
  instead of stranding the locked margin in the paper account.

## Limits of this implementation (known, not hidden)

- The paper fill uses the latest 1m close, not the next daily open the
  backtest fills at, and the stop is checked on closed daily bars, not
  on intra-day mark price. A fast intra-day squeeze can pass the stop
  before the bot sees it at the next close — the same approximation the
  design records in §7 (live stop needs a conditional order on the
  exchange; paper has none). The paper bot therefore measures the
  decision logic, not the exact live fill.
- At open, effective hedge equity is the lesser of shared free+locked
  paper USDT and the bot's `order_notional_usdt`; the no-long open rule
  means there are no spot holdings to include. This keeps the shared
  account as the settlement pool without allowing one bot to size its
  hedge against other bots' capital budgets.
- No manual hedge-close endpoint: a hedge closes on stop/reclaim, on
  bot stop, or on bot delete (settle). A stopped bot's hedge freezes
  (no funding accrual, no stop) until restart.
- Trailing stop, partial close and the long+short overlay from round 5
  are engine options only. J1 uses none of them, and the execution
  layer does not implement them either: a config that enables
  `hedge_trailing_pct`, `hedge_partial_pct` or `hedge_allow_longs`
  would backtest with those exits but the paper bot would only honour
  stop/reclaim. The J1 bot-creation path must use the frozen J1 config.

## Consequences

- A J1 paper bot can now be created from a live-API run of the J1
  config (the run goes through the worker, so funding is attached) and
  will actually hedge instead of running long-only. Creating the bot is
  still a separate step, on a separate decision: this branch does not
  create any bot, merge, deploy, or trade.
- The offline J1 numbers do not transfer automatically: the live-API
  run uses train_bars 400 (17 folds, not the offline 15) and the
  verdict + deflated are recomputed there. The bot-creation chain is
  unblocked, not pre-approved.
- No schema/migration change. No new credentials, no new env, no new
  adapter. `backend/openapi.json` is unchanged (no schema change).

## Tests

- `backend/tests/test_worker_hedge_funding.py` — `_needs_funding` for
  hedge/disabled/plain/funding-rate requests, plus a full `run_backtest`
  with a fake engine proving the BTC buckets reach the engine (hedge
  fills > 0).
- `backend/tests/test_hedge_execution.py` — decide + simulated fills
  against a disposable database: open after confirm with isolated
  margin booked, no open while a long is still held, no double open,
  reclaim close with exact funding (40 prints × 2.5 = 100 USDT),
  stop-before-reclaim priority, exchange-venue rejection, stop-settle
  and delete guards.
