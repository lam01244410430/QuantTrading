# Active context

**2026-12-01 — Binance Spot-style paper-trading UI and market data.** Baseline:
`main` at `0001e428`; working branch:
`devin/1796048454-binance-style-trade-ui`. Preserve public unsigned Binance
data and virtual-only execution: no keys, signed/private endpoints, live or
testnet orders, or AWS deployment. Backtests remain SYNTH-only.

Implemented six candle intervals, 1m paper pricing and equity, cached public
depth/trades/ticker APIs, STOP_LIMIT orders, authenticated same-origin BFF
routes, and the responsive Trade view with a client-side Backtest tab.
Background order feedback stays isolated from refresh errors; public
depth/trades cache for 2 seconds and ticker for 5 seconds. API/UI contracts,
ADR, PRD, OpenAPI, and session memory are updated. Web checks passed (64
tests); the Compose backend suite passed (65 tests) with market sync disabled.
With sync enabled, all six BTCUSDT intervals returned candle data and the BFF
returned live depth, trades, and ticker. Full-page 1440×900-viewport screenshots
are saved at `/home/ubuntu/qt-binance-screenshots/`. The local Compose stack
remains running with market sync enabled.
