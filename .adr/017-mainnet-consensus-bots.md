# ADR 017: Capped consensus bots on Binance mainnet

## Status

Proposed as code only. No real-money bot exists and none was run; tests use a
fake exchange. Replaces the "manual orders only" clause of
[ADR 013](013-mainnet-manual-orders.md); the rest of ADR 013 stands.
Builds on [ADR 016](016-consensus-bot.md).

## Decision

- A bot has a third venue, `live` (migration `0021`). Only a `consensus` bot
  can be created with it, only while the backend runs in `live` mode, and only
  with `order_notional_usdt` equal to 10. Sandbox bots (`exchange`) are still
  refused on mainnet, and a `live` bot is refused everywhere else, so a
  position bought in one account is never sold from the other.
- Every entry is 10 USDT (`LIVE_BOT_ENTRY_NOTIONAL_USDT`), not the 5/8/40%
  tiers: 5% of 50 USDT is below Binance's 5 USDT order minimum. The quantity
  is 10 USDT divided by the reference price at the top of the price band, so
  the worst accepted fill stays at or under 10 USDT.
- All of a user's `live` bots together hold at most 50 USDT
  (`LIVE_BOT_CAPITAL_USDT`): the sum of position quantity times entry price,
  plus 10 USDT for every entry sent but not yet booked. An entry that would
  pass it is refused with `live_bot_capital`. Both numbers are constants, not
  configuration.
- `place_order` enforces this itself: a bot order in `live` is refused with
  `live_bots_disabled` unless the bot is a `live` consensus bot of that user,
  with `live_order_cap` above 10 USDT, and with `live_bot_capital` above the
  total. Sales are not capped. Manual orders keep the 20 USDT cap.
- When the Bitcoin guard's half sale would be worth less than the symbol's
  minimum notional at the bottom of the price band, the bot sells the whole
  position instead. This applies to sandbox bots too.
- A `live` bot with an open position cannot be deleted (`bot_position_open`),
  so its position keeps counting toward the total until the bot sells it or
  the account no longer holds a sellable lot of the coin (sold by hand).
- Before a sale, a bot's booked position is lowered to what the account holds
  of the coin (Binance may take the buy fee in the coin), so a full sale
  leaves no remainder that would block the next entry.
- A server-verified bot SELL no larger than its booked position bypasses only
  `max_order_notional_usdt`. Every other user risk limit, `live_enabled`, kill
  switch, rate limit, idempotent intent ID and reconciliation still applies.

## Consequences

- The cap counts cost at entry, not market value, and does not count manual
  orders or coins the account already holds.
- A 20% stop on a 10 USDT entry sells about 8 USDT, above the 5 USDT minimum
  (1 USDT for DOGE). A position that has lost more than half its value can
  still fall under the minimum and stay unsold.
- With 10 USDT entries the half sale is almost always replaced by a full sale.
- Raising either number or allowing another strategy is a code change with
  its own review.
