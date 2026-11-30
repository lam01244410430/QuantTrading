# Session history

## 2026-11-30 — Devin

Added the five-layer agent memory structure and the rule to plan work by layer and update memory and logs alongside project changes. Documented the implemented backtester, synthetic paper replay, dashboard and AWS hosting configuration. No runtime code or fixture changes and no deployment.

Verified with root pytest, web typecheck and Vitest, and the stubbed AWS deploy-script tests. The live Compose stack and AWS host were not exercised.

## 2026-11-30 — Devin (design system)

Added the owner-provided `DESIGN.md` (v1.0.0) as the UI authority and linked it from `AGENT.md` and the short form. Brought `web/` into line with it: self-hosted IBM Plex Sans/Mono replace Inter and the system mono stack, chart colours and fonts come from CSS variables instead of hard-coded hex, the undefined `--surface-2` variable is replaced by `surface-subtle`, toggle shadows are removed, card titles use the sans stack, sign-in uses standard copy, and `prefers-reduced-motion` is respected.

Verified with web typecheck, Vitest and `next build`, plus a browser check of the sign-in page. The Compose stack and the AWS host were not exercised; nothing was deployed.
