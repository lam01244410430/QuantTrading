# ADR 017: Capped strategy bots on Binance mainnet

> Numbering note: two legacy ADR files share number 017. This document is the
> capped live/mainnet strategy-bot decision; the other is
> [statistical robustness](017-statistical-robustness.md). The filenames are
> stable and must be used in new references because renumbering either file
> would break external links.

## Status

Accepted as implemented risk-control code. Whether any real-money bot exists is
an operational state, not part of this ADR; tests use a fake exchange.
Replaces the "manual orders only" clause of
[ADR 013](013-mainnet-manual-orders.md); the rest of ADR 013 stands.
Builds on [ADR 016](016-consensus-bot.md).

## Decision

- A bot has a third venue, `live` (migration `0021`). A strategy with
  walk-forward support may use it only while the backend runs in `live` mode
  and only with `order_notional_usdt` equal to 10. `risk_pct` is not accepted:
  the fixed entry size makes volatility sizing inapplicable. Sandbox bots
  (`exchange`) are still refused on mainnet, and a `live` bot is refused
  everywhere else, so a position bought in one account is never sold from the
  other. The research gate in ADR 020 must approve a matching run at creation
  and start; `consensus` is schema-allowed but cannot pass that gate because
  it has no walk-forward run.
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
  `live_bots_disabled` unless the bot belongs to that user and has venue
  `live`, with `live_order_cap` above 10 USDT, and with `live_bot_capital`
  above the total. Sales are not capped by the bot entry or capital ceilings.
  Manual orders keep the 20 USDT cap.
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
- Exchange/live non-consensus SELL signals persist as exit retries until the
  booked position is flat; paper bots remain signal-driven. After a filled
  SELL, any stepped-down remainder below the exchange's minimum quantity or
  minimum notional is booked as zero for every strategy, including consensus.

## Consequences

- The cap counts cost at entry, not market value, and does not count manual
  orders or coins the account already holds.
- A 20% stop on a 10 USDT entry sells about 8 USDT, above the 5 USDT minimum
  (1 USDT for DOGE). A position that has lost more than half its value can
  still fall under the minimum and stay unsold.
- With 10 USDT entries the half sale is almost always replaced by a full sale.
- Changing either cap or allowing a strategy without walk-forward support is
  a code change with its own review.

## Amendment — 2026-12-07

The original consensus-only strategy restriction is expanded: any strategy
with walk-forward research may use the live venue under the same fixed 10 USDT
entry, 50 USDT total capital cap, live-mode restriction, password confirmation
and create/start research gate. This follows the 2026-12-07 research sweep,
where `rsi_reversion` on `TRXUSDT 1d` and `momentum` on `DOGEUSDT 1d` passed
the research gate. `consensus` remains accepted by the live schema but is
blocked in practice with `research_required`, because it has no walk-forward
research.

Non-consensus bots do not record `state.entry_price` through `_book_entry`.
Consequently `_live_bot_capital` counts each held position without an entry
price as a full 10 USDT entry. This is an intentional conservative fallback;
`_book_entry` is unchanged.
