# Session history

## 2026-11-30 — Devin

Added the five-layer agent memory structure and the rule to plan work by layer and update memory and logs alongside project changes. Documented the implemented backtester, synthetic paper replay, dashboard and AWS hosting configuration. No runtime code or fixture changes and no deployment.

Verified with root pytest, web typecheck and Vitest, and the stubbed AWS deploy-script tests. The live Compose stack and AWS host were not exercised.

## 2026-11-30 — Devin (design system)

Added the owner-provided `DESIGN.md` (v1.0.0) as the UI authority and linked it from `AGENT.md` and the short form. Brought `web/` into line with it: self-hosted IBM Plex Sans/Mono replace Inter and the system mono stack, chart colours and fonts come from CSS variables instead of hard-coded hex, the undefined `--surface-2` variable is replaced by `surface-subtle`, toggle shadows are removed, card titles use the sans stack, sign-in uses standard copy, and `prefers-reduced-motion` is respected.

Verified with web typecheck, Vitest and `next build`, and a browser run against the local Compose stack at 360, 768 and 1440px. That run found off-token crosshair colours on the equity chart, 12px ledger figures and a chart that did not refit on resize; all three were then fixed and re-checked by typecheck, Vitest and build only. After merging `main` (paper-trading desk), the same tokens were applied to the market chart and desk and a second browser run confirmed the crosshair and resize fixes. That run found one remaining 12px ledger column, status borders falling back to an off-token grey, proportional numerals in desk inputs, a stale sign-in footer, and the market chart keeping the previous coin's candles when a refresh failed after switching coins. These were fixed and re-checked by typecheck, Vitest and build only. At the owner's request the remaining gaps were then closed (DESIGN.md v1.1.0): `text-meta` 13px and `text-figure` 32px tokens, 32px equity and Net PnL figures, 13px labels, and a one-row header below `sm`. `cn` was extended so tailwind-merge keeps the new sizes. The AWS host was not exercised; nothing was deployed.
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
