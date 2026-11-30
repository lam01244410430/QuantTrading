# Binance public market data and manual paper trading

**Owner decision:** 2026-11-30. Use virtual money with real Binance Spot
prices. Do not collect exchange API keys or send live/testnet orders.

## Product boundary

- Dashboard candles use the ten allowlisted `*USDT` Spot markets from
  Binance's public, unsigned `data-api.binance.vision` endpoint.
- Manual BUY/SELL orders are virtual and account-scoped. Synthetic replay
  uses its original tables and CLI.
- Backtests remain `SYNTH`-only; the canonical engine and fixture are
  unchanged.
- No signed/private endpoints, exchange credentials, live/testnet orders,
  billing, or AWS deployment are part of this feature.

## Market data

The worker polls `15m` and `1d` klines once per minute at second 5.
`QT_BINANCE_API_URL` may override the base URL; `QT_MARKET_SYNC_ENABLED=0`
disables network sync while leaving order matching enabled. Empty series
request 500 rows; populated series request 3. Malformed rows are skipped and
counted. Closed candles are immutable on conflict; exchange candles never
write to `candle_outbox`.

`GET /api/v1/markets` reads PostgreSQL only and reports the latest 15m close,
change relative to the open exactly 24 hours earlier (or null when missing),
and latest bar open time. The candles API includes the latest open Binance
bar; synthetic candles and backtests remain closed-only.

## Virtual balances and orders

The first account/order request lazily creates 10,000 virtual USDT for the
signed-in admin. Operations are transactional and lock that admin's balance
rows in asset order. Amounts use Decimal under the engine accounting context
and are quantized to 8 decimal places. The default fee is 0.1% in USDT.

- MARKET orders fill at the latest 15m close. Missing or older-than-30-minute
  prices return `503 price_unavailable`.
- MARKET and LIMIT order notional must be at least 5 USDT, using the latest
  15m close or the limit price respectively. Smaller orders return
  `422 min_notional` without changing balances.
- MARKET BUY spends notional plus fee from free USDT and credits base asset.
  MARKET SELL debits free base quantity and credits proceeds after fee.
- LIMIT BUY reserves `quantity × limit × (1 + fee)` USDT. LIMIT SELL reserves
  base quantity; cancellation releases the reservation.
- Once per minute, LIMIT BUY matches when close ≤ limit and LIMIT SELL when
  close ≥ limit. Fills use the limit price, not the candle close.
- Insufficient free balance returns `409 insufficient_balance` without
  changing account state. Non-open cancellation returns `409 order_not_open`;
  unknown or other-owner orders return `404`.

The dashboard refreshes prices, candles, balances and orders every 30 seconds.
Equity values USDT and priced non-USDT holdings using the latest available
price, skipping unpriced assets. No real or testnet order is submitted.

## Acceptance criteria

- Market access uses only public unsigned klines and is isolated from
  synthetic backtests/outbox processing.
- BFF writes require same-origin CSRF validation; unknown keys are rejected
  without reflection.
- API responses use decimal strings and are scoped to the authenticated
  admin.
- Compose tests run with sync disabled; one local smoke verifies public BTC
  candles with sync enabled.
