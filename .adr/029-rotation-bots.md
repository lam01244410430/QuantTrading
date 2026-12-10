# ADR 029: Research-backed rotation bots

## Status

Implemented for paper and exchange testnet bots.

## Context

Rotation walk-forward runs already select cross-sectional strategies. A bot needs
to trade several symbols on the same candle clock and keep those holdings across
rebalances. R2b recorded a deflated-Sharpe probability of 0.7456 with a 60-bar
momentum period, two slots and a seven-bar rebalance interval.
[R2b research artifact](../research/deflated-sharpe-2026-12/R2b.json)

## Decision

- Require an owner-scoped, succeeded rotation walk-forward run with matching
  symbol, interval and rotation configuration on both venues. Store that
  configuration in `rotation_spec` and freeze `period`, `top_k` and
  `rebalance_bars` from the last fold. Explicitly relinking research at restart
  freezes the replacement run's last-fold parameters. Exchange creation and
  start also require the existing research approval, including a good verdict,
  freshness and the 0.6 deflated-Sharpe threshold.
- Support regular features with the existing candle inputs. Reject composite
  features, `funding_rate`, `taker_buy_ratio`, `risk_pct`, client-supplied `params`
  and the live venue. `exchange` runs in testnet mode.
- Use the first symbol's closed candle as the clock. Rank features on aligned
  bars, apply the absolute filter and BTC regime when available, and use the
  frozen rebalance interval. Skip symbols without usable bars and leave their
  holdings alone. A fully unready universe keeps its previous rebalance time.
- Use `order_notional_usdt` as the total budget for one rebalance. A new BUY gets
  the budget times its target weight. Equal weights use `1 / top_k`, and inverse
  volatility splits the selected slots' share using reciprocal ATR shares. A
  SELL targets the symbol's full held quantity, subject to available balance and
  venue filters. A position that remains selected generates no order.
- Store per-symbol quantities and target weights as decimal strings in
  `state.positions` and `state.target`. Store the rebalance candle open in
  `state.last_rebalance_open_ts`. Rotation keeps `position_qty` at zero.

## Consequences

- Migration 0032 adds the nullable JSONB `rotation_spec` and expands the
  strategy constraint. Downgrading deletes rotation bots.
- A rebalance can create several symbol-specific intents. The existing bot event
  log retains one event per candle. Individual outcomes are recorded on the
  intents and orders.
- **UNDECIDED** — Support for cumulative-trials `N=38` when re-running research
  through the API. New API runs count trials per grid.
- **UNDECIDED** — The testnet capital value for `order_notional_usdt` is Lam's
  call. Each BUY uses its weight of that total.
