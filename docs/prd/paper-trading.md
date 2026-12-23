# Binance public market data and manual paper trading

**Owner decision:** 2026-11-30. Use virtual money with real Binance Spot
prices. Do not collect exchange API keys or send live/testnet orders.

## Product boundary

- Dashboard candles use the ten allowlisted `*USDT` Spot markets from
  Binance's public, unsigned `data-api.binance.vision` endpoint.
- Manual BUY/SELL orders are virtual and account-scoped. Synthetic replay
  uses its original tables and CLI.
- Dashboard coin backtests use a separate historical simulator; the canonical
  `SYNTH` engine and fixture are unchanged.
- No signed/private endpoints, exchange credentials, live/testnet orders,
  billing, or AWS deployment are part of this feature.

## Market data

The worker polls all six `1m`, `15m`, `1h`, `4h`, `1d`, and `1w` klines per
supported symbol once per minute at second 5, with at most five concurrent
series fetches. Empty series request 500 rows; populated series request 3.
`QT_BINANCE_API_URL` may override the base URL; `QT_MARKET_SYNC_ENABLED=0`
disables network sync while leaving order matching enabled. Empty series
request 500 rows; populated series request 3. Malformed rows are skipped and
counted. Closed candles are immutable on conflict; exchange candles never
write to `candle_outbox`.

`GET /api/v1/markets` reads PostgreSQL only and reports the latest 1m close
(falling back to 15m when no 1m row exists), change relative to the 15m open
exactly 24 hours earlier (or null when missing), and the latest 15m bar open
time. The candles API includes the latest open Binance bar; synthetic candles
and backtests remain closed-only. Authenticated public depth, trades, and
24-hour ticker routes use Redis caches (2 seconds for depth/trades and
5 seconds for ticker); trade rows are returned newest first.

## Virtual balances and orders

The first account/order request lazily creates 10,000 virtual USDT for the
signed-in admin. Operations are transactional and lock that admin's balance
rows in asset order. Amounts use Decimal under the engine accounting context
and are quantized to 8 decimal places. The default fee is 0.1% in USDT.

- MARKET orders fill at the latest 1m close. Missing or older-than-5-minute
  prices return `503 price_unavailable`.
- MARKET, LIMIT and STOP_LIMIT order notional must be at least 5 USDT, using
  the latest 1m close or the limit price respectively. Smaller orders return
  `422 min_notional` without changing balances.
- MARKET BUY spends notional plus fee from free USDT and credits base asset.
  MARKET SELL debits free base quantity and credits proceeds after fee.
- LIMIT and STOP_LIMIT BUY reserve `quantity × limit × (1 + fee)` USDT. SELL orders reserve
  base quantity; cancellation releases the reservation.
- Once per minute, LIMIT BUY matches when close ≤ limit and LIMIT SELL when
  close ≥ limit. STOP_LIMIT BUY triggers at close ≥ stop; SELL triggers at
  close ≤ stop, then checks the limit in the same pass. Fills use the limit
  price, not the candle close.
- Insufficient free balance returns `409 insufficient_balance` without
  changing account state. Non-open cancellation returns `409 order_not_open`;
  unknown or other-owner orders return `404`.

The dashboard refreshes ticker every 5 seconds, depth/trades every 2 seconds,
and candles every 10 seconds for 1m or 30 seconds otherwise.
Equity values USDT and priced non-USDT holdings using the latest available
price, skipping unpriced assets. No real or testnet order is submitted.

## Paper risk controls

Per-admin defaults are a 5000 USDT maximum BUY notional, 50% maximum
position, and 500 USDT daily loss limit. UTC day-start equity is snapshotted
once per day. BUY requests check halt, order notional, daily loss, then
projected position. Increase-exposure risk valuation requires every positive
non-USDT holding to have a positive 1-minute close no older than five minutes;
a missing or stale mark refuses a new BUY as `price_unavailable` and pauses BUY
limit matching without writing an incomplete day-start baseline. Resting BUY
LIMIT and STOP_LIMIT notional for the same market also counts toward the
position cap. If the daily loss limit is breached, BUY matches pause while
orders stay open; STOP_LIMIT orders may still trigger, and SELL matches
continue. SELL remains available to reduce risk unless halted.
Emergency halt cancels every open paper order and releases its reservation
in the same transaction. Resume clears only the halt state. These controls
use virtual balances and public prices only; they never submit exchange orders.

## Acceptance criteria

- Market access uses only public unsigned klines and is isolated from
  synthetic backtests/outbox processing.
- BFF writes require same-origin CSRF validation; unknown keys are rejected
  without reflection.
- API responses use decimal strings and are scoped to the authenticated
  admin.
- Compose tests run with sync disabled; one local smoke verifies public BTC
  candles with sync enabled.

## Paper strategy bots

Server-side SMA-cross, Wilder-RSI, MA-deviation, breakout, momentum and consensus ([ADR 016](../../.adr/016-consensus-bot.md)) bots evaluate closed Binance Spot candles
for the allowlisted markets and intervals. Creation and restart baseline to the
later of the latest closed candle and the last wall-clock interval open, so
only later candle closes can trigger an action. Before each signal, the bot's
virtual position is clamped to its shared free-plus-locked base holdings, so
manual sales are reflected. Bot order size is 10–1,000,000 USDT. Each bot order
uses the same MARKET paper-order function, virtual balances, fees, and risk
gates as a manual order. A halt stops all owner bots; resume does not restart
them. Rejected actions are recorded without stopping the bot. Bots never
access exchange credentials or submit live/testnet orders. Coin backtests
remain separate historical simulations.
