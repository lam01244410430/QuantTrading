# ADR 018: Volatility-targeted entry size

## Status

Accepted.

## Decision

Coin backtests and bots accept an optional `risk_pct`, and both size an entry
through one function, `backend/sizing.py: entry_budget`.

- Volatility is the 14-bar average true range divided by the last close
  (`atr_share`), taken on the closed bars up to and including the signal bar.
  The fill bar is not used, so the size is known when the signal is.
- The entry spends `budget × risk_pct / 100 / atr_share`, never more than
  `budget`. One average bar move then costs about `risk_pct` percent of the
  budget. `budget` is `cash × allocation_pct` in a backtest and
  `order_notional_usdt` for a bot, so the existing setting stays the cap.
- Without `risk_pct` nothing changes: the whole budget is spent as before.
- With fewer than 15 closed bars the volatility is unknown: the backtest skips
  the entry and the bot records `REJECTED volatility_unavailable`.
- Everything after the budget is unchanged: order-book walk, fees, slippage,
  exchange filters and the risk gate.
- `consensus` sizes by tier and SYNTH has no strategy, so both refuse
  `risk_pct`.
- `paper_bots.risk_pct` (migration `0022`) is nullable; existing bots keep
  fixed sizing.

## Consequences

For the same bars and the same budget, a backtest and a paper bot buy the same
quantity when the fill price is the same (parity test in `test_trading.py`).
In practice a bot's budget is a fixed notional while a backtest's follows its
cash, so their sizes drift apart as the backtest equity changes.

Mainnet (`live`) bots are consensus only with a fixed entry (ADR 017, mainnet
consensus bots), so `risk_pct` never sizes a real-money order.
