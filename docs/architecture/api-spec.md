# API surface reference

The [API contract](../api-contract.md) and [OpenAPI snapshot](../../backend/openapi.json) are authoritative for FastAPI. The table maps that interface to the browser-facing [BFF handlers](../../web/src/app/api); their paths, envelopes and some defaults differ intentionally.

| Browser → BFF | BFF → FastAPI | Input and successful response |
| --- | --- | --- |
| `POST /api/auth/login` | `POST /api/v1/auth/login` | JSON `{username, password}`. FastAPI returns a bearer, expiry and user. BFF sets `qt_session` and returns 200 `{ok:true,user}`, never the bearer. |
| `POST /api/auth/logout` | `POST /api/v1/auth/logout` | No body. FastAPI revokes the session and returns 204. BFF clears the cookie and returns 200 `{ok:true}`. |
| `GET /api/auth/me` | `GET /api/v1/auth/me` | FastAPI returns the admin identity; BFF returns 200 `{ok:true,user}`. |
| `GET /api/candles` | `GET /api/v1/candles` | `symbol` defaults to SYNTH, `limit` to 200 (FastAPI bounds 1–1000). Binance symbols accept `1m`, `15m`, `1h`, `4h`, `1d`, `1w`; SYNTH remains limited to `15m`/`1d`. BFF uses 1d unless the query interval is 15m; direct FastAPI defaults to 15m. Returns 200 `{ok:true,symbol,interval,candles}` at BFF (FastAPI omits `ok`). |
| `GET /api/markets` | `GET /api/v1/markets` | DB-only quotes for the supported Binance Spot symbols; last price uses the latest 1m close with a 15m fallback, while the 24h baseline remains the 15m open 24 hours earlier; BFF returns `{ok:true,markets}`. |
| `GET /api/markets/{symbol}/depth`, `/trades`, `/ticker` | Same paths under `/api/v1` | Authenticated, allowlisted public Binance data with no-store BFF responses; trades are newest first; Redis cache TTLs are 2s for depth/trades and 5s for ticker. |
| `GET /api/paper/account` | `GET /api/v1/paper/account` | Lazily seeds 10000 virtual USDT; returns free/locked balances, equity and PnL as decimal strings. |
| `GET /api/paper/risk` | `GET /api/v1/paper/risk` | Returns per-admin limits, halt state, UTC day-start equity, current equity, daily PnL and remaining loss allowance. |
| `PUT /api/paper/risk` | `PUT /api/v1/paper/risk` | Strict decimal-string update for maximum order notional (0–1,000,000 USDT), maximum position (0–100%), and daily loss (0–1,000,000 USDT); same-origin CSRF. |
| `POST /api/paper/risk/halt` | `POST /api/v1/paper/risk/halt` | Halts paper orders, cancels open orders and releases reservations atomically; returns the status and cancellation count. |
| `POST /api/paper/risk/resume` | `POST /api/v1/paper/risk/resume` | Clears the paper halt state; same-origin CSRF. |
| `GET /api/paper/orders` | `GET /api/v1/paper/orders` | Optional `status=open|filled|cancelled`, `limit=1..100` (default 50); BFF returns `{ok:true,orders}`. |
| `POST /api/paper/orders` | `POST /api/v1/paper/orders` | Strict allowlisted MARKET/LIMIT/STOP_LIMIT body, same-origin CSRF; STOP_LIMIT requires stop and limit prices. MARKET execution and equity use the latest 1m close, stale after 5 minutes. BUYs are checked against halt, order-notional, daily-loss and position limits in that order. |
| `POST /api/paper/orders/{id}/cancel` | `POST /api/v1/paper/orders/{id}/cancel` | Cancels an owned open paper order and releases its reservation. |
| `GET /api/paper/bots` | `GET /api/v1/paper/bots` | Lists the authenticated owner's strategy bots, newest first, with paper order counts. |
| `POST /api/paper/bots` | `POST /api/v1/paper/bots` | Creates a validated SMA-cross or Wilder-RSI paper bot with a 10–1,000,000 USDT order size; it baselines to the later of the latest closed candle or last completed interval open. |
| `POST /api/paper/bots/{id}/start`, `/stop`, `DELETE /api/paper/bots/{id}` | Same paths under `/api/v1` | Start re-baselines, stop is owner-scoped, and only stopped bots can be deleted. Bots share the manual paper order risk gate; halt stops all owner bots. |
| `GET /api/paper/bots/{id}/events` | `GET /api/v1/paper/bots/{id}/events` | Latest 1–100 candle actions, including rejected risk-gated orders. |
| `GET /api/runs` | `GET /api/v1/backtests` | `limit` defaults to 20 (FastAPI bounds 1–100); newest owned runs first. BFF returns 200 `{ok:true,runs}`; FastAPI returns `{runs}`. |
| `POST /api/runs` | `POST /api/v1/backtests` | JSON object with optional `symbol, interval, starting_capital, position_size, fee_rate`. Empty object uses contract defaults. FastAPI returns 202 `{id,status,created_at,request}`; BFF wraps that as `{ok:true,run}`. |
| `GET /api/runs/{id}` | `GET /api/v1/backtests/{id}` | UUID of an owned run. FastAPI returns 200 run metadata with nullable `result` and `error`; BFF wraps it as `{ok:true,run}`. |
| `GET /api/health` | None | BFF liveness: 200 `{status:"ok",layer:"layer-1-bff",contract_version}`. Private `GET /healthz` checks database and Redis; it is not part of OpenAPI. |

- BFF writes require same-origin CSRF checks (403 on rejection). Protected calls authenticate with the cookie at the BFF and a bearer at FastAPI. Authenticated BFF responses are not cached.
- FastAPI returns 401 for missing/invalid auth, 404 for unknown series or missing/other-owner resources, sanitized 422 for invalid input (including notional below 5 USDT), and 409 order conflicts with `insufficient_balance`, `risk_halted`, `risk_order_notional`, `risk_daily_loss`, or `risk_position_limit`. Non-open cancellation remains `order_not_open`. 503 covers unavailable login, enqueue, stale price or missing live market data. BFF errors use `{ok:false,error}`; malformed order/risk bodies do not echo unknown keys.
- Use UTC Unix seconds for candle and market `last_time` fields, ISO 8601 for order/run timestamps, and decimal strings for amounts. Backtests remain SYNTH-only; market candle reads accept SYNTH or the Binance allowlist.
- Paper bot API: `GET/POST /api/v1/paper/bots`, `POST /{id}/start|stop`, `DELETE /{id}`, and `GET /{id}/events?limit=1..100`. Create validates strategy-specific parameters, owner-scopes resources, and baselines to the later of the latest closed candle or last completed interval open. Before each signal, position is clamped to shared free-plus-locked base holdings, so manual sales affect the bot's flat/holding state. Bot order size is 10–1,000,000 USDT; bot orders share manual paper risk checks. Resting same-symbol BUY LIMIT/STOP_LIMIT notional counts toward the position cap, and BUY matching pauses when daily loss is breached while SELL matches continue. No live/testnet execution or exchange credentials are used.
- Bots use only public Binance Spot candles and the existing paper-order path; no exchange keys, private endpoints, live/testnet orders, or SYNTH backtest changes are introduced.
