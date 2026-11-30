# Code review checklist

- [ ] Scope: no external market access, live trading, key collection, or billing; no unintended changes to the canonical engine or fixture.
- [ ] Security: upstream is server-only; cookie/auth, per-owner access, CSRF, trusted proxy hops and fail-closed throttling remain intact. No secrets in code, tests, docs or logs.
- [ ] Contracts: inputs, default values, decimals and timestamps match the documented contract; the OpenAPI snapshot and BFF validation are aligned.
- [ ] Data and performance: migration order and constraints hold; reads are bounded, long work stays off request handlers, and replay retries cannot duplicate orders or fills.
- [ ] Verification: applicable tests/typecheck/build run; disclose unrun checks and whether UI behavior was visually verified.
- [ ] Documentation: update affected specs and ADRs, `.memory/` and the session log before handing off.
