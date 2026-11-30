# Admin dashboard and authentication

**Goal:** Let the seeded administrator inspect SYNTH and historical Binance Spot coin backtests and use virtual paper balances against public prices, without exposing FastAPI or its bearer token.

| Control or state | Current behavior |
| --- | --- |
| Sign in | Enter username/password and submit. Disable submit while pending and show a safe error on failure. Success sets an HttpOnly cookie and refreshes the page; the server verifies the session before rendering the dashboard. No self-registration. |
| Backtest parameters | Choose `1d (fixture)` or `15m (synth)` for `SYNTH`. Set starting capital, position size and fee rate. **Reset to contract defaults** returns the form to 1d, 10000.00, 50 and 0.001. |
| Run Backtest | Validate the form, submit to the BFF, and poll the queued/running run for a terminal result. Show field or request errors instead of treating an invalid or failed run as success. |
| Recent Runs / Refresh now | Select an owned run to inspect. Pending runs can be refreshed manually; failed runs show their error. Candles are loaded for the succeeded run's actual interval, not the current form selection. |
| Charts / Run Ledger | Show OHLC with simulated fill markers and an equity/net PnL toggle. Fills, Equity and Metadata tabs expose details, with explicit empty states when there is no data. |
| Market selector / chart | Choose a supported Binance `*USDT` market using the latest price and 24h change; inspect 1m/15m/1h/4h/1d/1w candles, refreshed every 10 seconds for 1m and every 30 seconds otherwise. Open candles are visible. |
| Paper trade desk | Submit virtual BUY/SELL MARKET, LIMIT or STOP_LIMIT orders; review fee-inclusive estimates, available-balance percentage, and safe 409/422/503 errors. Prices/matching use the latest 1m close; stop orders trigger at their threshold and then apply the limit rule. No exchange order is submitted. |
| Balances / Orders | Show free and locked assets, equity and PnL versus 10000 USDT, cancellable open orders, order/trade history and holdings. |
| Sign out | Post to the BFF to invalidate the session and clear the browser cookie; expired/revoked sessions require sign-in again. |

The dashboard badge reads “PAPER TRADING — virtual funds, real Binance prices.” Backtests may use bundled SYNTH candles or historical public Binance Spot candles and are never routed through the manual desk. See the [BFF API reference](../architecture/api-spec.md), [API contract](../api-contract.md), `web/src/app/page.tsx`, `web/src/components/` and `web/tests/`. Synthetic replay uses separate tables and remains available through its CLI.
