# Tech stack

- `quanttrading/`: Python 3.10+ standard library, decimal arithmetic, no runtime dependencies; independent of the optional web stack.
- `backend/`: Python 3.12 container, FastAPI/Pydantic, async SQLAlchemy/PostgreSQL 16 with TimescaleDB, Alembic, Redis 7.4 and ARQ. Redis Streams serve paper replay; ARQ queues backtest jobs.
- `web/`: Node 24 container, Next.js 16 App Router, React 19, TypeScript, Tailwind CSS 3, and TradingView Lightweight Charts. Use the existing App Router and Tailwind UI primitives instead of adding a second router, UI framework, or chart library.
- Docker Compose for local services and the AWS single-host configuration. Caddy is the only public listener in the production overlay. See the [hosting ADR](../../.adr/004-aws-single-ec2-caddy.md).
