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
| `GET /api/paper/orders` | `GET /api/v1/paper/orders` | Optional `status=open|filled|cancelled`, `limit=1..100` (default 50); BFF returns `{ok:true,orders}`. |
| `POST /api/paper/orders` | `POST /api/v1/paper/orders` | Strict allowlisted MARKET/LIMIT/STOP_LIMIT body, same-origin CSRF; STOP_LIMIT requires stop and limit prices. MARKET/STOP_LIMIT execution and equity use the latest 1m close, stale after 5 minutes. |
| `POST /api/paper/orders/{id}/cancel` | `POST /api/v1/paper/orders/{id}/cancel` | Cancels an owned open paper order and releases its reservation. |
| `GET /api/runs` | `GET /api/v1/backtests` | `limit` defaults to 20 (FastAPI bounds 1–100); newest owned runs first. BFF returns 200 `{ok:true,runs}`; FastAPI returns `{runs}`. |
| `POST /api/runs` | `POST /api/v1/backtests` | JSON object with optional `symbol, interval, starting_capital, position_size, fee_rate`. Empty object uses contract defaults. FastAPI returns 202 `{id,status,created_at,request}`; BFF wraps that as `{ok:true,run}`. |
| `GET /api/runs/{id}` | `GET /api/v1/backtests/{id}` | UUID of an owned run. FastAPI returns 200 run metadata with nullable `result` and `error`; BFF wraps it as `{ok:true,run}`. |
| `GET /api/health` | None | BFF liveness: 200 `{status:"ok",layer:"layer-1-bff",contract_version}`. Private `GET /healthz` checks database and Redis; it is not part of OpenAPI. |

- BFF writes require same-origin CSRF checks (403 on rejection). Protected calls authenticate with the cookie at the BFF and a bearer at FastAPI. Authenticated BFF responses are not cached.
- FastAPI returns 401 for missing/invalid auth, 404 for unknown series or missing/other-owner resources, sanitized 422 for invalid input (including notional below 5 USDT), 409 for insufficient balance or non-open cancellation, and 503 for unavailable login, enqueue, stale price or missing live market data. BFF errors use `{ok:false,error}`; malformed order bodies do not echo unknown keys.
- Use UTC Unix seconds for candle and market `last_time` fields, ISO 8601 for order/run timestamps, and decimal strings for amounts. Backtests remain SYNTH-only; market candle reads accept SYNTH or the Binance allowlist.
