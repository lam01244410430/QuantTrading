# QuantTrading

For maintainers and agents, see the [project rules and memory map](AGENT.md).

Vietnamese project documentation: [Tài liệu dự án QuantTrading](docs/tai-lieu-du-an/README.md).

QuantTrading is an offline Python backtester for local OHLC and target-position
signals (`ohlc-signal/v2`, amendment 2.1.1). It requires Python 3.10 or newer and
has no runtime dependencies beyond the standard library.

**Simulated backtest on synthetic or local data. Not trading or investment
advice. No orders were placed.** The backtester uses no network data,
credentials, brokers, exchanges, real orders, or schedules.

## Install and run the demo

From the repository root on macOS or Linux, create and activate a virtual
environment, then install the package:

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
```

Installation may need access to a package index for the build dependency.
If you are already offline, you can skip the package install when running
from this checkout; the backtester uses only the Python standard library.

```sh
make demo
```

If Make is unavailable, run the same demo directly from the repository root
with Python 3.10+ (on Windows, use your Python launcher in place of `python` if
needed):

```sh
python -m quanttrading.backtest fixtures/fixture_v1_basic.csv --out out --html
```

Open `out/report.html` in your browser (for example, double-click it in your
file manager). It is a standalone file: no server or internet connection is
needed. The demo uses synthetic `SYNTH` data, not actual market history. It
shows two simulated fills, total fees of 10.23, and final equity of 10199.77.

## Run on your own CSV

See the [usage guide](docs/usage.md) for a copyable local CSV example, the
required columns, CLI parameters and bounds, generated files, and error codes.

## Tests

GitHub Actions runs the offline core suite, Ruff, the web checks, the Compose
backend suite, and a Chromium browser test for exchange-panel password gates.
For local root tests, install the hash-pinned requirements and run:

```sh
python -m pip install -r requirements-dev.txt
python -m pytest
```

The hash-pinned backend and test locks are generated from
`backend/requirements.in` and `requirements-dev.in` with `uv pip compile
--generate-hashes`; keep `--require-hashes` at the top of each lock file.
Backend dependencies target Python 3.12, while the root test lock targets
Python 3.10+.

For web checks:

```sh
cd web
npm ci
npm run typecheck
npm test
npm run build
```

The exchange-panel browser test uses the local Compose dashboard in its
default paper mode:

```sh
npx playwright install --with-deps chromium
npm run e2e
```

Compose backend tests run with worker cron jobs disabled so candle sync,
backfill, paper matching, and reporting cannot race test-owned rows. The
worker remains online for queued backtests and explicitly enqueued reaping.
Compose requires `QT_REDIS_PASSWORD` to be 64 lowercase hexadecimal
characters; generate a value with `openssl rand -hex 32` and keep it the same
for all commands that operate on the local stack.
For a local Compose test run:

```sh
QT_DISABLE_WORKER_CRON=1 QT_MARKET_SYNC_ENABLED=0 QT_HISTORY_BACKFILL=0 \
  docker compose --env-file backend/.env up -d --build --wait postgres redis api worker
QT_DISABLE_WORKER_CRON=1 QT_MARKET_SYNC_ENABLED=0 QT_HISTORY_BACKFILL=0 \
  docker compose --env-file backend/.env --profile test run --rm tests
```

Set `QT_ADMIN_PASSWORD` to the Compose admin password before `npm run e2e`;
set `PLAYWRIGHT_BASE_URL` if the dashboard is not on `http://127.0.0.1:3000`.

## Roadmap

The [quant roadmap](docs/roadmap-quant.md) plans the research workflow (walk-forward validation is in). The [live roadmap](docs/roadmap-live.md) plans persistent
Binance market streams, depth-aware paper matching with backtest parity and
stream-driven paper bots. Testnet and mainnet execution remain separate,
opt-in paths behind owner approval and risk guardrails. Phases 1–3 are
implemented. Phase 4 is implemented for the Binance Spot **testnet** only and
is off by default.

**Testnet orders.** With `QT_EXCHANGE_MODE=testnet` and
`QT_BINANCE_TESTNET_API_KEY`/`QT_BINANCE_TESTNET_API_SECRET` set, the backend
can send orders to the Binance Spot testnet, which uses test funds with no
real value. Set `QT_BINANCE_SANDBOX=demo` when the keys come from Binance Demo
Trading (`demo-api.binance.com`, also test funds). `QT_EXCHANGE_MODE=live` places **real-money** orders on Binance mainnet and
is refused at startup unless `QT_LIVE_TRADING=real-money` and the
`QT_BINANCE_LIVE_API_*` keys are set. Manual orders are capped at 20 USDT
each; live bots require an approved matching walk-forward run, password
confirmation, a fixed 10 USDT entry and a 50 USDT total cap (ADR 017/020).
Keep exchange keys in the environment only and never commit them. Not trading
or investment advice.

## Local synthetic dashboard backend

