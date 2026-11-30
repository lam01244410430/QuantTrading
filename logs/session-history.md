# Session history

## 2026-11-30 — Devin

Added the five-layer agent memory structure and the rule to plan work by layer and update memory and logs alongside project changes. Documented the implemented backtester, synthetic paper replay, dashboard and AWS hosting configuration. No runtime code or fixture changes and no deployment.

Verified with root pytest, web typecheck and Vitest, and the stubbed AWS deploy-script tests. The live Compose stack and AWS host were not exercised.

## 2026-11-30 — Devin

Implemented the owner-approved Binance public Spot market-data and virtual
manual paper-trading feature on `devin/1796029040-binance-paper-trading`.
Added worker-side 15m/1d kline sync, market and paper APIs, isolated balance
and order tables, BFF routes/contracts, dashboard market chart and trading
desk, tests, OpenAPI, ADR 005, and the paper-trading PRD. Backtests remain
SYNTH-only. No exchange credentials, signed endpoints, testnet/live orders,
PR, or AWS deployment.

Verification: web typecheck passed, Vitest reported 54 tests passed, and
`npm run build` passed. The Compose suite first reported 49 passed and one
failure where the test expected a differently formatted zero reservation;
after correcting that expectation, the affected test passed (1 passed). The
Compose startup initially encountered an overlapping BFF subnet while the
separate PR #6 stack was running; using an isolated local subnet resolved it.
With worker market sync enabled, the local smoke returned 500 BTCUSDT candles
for both 15m and 1d and `/api/v1/markets` returned a BTCUSDT price. Compose
remains running; the dashboard was not visually inspected.

## 2026-12-01 — Devin

Implemented the Binance Spot-style paper-trading view on
`devin/1796048454-binance-style-trade-ui` from the merged `0001e42` baseline.
Added `1m/15m/1h/4h/1d/1w` public candle sync and charting, 1m paper execution
and equity pricing, STOP_LIMIT orders, cached public depth/trades/ticker APIs,
same-origin authenticated BFF routes, and the three-column Trade UI with
separate order feedback. Backtests remain SYNTH-only. Updated OpenAPI, API and
architecture contracts, database documentation, PRD, design system, ADR 005,
and repository memory. No exchange keys/private APIs, real or testnet orders,
AWS deployment, or PR creation.

Verification: web typecheck and build passed; Vitest passed 64 tests across 9
files. The full Compose backend suite passed 65 tests with one Starlette
deprecation warning while market sync was disabled. With sync enabled, the
worker ingested all six BTCUSDT intervals (486–509 candles each, as returned
by the API); authenticated BFF depth (20 levels), trades (30), and ticker
returned live data. Captured full-page screenshots with a 1440×900 viewport:
`/home/ubuntu/qt-binance-screenshots/trade-1440x900.png` and
`/home/ubuntu/qt-binance-screenshots/backtest-1440x900.png`. Compose remains
running with sync enabled.
