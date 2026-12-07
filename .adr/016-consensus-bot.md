# ADR 016: Consensus bot with tiered size, hard stop and Bitcoin guard

## Status

Accepted as code for paper and Demo Trading. Consensus remains refused on
mainnet because it has no walk-forward research (ADR 020); other strategies
with approved walk-forward research may use the live venue under ADR 017.

## Context

The owner asked for a bot that applies fixed risk rules instead of discretion:
size by signal strength, a hard stop that is never averaged down, and a cut
when Bitcoin falls fast. The on-chain signals of the source idea (copying large
wallets, holder counts) are not available for Binance Spot pairs.

## Decision

- Strategy `consensus` counts which of `sma_cross`, `rsi_reversion` and
  `ma_deviation` (default parameters) give BUY on a closed candle. One, two or
  three agreeing strategies size the entry at `tier1_pct`, `tier2_pct` or
  `tier3_pct` of free USDT (defaults 5, 8, 40), never above the bot's
  `order_notional_usdt`.
- The position closes when any strategy that opened it gives SELL.
- Every minute the worker compares the 1m price with the entry price and sells
  everything at `stop_loss_pct` below it (default 20). After a stop the bot
  does not enter again until a closed candle has no BUY vote.
- When the Bitcoin 1m close is `btc_drop_bps` (default 250) or more below the
  close one hour earlier, the bot sells half its position, at most once per
  hour, and does not open a position.
- Stop and guard are SELL intents with detail `stop_loss` or `btc_guard`. They
  go through the same executor, risk gates and idempotent order ids as every
  other intent. `paper_bots.state` (migration `0020`) keeps the entry price,
  the voters and the time of the last halving.
- Coin backtests apply the same rules on bar closes; the Bitcoin guard applies
  to intervals of one hour or less and compares Bitcoin closes exactly one hour
  apart by time, so a hole in the stored candles skips the check.

## Consequences

- The stop is a market sell after the price is seen, so a gap fills below the
  stop level.
- Entries below the exchange minimum notional are rejected: with small free
  balances the 5% tier may not trade.
- Member strategies use default parameters; they are not tunable per bot.

## Review follow-up

- A stop that fills only in part (Demo) keeps selling on later minute checks even if the price recovers, and the bot counts as stopped once the position is closed.
- While a stop is waiting, the strategies' own exit is not queued, so the stop keeps its lockout. A waiting Bitcoin guard sale becomes the full exit instead of selling half.
- A Demo position that is closed because no sellable lot is left clears the bot's position state, including an unfinished stop.
- The Bitcoin guard is checked again when a queued entry executes; the entry is rejected with `btc_guard`.
