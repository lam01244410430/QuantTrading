# System patterns

- **Offline:** local CSV → validation → canonical simulation → fills/equity CSV, summary JSON and optional standalone HTML. No network or service dependencies.
- **Web:** browser → Next.js BFF → private FastAPI → PostgreSQL/TimescaleDB. The BFF owns the session cookie, validates mutations and translates it to a bearer token; FastAPI validates the durable database session and scopes runs to the signed-in admin.
- **Backtests:** FastAPI creates a run and enqueues an ARQ job in Redis; the worker runs the canonical engine against fixture-derived candles and persists the result. The web UI polls the BFF; Redis is not exposed to clients.
- **Paper replay:** the candle and outbox write share a transaction; Redis Streams deliver at least once. The strategy commits deduplication and any order before acknowledging; the executor creates at most one simulated next-open fill per order.
- **Public market data:** an ARQ minute cron fetches Binance Spot klines from the unsigned data API and upserts `binance/spot` candles; closed bars are immutable and exchange candles do not enter the synthetic outbox. Market summaries and paper execution read PostgreSQL.
- **Manual paper trading:** account balances, risk settings, UTC daily equity snapshots and user-owned MARKET/LIMIT/STOP_LIMIT orders live in tables separate from synthetic replay. Operations lock owner balances; halt cancels orders and releases reservations atomically. BUY gates check halt, notional, daily loss and projected position; SELL remains available unless halted. The worker matches against fresh 1-minute closes and snapshots each user's daily equity in a separate post-match transaction.
- **Market dashboard:** browser → same-origin BFF → private API for allowlisted market candles, market summaries, balances and paper orders. The existing SYNTH backtest form and canonical engine are unaffected.
- **Hosting config:** the production overlay publishes only Caddy; the BFF trusts forwarded client data only from Caddy and FastAPI trusts it only from the BFF. The base Compose file publishes loopback ports for local use.

See [architecture](../docs/architecture.md), [database](../docs/architecture/database.md), [API](../docs/architecture/api-spec.md), and the [hosting ADR](../.adr/004-aws-single-ec2-caddy.md) for the current deployment design (the older rollout notes mention Vercel).
