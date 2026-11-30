# ADR 005: Binance public market data with virtual manual paper trading

- **Status:** Accepted
- **Date:** 2026-11-30

## Context

The owner approved real Binance Spot prices for market selection and manual
paper trading, while excluding exchange API keys and real/testnet order
submission. The canonical backtest engine uses integer position units and
must remain isolated to `SYNTH`.

## Decision

- Poll only the unsigned public Binance Spot kline endpoint on
  `data-api.binance.vision`, configurable through `QT_BINANCE_API_URL`.
- Store supported 1m/15m/1h/4h/1d/1w candles as `binance/spot`; closed bars are immutable
  and do not enter the synthetic replay outbox.
- Keep manual virtual balances and orders in new `paper_balances` and
  `paper_trade_orders` tables, separate from synthetic replay tables.
- Execute MARKET orders at the latest 1m close. Match LIMIT and STOP_LIMIT orders against
  that close and fill at the limit price; stale prices are not executable.
- Expose data and paper routes through the authenticated API and same-origin
  BFF. Use Decimal accounting and the existing default fee rate.
- Cache public depth/trades/ticker data briefly in Redis. STOP_LIMIT orders
  trigger against close prices, without a private exchange API.
- Leave backtests SYNTH-only and unchanged.

## Consequences

The dashboard can show supported real-price candles and exercise BUY/SELL
workflows with virtual balances. Close-based fills do not model order-book
liquidity or guarantee an exchange execution. Public market data requires
outbound network access unless sync is disabled. No exchange credentials,
private endpoint, live/testnet order, billing integration, or AWS deployment
is introduced.