The optional dashboard stack is separate from the offline CLI. Docker Compose
runs PostgreSQL/TimescaleDB, Redis, private FastAPI, an ARQ worker, and the
Next.js BFF (`web` at `http://127.0.0.1:3000`). The one-shot `migrate` service
applies Alembic migrations and seeds the local admin and synthetic candle
series. The worker can fetch unsigned public Binance Spot candles from
`data-api.binance.vision`; the dashboard supports virtual manual paper orders.
There are no exchange keys, signed/private endpoints, live or testnet orders,
or billing. The canonical offline engine remains SYNTH-only; dashboard coin
backtests simulate historical public Binance Spot candles without exchange
execution.

```sh
cp backend/.env.example backend/.env
chmod 600 backend/.env
# Set QT_POSTGRES_PASSWORD, QT_REDIS_PASSWORD, QT_ADMIN_PASSWORD, and QT_JWT_SECRET.
# Generate separate values with openssl rand -hex 32; keep the file local.
docker compose --env-file backend/.env up --build --wait
docker compose --env-file backend/.env ps --all
docker compose --env-file backend/.env run --build --rm tests
```

Keep the database and Redis passwords URL-safe (hex is recommended); the
admin password must contain at least 12 characters and the JWT secret at
least 32 bytes. FastAPI binds to host loopback at `http://127.0.0.1:8000`
for a local Next.js BFF (`QUANTTRADING_API_URL`, server only); use
`http://api:8000` from within the Compose network. PostgreSQL and Redis
have no host ports. FastAPI's interactive docs routes return 404 by default;
set `QT_API_DOCS=1` in `backend/.env` to enable them in a trusted local environment.
Compose passes this setting through to FastAPI. See the [API contract](docs/api-contract.md) and
[rollout architecture](docs/architecture.md). Stop with
`docker compose --env-file backend/.env down`; named data volumes persist.
Set `QT_MARKET_SYNC_ENABLED=0` to disable external candle sync; paper limit
matching still runs. The Compose test service disables sync automatically.

The optional stream collector keeps one Binance WebSocket for all symbols and
timeframes, closes candles on the exchange flag and repairs gaps over REST:

```sh
COMPOSE_PROFILES=stream docker compose --env-file backend/.env up --build --wait
```

Set `QT_MARKET_SOURCE=stream` to stop REST polling once the collector is
healthy, and `QT_BOTS_SOURCE=stream` to let paper bots react to closed-candle
events instead of waiting for the minute tick. The Trade view shows stream health (relay and consumer lag
p50/p95/p99). Retention is set with `QT_STREAM_RETENTION_HOURS` (72) and
`QT_OUTBOX_RETENTION_DAYS` (30). `QT_STREAM_MAX_ENTRIES` (100000) raises an
alert and applies relay backpressure; PostgreSQL keeps unpublished candles.
Stale already-published rows are recovered every `QT_STREAM_REPUBLISH_SECONDS`
(900), while reconnect backoff resets only after
`QT_COLLECTOR_RECONNECT_STABLE_SECONDS` (60) of socket uptime. Stop the
collector before running the Compose tests.

Paper orders fill against the public order book. `QT_PAPER_MAKER_FEE_RATE`
and `QT_PAPER_TAKER_FEE_RATE` (0.001), `QT_PAPER_SLIPPAGE_BPS` (0) and
`QT_PAPER_DEPTH_PARTICIPATION` (0.25 of each level per pass) tune the model.
The offline CLI accepts `--slippage-bps`, `--on-insufficient-cash reject` and
`--metrics`; without them its outputs are unchanged.

Login is limited to 10 requests per client and 120 total per 60 seconds
by default. Use `QT_LOGIN_LIMIT` and `QT_LOGIN_WINDOW_SECONDS` to change
the client limit and window. Redis unavailability blocks new logins with
`503`. In Compose, `web` (`web/server.mjs`) captures each client's real TCP
socket peer and overwrites `X-Forwarded-For` when calling `api`, never passing
the client's header through. `docker-compose.yml` assigns `web` the static IP
`172.30.0.10` on the `bff` network. Caddy (`172.30.0.11`) also proxies
`/api/v1/*` straight to `api`, so `docker-compose.yml` defaults
`QT_TRUSTED_PROXY_CIDRS` to `172.30.0.10/32,172.30.0.11/32` and both the
BFF and Caddy are trusted (keep Uvicorn's `--no-proxy-headers` enabled).
When hosting the BFF outside Compose, set `QT_TRUSTED_PROXY_CIDRS` to the
BFF's and Caddy's exact backend-facing IPs/CIDRs.

### Run the synthetic paper replay

With the stack running, run the stages in order. Paper orders use a fixed
quantity of one unit. Fills use the canonical default fee rate (0.001 of
notional), rounded half up to cents. The report uses decimal strings and UTC
Unix seconds; a null fill time means the order has not filled. No orders
are submitted to an exchange.

```sh
for stage in replay relay strategy execute report; do
  docker compose --env-file backend/.env run --rm --no-deps worker python -m backend.paper_cli "$stage"
done
```

Rerunning the stages is safe. After an interrupted strategy run, wait at
least 30 seconds before running `strategy` again to reclaim the pending entry.
