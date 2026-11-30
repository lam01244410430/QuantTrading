# Active context

**2026-11-30 — memory setup.** Repository baseline: `main` at `f8f95ca`. This documentation change adds the root map, rules, working memory, specifications, workflows, ADRs and session log. The canonical engine, fixture and service code are unchanged.

The current product is the offline backtester, local synthetic dashboard and on-demand paper replay. The AWS Compose/Caddy files describe hosting; the owner reports moving the target instance to `ap-southeast-1` (Singapore). The app is not deployed; this is not a statement that the instance was inspected.

Next session: read the [progress list](progress.md), select the next owner-approved task, and plan by the layers in the [memory protocol](../.agent/rules/04-memory-protocol.md). No product implementation is in progress in this docs change.

**2026-11-30 — design system.** [DESIGN.md](../DESIGN.md) v1.0.0 is now the UI authority; read it before any `web/` UI change. The dashboard uses IBM Plex Sans/Mono and token-only colours. Not yet applied from DESIGN.md: a one-row header at 360px, the 32px equity/Net PnL summary figure and the 13px metadata scale across `dashboard-client.tsx` (deferred to avoid conflicts with in-flight dashboard work).
