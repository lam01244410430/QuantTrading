# ADR 013: Opt-in Binance mainnet orders, manual only, capped per order

## Status

Accepted by the owner as code only. Not deployed: production stays on Demo
Trading until the owner sets the variables below, and every real-money test
order needs the owner's approval. Extends [ADR 012](012-testnet-exchange-orders.md).

## Decision

- `QT_EXCHANGE_MODE=live` sends orders to Binance mainnet
  (`api.binance.com`, `ws-api.binance.com`). The API and worker refuse to
  start in `live` unless `QT_LIVE_TRADING=real-money` is also set. The
  adapter accepts the mainnet host only in that mode; every other
  `binance.com`/`binance.us` host is still refused.
- The shared key comes from `QT_BINANCE_LIVE_API_KEY` and
  `QT_BINANCE_LIVE_API_SECRET`. The testnet variables are never read in
  `live`, and stored per-user keys are bound to the environment `mainnet`, so
  a sandbox key is never sent to mainnet or the reverse.
- Manual orders only. `place_order` refuses any bot order with
  `live_bots_disabled`, and an exchange bot cannot be created in `live`.
- Every order is refused with `live_order_cap` when quantity times the higher
  of its protection price and the reference price exceeds 20 USDT
  (`LIVE_MAX_ORDER_NOTIONAL_USDT`, a constant, not configuration). The user's
  own risk limits, the kill switches, the rate limit and reconciliation apply
  unchanged.
- Switching into or out of `mainnet` uses the existing environment switch
  (no active orders) and turns `live_enabled` off for every user: consent
  given for test funds is not consent for real money.
- The dashboard panel shows a real-money warning and labels in `live`.

## Consequences

- The mainnet key should allow Spot trading only, with withdrawals off and
  the server IP as the only allowed address. The app cannot check this.
- Raising the cap or allowing bots is a code change with its own review.
- Not tested against mainnet; tests use a fake exchange.
