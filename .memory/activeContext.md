# Active context

**2026-11-30 — owner-approved feature implementation.** Baseline: `main` at `fbe377f`; working branch: `devin/1796029040-binance-paper-trading`. The owner approved Binance Spot public market data and virtual-money manual paper trading; no exchange keys, signed endpoints, live/testnet orders, billing, or AWS deployment.

Backtests remain `SYNTH`-only. The canonical offline engine and fixture stay unchanged. Market-data sync is worker-side; HTTP market summaries read the database. Manual paper orders are isolated from the synthetic replay tables.

Implementation, OpenAPI, tests, and documentation are complete across the
backend market-data worker, separate manual paper-trading tables/API,
same-origin BFF, and dashboard desk/chart. Compose and web verification and
the local public-data smoke have been run. Review, commit and push this
feature branch; do not open a PR or deploy to AWS, and do not wait for CI.

**2026-11-30 — design system.** [DESIGN.md](../DESIGN.md) v1.0.0 is now the UI authority; read it before any `web/` UI change. The dashboard uses IBM Plex Sans/Mono and token-only colours. Not yet applied from DESIGN.md: a one-row header at 360px, the 32px equity/Net PnL summary figure and the 13px metadata scale across `dashboard-client.tsx` (deferred).
