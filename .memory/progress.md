# Progress

- Paper risk-update no-op precision: resubmitting unchanged paper risk limits now leaves the settings row untouched instead of rewriting `updated_at` without an intervention; effective updates still mutate and audit only changed fields.

- Paper-halt bot-stop audit detail: paper halt interventions now identify the count and ids of running bots they stop, and an already-halted repeat is audit evidence when it stops a residual running bot while remaining a no-op when it has no effect.

- Restart cancellation attribution: pending intents cancelled by start/restart/relink now use detail `bot_restarted` instead of `bot_stopped`, so evidence no longer misattributes restart interventions as stops.

- Repeated bot-stop no-op precision: repeated stops of an already stopped bot no longer rewrite the bot row when they have no residual cancellation or hedge-settlement effect; effective repetitions write `paper.bot.stop` with cancellation/settlement detail.

- Paper resume no-op precision: repeat paper resume requests while not halted leave the risk-settings row untouched instead of rewriting `updated_at` without an intervention; effective resumes still clear halt state and write one audit row.

- Global trading-resume audit noise is removed: repeat resume requests with no remaining halt or adapter-failure state are no-ops, while effective resumes still clear global/shared-exchange halt state and write one intervention audit row.

- Login stored-hash validation now rejects whitespace-padded hex before scrypt: Python `bytes.fromhex` whitespace tolerance cannot turn a malformed persisted value into password-verification work, while canonical hashes remain valid.

- Login stored-hash verification is fail-closed for malformed persistence: non-string, wrongly shaped, non-hex or extra-field `password_hash` values now count as invalid credentials instead of escaping as a server error, while canonical salted scrypt hashes keep the same semantics.

- Paper risk valuation is fail-closed on incomplete market data: increase-exposure paper orders and BUY limit matches require fresh positive marks for every positive holding, while missing marks neither understate exposure nor create a wrong daily-equity baseline.

- Session authentication is being hardened against malformed token claim types: non-string `jti` values fail closed as invalid credentials before UUID parsing instead of surfacing a server error, while valid persisted sessions keep the same semantics.

- Paper execution-cost evidence is becoming self-describing: the execution-cost API reports the backend process's configured maker/taker fee rates, fixed slippage basis points and depth participation next to measured costs, exposing any mismatch with the intended research protocol without changing execution.

- Live risk-control audit noise is being removed: effective `PUT /api/v1/live/risk` changes mutate only changed fields and write `risk.update` rows with before/after values, while resubmitting current values is a no-op rather than a fabricated control intervention.

- The detailed audit-log API contract is consistent with Unicode redaction hardening: it now documents NFKC/casefold normalization and fail-closed treatment of keys that remain non-ASCII, closing a documentation-only mismatch.

- Backend deployment events are becoming durable ADR 039 interventions: when deploy provenance exists, API startup writes at most one `deployment.backend` audit row per observed revision/branch/dirty/deploy-time/migration combination, while restarts of the same combination are no-ops and missing provenance does not fabricate evidence.


- Audit-detail redaction is hardened against Unicode evasion: key matching uses NFKC/casefolding, compatibility spellings collapse to the intended sensitive-key matcher, and still-non-ASCII keys fail closed as uninspectable while intentionally non-secret hints such as `key_hint` remain visible.


- Manual paper-order interventions are becoming explicitly auditable under ADR 039: successful manual creation writes `paper.order.create`, while operator cancellation writes `paper.order.cancel` with order/bot-target identity and before/after status. Rejected orders do not fabricate interventions, and bot-created order creation remains attributable through bot intents/events rather than duplicated as a manual intervention.


- Audit-detail redaction is being hardened against realistic key spellings: punctuation-insensitive normalization closes separator bypasses such as `api.key`, and the defensive matcher covers passphrases, access/private keys, sessions, cookies and credentials while intentionally non-secret key hints remain visible.


- Audit evidence is becoming externally verifiable: operators can read bounded newest-first caller-owned plus system audit rows through the authenticated ops API/BFF without direct database access, while defensive recursive redaction reduces the blast radius if a future audit writer accidentally records a sensitive field. The endpoint layer merged in PR #124.


- Deployment provenance is implemented as a read-only ops endpoint: backend images can carry git revision/branch/dirty/deploy timestamp as non-secret build-time environment, and authenticated operators can compare it with the live Alembic migration revision. Deploy scripting exports the values without persisting them in `prod.env`, avoiding stale false provenance.


- Worker liveness observability is tightened: when worker cron is enabled, a completely missing heartbeat now opens a warning instead of remaining invisible, while expired heartbeats remain critical and intentionally disabled cron environments stay quiet. Operator copy explicitly distinguishes a never-seen heartbeat.


- Production dependency vulnerability scanning is enforced in CI: backend hashed requirements are audited with pinned `pip-audit`, and web production dependencies are audited from the npm lockfile. This closes the point-in-time/manual-audit gap without changing runtime code.

- Rotation monitor read scaling is merged: warmup depth now follows the model lookback instead of a fixed 1,000 bars per symbol, hedge funding is attached only for the hedge symbol, and the ops deployment note uses the actual stream group names/migration head. Production remains unchanged until owner review/deploy.

- Branch audit hygiene is recorded: 107 merged or superseded non-backup
  branches were removed after the quant-evolution stack landed. Five
  `backup/oregon-2026-12-12/*` branches remain intentionally: two unaudited
  detached research runs, two unmerged F14–F17 factor backups barred from
  discovery unless separately registered, and one merged portfolio-optimizer
  backup retained pending explicit owner retirement.

- Q7-A discovery measurement masks bar buckets affected by incomplete funding
  coverage whenever funding-rate hypotheses are registered. Unaffected funding
  windows and all non-funding hypotheses remain measurable, while rolling
  funding values spanning a gap become missing rather than partial evidence.

- Rotation execution feasibility hardening is implemented on the ADR 038
  layer: sandbox top-ups account for the rounded protective IOC price band, obviously
  unfundable policy-capped budgets fail fast at bot validation, and invalid
  mid-period risk states preserve zero-target exit pressure while still testing
  price drift in retained positions.

- Operator visibility/docs cleanup is implemented as a documentation-only
  layer. English and Vietnamese docs now state that rotation diagnostics are
  `operational_observation`, explain fixed-budget delta targets/reduce-only
  risk, correct composite/rotation bot admission and monitor semantics, update
  API contract rows for typed manifest provenance/runtime parity, and
  disambiguate duplicate ADR 017 filenames without breaking external links. No
  new visual diagnostics UI is exposed before the API contract is stable.

- Forward-validation governance is registered behind ADR 039. The protocol
  freezes current J1/R2b production bot identities, legacy manifest hashes and
  operational fingerprints; classifies pre-ADR-038 evidence as exploratory;
  separates alpha/comparator results from beta, execution noise, fees, funding,
  risk actions and sample insufficiency; sets 30-day/8-opportunity operational,
  12-opportunity alpha-support, 10-fill cost/execution minimums and a 120-day
  maximum horizon; and assigns scaling/venue/abort-override authority only to
  the owner. The older WF comparison remains scheduled through 2026-12-22 and
  becomes exploratory unless independently passing the current gate.

- Rotation runtime review hardening is implemented on the ADR 038 layer:
  mid-period risk overlay input now reflects price drift in held positions,
  equal-weight policy targets obey per-symbol/total caps before order intents,
  BUY top-ups use only free quote balance so affordable partial rotation fills
  can execute, exchange-filled intents retain rotation/risk provenance, and the
  monitor shadow can replay exact exchange filled quantities.

- Q7-A review hardening is implemented in the rotation-freeze layer: snapshot
  millisecond windows work in factor panels, constant IC grids no longer gain
  false ICIR/p-values from rounding noise, exclusive segment/holdout ends are
  explicit, canonical snapshot rows are compatible with the rotation clock,
  snapshot/registration retries are pinned, stale discovery provenance is
  rejected, and incomplete holdout data fails closed.


- Rotation runtime fidelity is implemented behind ADR 038. Rotation targets
  use `order_notional_usdt` as the fixed total budget base; decisions emit
  delta-aware idempotent BUY/SELL intents carrying target notional and policy
  version; paper/testnet execution recalculates quantities from actual holdings
  and free balances to handle partial fills/restarts; runtime mean-variance uses
  the shared allocator with previous weights and diagnostics; invalid/binding
  VaR/CVaR/stress states block increases and permit reduce-only trims/exits;
  mid-period risk reductions do not alter the rebalance clock; typed manifest
  provenance is bound on creation/relink and operator-visible in bot state.
  Migration 0035 adds nullable target/policy intent columns. Composite factor
  rotation remains outside runtime admission.

- Q7-A governance infrastructure is implemented behind ADR 036: canonical
  pre-registration artifacts, exact trial configuration hashes, hash-chained
  JSONL ledger validation/appends, idempotent same-config retry reservations,
  snapshot conversion helpers and a CLI with `prepare-snapshot`, `register` and
  `measure-discovery` stages. Tests cover artifact tampering, exact N=73–84
  ordering, locked holdout metadata, ledger-chain corruption, conflicting trial
  reuse, event hashes/reasons and discovery wiring.

- Q7-A factor-panel inference is implemented behind ADR 035. The offline
  panel measures signed/unsigned cross-sectional IC with minimum symbol coverage,
  excludes segment-tail labels, computes non-annualized ICIR, preserves holes in
  Newey–West grid autocovariances, reports BH/Holm corrections and applies the
  deterministic family-winner/top-3 discovery rule. Tests cover positive and
  inverted directions, UTC/index segments, tail-label exclusion, sparse cross
  sections, constant vectors, HAC examples/holes, correction formulas and
  selection tie-breaks.

- Q7-A data foundation is implemented behind ADR 034: canonical research
  snapshots validate a complete contiguous Spot clock, reject conflicting
  duplicates/invalid OHLCV envelopes, canonicalize funding prints, fingerprint
  the exact payload with schema v2, report missing taker/funding coverage
  explicitly, support atomic artifact round-trips and share the pure
  no-look-ahead funding bucketing helper with runtime. Tests cover ordering,
  tamper detection, gaps, duplicates, missing-data coverage, funding boundary
  behavior, archive parsing and paginated/429-ingested Spot rows.

- Added the Quant evolution execution plan and consolidated previously
  branch-only research governance documents: the final Quant upgrade plan and
  the round-3 deflated-Sharpe plan/results. Corrected the live roadmap and
  project brief so they no longer claim mainnet order support is absent. This
  is an audit/documentation consolidation only; it does not open holdout data,
  change research gates, create bots or alter order execution.

- Paper rotation hedges now cap their effective equity at the lesser of
  shared free+locked paper USDT and the bot's `order_notional_usdt`. This
  mirrors the backtest's own-capital sizing without changing research logic:
  J1 4h (2,000 USDT budget, 25% hedge) opens 500 USDT rather than using the
  shared account's roughly 2,500; J1 1d remains roughly 2,500 when its budget
  is 10,000 USDT and the account is about 10,000. Added database regressions
  for a low bot cap and an account-balance cap.

- ADR 040 adds an account-level paper hedge concentration control: the owner's
  total open hedge margin must fit a configurable percentage of paper account
  equity before any new hedge open is booked. The default is 25%; existing
  hedges are grandfathered, over-cap candidates reject as `account_hedge_cap`
  instead of resizing, unknown hedge state fails closed, and cap changes write
  intervention audit rows. Equity refresh after the risk-row serialization
  point is read-only so newly inserted asset rows do not invert balance lock
  order. Paper risk status/BFF/UI expose aggregate hedge margin diagnostics.

- Q9 execution-cost calibration is implemented per ADR 033 on independent
  branch `devin/1797174895-q9-execution-cost-calibration` from `origin/main`
  at `98620ab`. The owner-scoped endpoint measures linked spot bot MARKET fills
  against the next-interval candle open; backtest fee/slippage suggestions
  require 30 referenced fills and are applied only on user action. Historical
  requests/manifests and bot/order behavior remain unchanged. OpenAPI, API and
  roadmap docs, localized EN/VI/ZH form hints and project memory are updated.
  Local tests passed (7, 2 Compose-gated skips); qtq2 tests passed all 9 with
  no skips. Ruff, web typecheck, 12 i18n tests and production build passed.
  Only the tests image was rebuilt, with qtq2 runtime container IDs unchanged.

- A6b now appends a read-only monitor section to the daily UTC Telegram report;
  decay alerts repeat each day until the bot recovers. Monitor-only reports do
  not require equity snapshots, and per-bot calculation failures are isolated.
  The `monitor_for_bot(connection, bot)` extraction preserves owner-scoped
  lookup/404 handling and uses the bot's username for research ownership.

- Alpha A6c extends ADR 032's read-only monitor to rotation bots with hedge
  parity: rotations use the shared owner-matched research gate, aligned symbol
  candles, worker funding buckets, and a cadence-aligned `simulate_rotation`
  anchor. Multiset parity is keyed by action, symbol and leg; rebalance fills
  and the newest live bar are excluded. Review fixes bound warm-up rows per
  symbol, preserve rebalance phase when the live window slides, pass tuned
  parameters through `params_at`, and flag a leading gap when a raw clock
  candle in the newest capped clock window precedes the aligned live start,
  avoiding a false gap when the cap advances the window. Local monitor tests
  passed (24, 4 Compose-gated skips); qtq2 tests passed (28). Ruff and
  diff-check passed; qtq2 app containers remained running and `quanttrading-*`
  was untouched.
  Schema, UI, OpenAPI, ADR and API/roadmap docs are updated. The monitor-result
  visual check remains incomplete because the running qtq2 API does not expose
  the endpoint, and PR #85 CI remains paused at 2 passed, 0 failed, 4 pending,
  1 skipped.

- ADR 028 implements offline Research Lab, canonical configuration manifests
  on worker backtests and trial-aware deflated-Sharpe approval. The 0.5 probability
  threshold was confirmed by Lam on 2026-12-10, then raised to 0.6 the same day. Core passed 163 tests
  and Ruff passed. Compose passed 580 tests and failed three bot response
  assertions because the query omits the stored robustness block.

- A6a review fixes now require composite bot restarts to relink only to research
  with the identical frozen signal, and limit BacktestRequest strategies to
  backtest-supported values while retaining composite in bot responses.
- Alpha A6a composite paper bots are implemented per ADR 027: migration 0031,
  paper-only request and frozen `signal_spec`, matching composite walk-forward
  admission, shared A3 scoring, causal funding attachment and localized
  creation/list UI. API, database and roadmap docs are updated. Initial backend
  suites passed (73 passed, 81 Compose-gated skips); after rebuilding `qtq2` to
  0031, all 93 targeted gated tests passed across the full run and migration
  rerun, including one-bar parity. Ruff, web typecheck, 38 Vitest tests and
  production build passed. ADR 027 notes stored weights' four-decimal
  precision and possible differences near thresholds. A6c extends the decay
  monitor to rotation bots; logistic bot attachment remains out of scope.

- Added the Vietnamese project documentation set in `docs/tai-lieu-du-an/`,
  linked it from the root README and beginner dashboard guide, and corrected
  stale consensus-only live-bot descriptions in that guide. Current UI/backend
  evidence supports five walk-forward bot strategies with approved research;
  consensus exchange/live is refused. A local link/anchor and Mermaid check
  passed across 14 Markdown files, all five Mermaid diagrams parsed, and the
  docs tree has no TODO/XXX markers. The reported alpha result is roadmap
  evidence; raw output is not checked in for independent reproduction.

- Alpha roadmap A5 non-price data adds validated taker-buy volume persistence,
  NULL-only repair and resumable/gap-checked funding backfill sharing Q2's page
  budget. A1 features are exposed to requested studies and rotation/composite/
  logistic research only; plain backtests, SYNTH and bots remain unchanged.
  OpenAPI, API/database/roadmap documentation, localized selectors and
  regression/integration tests are updated; open interest is out of scope.
- Vectorized composite rolling z-scores with NumPy while preserving undefined-window, constant-window, and sample-standard-deviation semantics; removed the ignored logistic strategy z-score field so its window comes only from the walk-forward grid.
- A4 review follow-up formats logistic walk-forward report Sharpe values with
  the shared four-place half-even formatter while preserving six-place
  LogisticReport diagnostics; `test_logistic.py` passed (28 tests).
- Alpha roadmap A4 logistic model is implemented per ADR 025: request and
  result schemas, purged/embargoed Newton fitting, walk-forward worker path,
  bot research-link refusal, localized form/report, and strict client
  validation. OpenAPI and roadmap/API docs are updated. The focused backend
  suite passed (102, 1 skipped), including a 99,500-unit logistic walk-forward
  benchmark in 5.356s; web typecheck, 16 focused logistic/i18n tests and the
  production build passed. UI is visually unverified.
- Composite and rotation walk-forward Sharpe fields now use four-place half-even formatting; 84 focused tests passed (1 skipped).
- A3 review follow-up limits walk-forward scoring and IC scans to training
  windows and caches targets, signed features and time-series IC ranks; it also
  zeroes ICs at or below 1e-12, rejects explicit null composite defaults, and
  gives feature selects a full-width row. The single-coin composite budget is
  125,000 units. Backend composite/rotation/alpha-study tests passed (66); the
  2-candidate composite benchmark completed in 4.235s (previous 5-candidate
  baseline: 16.179s), while ordinary SMA's largest 250,000-unit grid took
  11.714s. The profiled composite run took 28.430s; cumulative hotspots were
  simulate_coin (17.965s), canonical_csv_bytes (6.900s), compute_metrics
  (4.907s), time-series IC estimation (3.910s), and z-score calculation
  (3.811s). Rotation benchmark: 8.179s. Web typecheck and 7 focused contract
  tests passed. PR #68 CI remains paused; UI is visually unverified.
- Alpha roadmap A3 is implemented per ADR 024: strict composite schemas and
  contracts, causal scores and fold-frozen IC weights, single-coin and rotation
  simulation, worker/report integration, bot-link refusal, and localized
  EN/VI/ZH forms and cards. Backend tests passed (92, 1 skipped), the isolated
  Compose integration passed (1), web typecheck/build passed, and 16 focused
  contract tests passed. Benchmarks: rotation 10×10,000×6 at R=1 in 4.039s;
  single-coin 20-value grid, 10 folds, 900 train bars (180,000 budget units) in
  6.294s. OpenAPI and API/roadmap docs are updated; the UI is visually
  unverified.
- Offline backtest HTML reports now disclose execution assumptions, the
  optimistic exact-open caveat at zero slippage, and unrealized final positions.
  PRD and working memory are updated; all 163 tests and Ruff 0.8.6 passed, and
  `make demo` rendered `/home/ubuntu/pilot_check/out/report.html`. Diff check
  passed; branch push remains.
- A2 review follow-ups fix same-rebalance rotation buybacks, walk-forward
  decision boundaries and missing feature history. Reports distinguish
  rebalance fills from scheduled decision bars and accept older reports without
  the optional count. Web validation mirrors searched-period warm-up and the
  localized rotation form/report labels reflect direction. The focused backend
  suite passed (16), web typecheck and rotation contract tests passed (10),
  and OpenAPI and diff checks passed. PR #66 CI remains paused; UI is visually
  unverified.
- A2 review follow-up allows explicit nulls for the exclusive rotation request
  fields while still rejecting non-null values, with a backend serialization
  round-trip and a matching web contract test. The isolated backend run passed
  14 tests; web typecheck and the focused rotation contract suite passed (7).
- Alpha roadmap A2 cross-sectional rotation is implemented per ADR 023:
  candle-only ranking, equal/inverse-volatility weights, regime and absolute
  filters, next-open fills, bounded walk-forward, strict request contract, and
  localized form/report. Backend coverage passed across 86 tests plus the
  targeted worker integration retry; web typecheck/build and 204 tests passed.
  Benchmarks: 10 symbols × 10,000 bars at R=1 in 1.996s, and a 996,000-unit
  walk-forward budget in 5.126s. OpenAPI and API/roadmap docs are updated; the
  UI is visually unverified.
- Alpha roadmap Phase A1 now has a candle-only queued signal study with eight
  OHLCV features, time-series/cross-sectional statistics, in/out-of-sample
  evidence, BH correction, and a localized dashboard. The backend suite passed
  (66 tests), web typecheck/build passed, 198 web tests passed, and the
  10×10,000×8×4 benchmark completed in 8.791 seconds.
- PR #65 Alpha A1 follow-up fixes near-zero t-statistic noise, exact-zero
  volatility and zero-volume behavior, and order-independent cross-sectional
  tie allocation (now specified in ADR 022). The report uses a full-width row
  below the form/list grid. CI lint imports were fixed. Verification: 55 focused
  backend tests, targeted Ruff, web typecheck, 198 web tests, and an 8.548-second
  10×10,000×8×4 benchmark passed; the UI remains visually unverified.
- Sandbox training discovers USDT pairs from the selected Binance sandbox,
  combines hourly PTKT with RSS/Vertex sentiment, and learns bounded weights
  from reconciled round trips. It is disabled by default and refuses live mode.
- The training dashboard refreshes every 30 seconds and displays reconciled
  sandbox fills and recent marks. Trading tabs scope sandbox activity to the
  chart symbol; the standalone exchange panel still shows all symbols.
- Production deployment can apply validated host-local overrides without a
  Secrets Manager write. The Demo switch is pending deployment after merge.

`[x]` done · `[-]` in progress · `[ ]` not started

- [x] Step 6a: audit/upgrade vulnerable dependencies, harden API docs/CSP/Redis/Compose environments, fix localized dashboard issues, investigate bot exit limits, update docs and verify before push. Pip audits found no known vulnerabilities; root pytest 161, Ruff, web 189 tests/typecheck/build, deploy tests, Compose `test_compose.py` 7 and E2E 1 passed. Broad Compose backend test interrupted at 258 passes/590 seconds. UI is visually unverified.
- [x] Fix live bot exit-cap rejection with a server-verified reduce-only exception for booked-position SELLs; preserve every other risk check. Ruff passed and Compose `test_live.py` passed (60) with the worker online and cron disabled.
- [x] Canonical local CSV backtester, fixture, deterministic outputs and offline-scope tests.
- [x] Synthetic Compose stack, admin authentication, BFF dashboard and ARQ backtest jobs.
- [x] On-demand synthetic paper replay, retries, dead letters, and fee-bearing simulated fills.
- [x] Historical Binance Spot coin backtests with shared SMA/RSI signals and performance metrics (`devin/1796059927-coin-backtest-metrics`).
- [x] AWS single-EC2 / Compose / Caddy hosting configuration and backup/restore instructions.
- [x] Five-layer agent memory and same-PR update rule.
- [x] Design system authority (`DESIGN.md` v1.0.0): IBM Plex fonts, token-only chart colours, standard sign-in copy.
- [x] Owner-approved Binance Spot public candles and manual virtual-money paper trading (`devin/1796029040-binance-paper-trading`).
- [x] Six-interval market data, cached public market endpoints, 1m paper pricing, STOP_LIMIT orders, Binance-style dashboard, OpenAPI and docs (`devin/1796048454-binance-style-trade-ui`).
- [x] Fixed five confirmed PR #13 review defects: newest-first market trades, floored balance slider quantities, candle-aligned fill markers, 1m market quote consistency, and best-first ask depth totals; web and targeted Compose tests pass.
- [x] Fixed floating-point dust in percentage-based Sell quantities, preserving the exact available balance at 100%; web typecheck and Vitest pass.
- [x] Add per-admin paper risk limits, UTC equity snapshots, halt/resume controls and Trade Risk panel (`devin/1796053347-paper-risk-controls`).
- [x] Implement paper-only SMA/RSI strategy bots with candle baselines, risk-gated paper orders, owner-scoped APIs, and Trade Bots UI (`devin/1796055941-paper-strategy-bots`).
- [x] Add authenticated public-source knowledge ingestion and cited, advisory-only Vertex RAG with optional credentials (`devin/1796138119-knowledge-rag`).
- [x] Plan the stream/parity/bots/live sequence in [docs/roadmap-live.md](../docs/roadmap-live.md) (`devin/1796142651-roadmap-live`).
- [x] Phase 1 (Third PR): persistent Binance WebSocket collector, REST gap backfill, outbox routing, stream retention and lag monitoring.
- [x] Phase 2 (Fourth PR): shared execution model, depth-aware paper matching with partial fills, slippage, `reject` mode, Sortino, backtest/paper parity (`devin/1796146803-matching-parity`). `ohlc-signal/v3` short/fractional sizing is not started.
- [x] Phase 3 (Fifth PR): stream-driven paper bots with idempotent intents and authenticated dashboard events.
- [x] Phase 4 testnet part (Sixth PR): signed Binance Spot testnet adapter, risk gate, kill switches, reconciliation, order rate limit, audit log (ADR 012). Tested against a fake exchange only.
- [x] Dashboard i18n: English, Vietnamese, Chinese with a cookie-backed language switcher; exchange panel, server error texts, dates and the market chart header included.
- [x] Production runs the stream collector (`deploy/deploy-aws.sh` defaults `COMPOSE_PROFILES=stream`); market source stays `rest`, bots stay `cron`.
- [x] Stream health panel reports `not running` (not `offline`) when the opt-in collector was never started, as on production.
- [x] Collector/worker alerts (ADR 041): heartbeat-backed `connected`, stale series, `ops_alerts` with telemetry vs data classification, dedupe and recovery; in-app panel and SSE.
- [x] Backup restore drill from S3 into a throwaway container (2026-12-03).
- [x] Phase 4 dashboard: BFF routes and `ExchangePanel` for sandbox orders, risk, kill switches and breaks. Verified against Binance Demo Trading from production.
- [x] Phase 4: opt-in exchange sandbox bots (`paper_bots.venue = exchange`, migration `0016`); fake-exchange tests only.
- [x] Mainnet live bots (`venue = live`, migration `0021`, amended ADR 017): walk-forward-supported strategies use 10 USDT entries and a 50 USDT total cap; consensus remains gated by `research_required`. Fake-exchange tests only.
- [x] Phase 4 user-data stream: the worker mirrors `executionReport` events from the sandbox WebSocket API. Tested against a fake socket only.
- [x] Phase 4: encrypted per-user sandbox credentials (`exchange_credentials`, migration `0017`, `QT_CREDENTIALS_KEY`); verified on Demo Trading from production.
- [x] Phase 4: credential review fixes (migration `0018`, `account_id`): same-account key rotation with open orders, key change blocked by exchange bots, `credentials_changed` guard, `exchange_halt` scoped to the shared account.
- [x] Mainnet code path (ADR 013): `QT_EXCHANGE_MODE=live` + `QT_LIVE_TRADING=real-money`, manual orders with a 20 USDT cap; later extended with capped, research-approved live bots by ADR 017. Fake-exchange tests only.
- [x] `ma_deviation` strategy (migration `0019`) for coin backtests and paper bots, and the same rule drawn on the Trade chart (entry/stop bands, trend, entry/target/stop markers). Chart not yet checked in a browser.
- [x] Quant roadmap Q1: grid search with walk-forward validation for coin backtests (ADR 014) and its dashboard report.
- [x] Quant roadmap Q2: paged history backfill with hole repair and date-range coin backtests (ADR 015).
- [x] Quant roadmap Q3: bootstrap intervals, trade-order Monte Carlo and deflated Sharpe on coin backtests (ADR 017).
- [x] Vietnamese beginner user guide with annotated screenshots (`docs/user-guide/huong-dan-nguoi-moi.md`).
- [x] Quant roadmap Q4: optional ATR-based entry size (`risk_pct`) shared by coin backtests and bots (ADR 018).
- [x] Quant roadmap Q5: portfolio backtest of several coins on one capital base, equal or inverse-volatility weights, rebalance, correlation matrix (ADR 019).
- [x] Quant roadmap Q6 ([roadmap](../docs/roadmap-quant.md)): exchange/live bots require approved walk-forward research at create/start; start can relink a matching fresh run; paper approval remains optional, consensus exchange/live is refused (ADR 020).
- [x] `breakout` and `momentum` strategies (migration `0024`) for coin and portfolio backtests, walk-forward and bots; form fields in three languages.
- [x] Telegram alerts (bot events and durable audit-log paper/user/system halts) with transition-only live halt audits, a five-minute settle delay, and daily PnL report; live PnL is guarded against post-snapshot credential changes (migration `0025`).
- [x] Live order safety: submission-time halt cancellation, global-halt paper matcher guard, manual idempotency keys, and password confirmation for risk increases/resumes/live-bot create/start. Fake-adapter tests only; production untouched.
- [x] Add CI gates for core pytest, Ruff, web, Compose backend tests, and Chromium exchange-panel e2e; isolate worker cron mutations and make Compose backtest tests await queued worker jobs with isolated candles. Local checks: root pytest, Ruff, web tests/typecheck/build, three Compose runs (338 passed each), and one browser E2E passed. PR #56 follow-up: disposable CI login limit is 120; candle cleanup covers setup/login failures; three Compose files (66 passed) and Ruff pass.
- [x] `consensus` bot and backtest (ADR 016, migration `0020`): tiered entry size, hard stop, Bitcoin drop guard.
- [x] Expand live bots to walk-forward-supported strategies under the existing 10/50 USDT caps and research/password gate; amend ADR 017, update the API/UI and verify with fake-exchange tests.
- [ ] Enabling mainnet on production, and each real-money order, needs separate owner approval.
- [ ] Deploy and verify hosted service and backup/restore on the owner-approved target.

Production mainnet enablement and actual orders remain owner-controlled; billing remains outside scope.

- [x] Reject non-SYNTH backtests with missing selected-range or aligned portfolio candles; prevent research approval on gapped history and limit bot signals to the newest contiguous candle segment. Added EN/VI/ZH errors, seeded strategy parity tests, and nonpositive in-sample walk-forward verdict handling. Compose tests passed after fixing a missing test import; the bot gap test also passed after state cleanup was added. Ruff and web tests/typecheck/build passed, with no parity mismatches.
- [x] PR #57 review follow-up: share consensus warmup between bots and backtests, preserve stopped state when a post-gap window is too short, and include run history in bot-list approval. Ruff and focused Compose regressions passed.
- [x] PR #57 follow-up: keep the consensus warmup skip limited to flat entry/stopped-clear decisions so open positions can exit on available voters after a gap. Compose regressions and Ruff passed.
- [x] PR #58 review follow-up: forward `QT_API_DOCS` through Compose; regenerate the universal hash lock with Windows `colorama` and PyYAML 6.0.3. Compose tests, audits, platform resolution checks, root pytest and Ruff passed.
- [x] PR #63 review follow-up: retry non-paper non-consensus exits until flat, clear exit state on flat positions, and book sub-lot/under-minimum-notional SELL dust as zero for every strategy. Fake-exchange regressions cover zero/partial fills, later re-entry, paper isolation and consensus dust; production was not changed.
- [x] Add 1m paper bot candles and widen the persisted interval constraint without changing backtest intervals or exchange/live research gating; Compose backend tests (85), Ruff, web Vitest (7) and typecheck passed.
- [x] Q7-A rotation freeze/evaluate separation (ADR 037): deterministic frozen rotation artifacts, prefix-fingerprint verification, one-shot holdout evaluation, runner freeze/evaluate stages, same-clock R2b-60 comparator metadata, typed manifest policy/freeze provenance. H1 remains locked; no real batch or bot/order action.
- [x] Q7-A review hardening: factor-panel snapshot windows/constant-IC inference, retry-pinned snapshot registration, discovery provenance checks, rotation-engine clock compatibility and complete-holdout boundary enforcement.

- [x] Rotation runtime delta/risk fidelity (ADR 038, migration `0035`): fixed total-budget target notionals, increase/trim/entry/exit intents, execution-time quantity recalculation, mean-variance runtime allocation, reduce-only risk overlay/pre-submit checks, typed manifest provenance and operator-visible state diagnostics. Monitor spot parity uses a fixed-budget runtime shadow separate from compounding research performance. Live rotation remains refused.
- [x] Forward-validation protocol for J1/R2b (ADR 039): exact bot/run identities and hashes, runtime-policy split, attribution classes, minimum evidence/maximum horizon, intervention and authority rules, and report template. Existing bots unchanged; no live authorization.
- [x] Operator visibility/docs cleanup: roadmap/API/Vietnamese beginner docs updated for ADR 038/039 semantics, composite/rotation admission, fixed-budget runtime parity and observational diagnostics; duplicate ADR 017 files disambiguated without renumbering. No visual UI added.
- [x] Per-fold turnover and trading costs in every walk-forward report (fees, turnover, modelled slippage, hedge funding, cost %) and per-bot paper costs in `GET /paper/execution-costs` (`bots`).
- [x] Deploy plan for ADR 041 ops alerts (`docs/deploy-ops-alerts.md`); not executed.
- [x] Per-bot paper capital accounting (ADR 042, migration `0038`): `capital_usdt` per bot, read-only capital report with overspend/journal-gap/unmarked diagnostics and unattributed account P&L; no order or state change.
- [x] Ops alert state changes forwarded to Telegram (migration `0039`, `ops_alerts.changed_at`), existing secrets only.
- [x] Q10-A long/short perpetual simulator (`backend/long_short.py`) with tests; no data, no run.
- [x] Q10-A measured (N=111-113, ledger N=113): **fail** — OOS Sharpe 0.339 < R2b-60 0.496, DSR 0.066 < 0.6, 7/12 profitable folds; batch closed.
- [x] Stream reconnect/backlog remediation: batched first-publish relay with partial unpublished index, separated slow stale republication, batched monitor drain with poison fallback, backpressured stream ceiling, batched open-bar persistence, stable-session reconnect backoff, and stream backlog ops alerts. Focused Compose regression coverage added; merged in PR #116, not deployed.
- [x] Stream entry-ceiling exactness: relay batches are clipped to remaining Redis Stream capacity so backpressure cannot overshoot the configured ceiling; merged in PR #118, not deployed.
- [x] Live startup/config hardening: API validates exchange mode before startup and live roadmap uses the real `QT_LIVE_TRADING=real-money` acknowledgement; merged in PR #117, not deployed.
- [x] Worker container health check fix: lightweight Redis-only healthcheck plus independent `qt:worker:arq-health` sentinel avoids heavyweight healthcheck imports and polling-loop heartbeat expiry; merged in PR #119, not deployed.
- [x] Collector lightweight container healthcheck: Compose reads the collector heartbeat through `backend.collector_healthcheck` instead of importing the full collector stack; merged in PR #120, not deployed.
- [x] Backup observability/integrity: backup script rejects incomplete pg_dump output, writes success heartbeat after encrypted S3 upload, ops alerts monitor configured backups, and shell regression tests run in CI; not deployed.
- [x] Stream alert group fidelity: ops health measures monitor and paper-bot consumer groups separately, uses the decision-relevant group in stream mode, and names the group in operator/Telegram text; not deployed.
- [x] Stream unknown-lag fail-closed handling: Redis `lag=NULL` consumer state counts existing entries as potentially undelivered and exposes `lag_unknown` detail instead of masquerading as zero backlog; not deployed.
- [x] Ops alert escalation visibility: kind/severity changes on open alerts update `changed_at` so critical escalations are forwarded instead of silently refreshed; SSE snapshots now use the same change marker; not deployed.
- [x] Backup logical restore rehearsal: CI restores the plain SQL dump into a scratch TimescaleDB database with pre/post-restore hooks and validates migration revision, hypertable catalog and sentinel data; production object/host restore still unproven.
- [x] Exact stream recovery evidence: outbox rows record their latest Redis Stream message id and the recovery sweep distinguishes slow unread/pending work from missing entries or skipped group cursors across active consumer groups; legacy NULL-id rows keep a limited fallback.
- [x] Stream retention group safety: trimming receives active consumer groups and refuses to trim while any expected group is missing, because recreation at `0-0` would otherwise lose every existing entry for that group; not deployed.
- [x] Stream dead-letter alerting: active consumer-group dead letters open ops alerts, with `paper-bots` critical in stream mode because those events were permanently skipped; alerts remain open while rows remain; not deployed.
- [x] Stream dead-letter detail visibility: stream health exposes the newest 20 dead-letter rows and the dashboard renders group/error/delivery/message evidence without any requeue or delete action; not deployed.
- [x] Fresh pre-trade exposure marks: exchange-order buys fail closed when any positive tracked holding or open market-buy remnant lacks a fresh positive mark, incomplete valuations are not written as day baselines, and sells can still reduce Spot inventory; not deployed.
- [x] Reconciliation fill-sync failure accounting: trade-read failures accumulate toward automatic exchange halt instead of being reset by later bookkeeping, and incomplete passes no longer refresh `reconciled_at`; not deployed.
- [x] Multi-account reconciliation freshness: `reconciled_at` is now all-account freshness rather than last-successful-account freshness; undecryptable stored keys and per-account adapter failures keep it stale until recovery, not deployed.
- [x] Rotation risk close-history freshness: uniformly stale risk input can no longer pass as a valid pre-trade/rebalance snapshot; monitor shadow uses the same exact-bar rule, not deployed.
- [x] Bot intervention audit trail: successful create/start/stop/relink/delete mutations write `paper.bot.*` rows with before/after status, research links and ADR 039 runtime-configuration fingerprints; not deployed.
- [x] Paper halt/resume intervention audit: halt rows carry before/after state/cancellation count and real resume transitions append `paper.resume`; repeated resume is a no-op, not deployed.
- [x] Paper risk-limit intervention audit: effective changes to any paper risk limit now append `paper.risk.update` with only changed before/after fields; unchanged updates do not fabricate interventions, not deployed.
- [x] Repeated paper halt precision: repeat halt requests preserve the original halt timestamp and write no new intervention when already halted with no residual active-order cancellation; effective residual cancellations remain audited, not deployed.
- [x] Bot restart intervention audit: starting an already running bot now writes `paper.bot.start` because the operation re-baselines and cancels pending intents, and bot intervention rows carry before/after candle baselines; relink-induced re-baselines remain represented by the relink row, not deployed.
- [x] Stale-mark regression test isolation: risk-equity stale-holding coverage uses test-only QTSTALEUSDT and pre-cleans that series, avoiding collisions with real DOGEUSDT candles in reused Compose databases; runtime unchanged.
- [x] Live user-resume audit precision: repeated user resume is a no-op when neither halt nor stored-key adapter-failure state remains; effective resumes still clear both and audit once, not deployed.
- [x] Live exchange-cancel audit/count precision: already-terminal or never-submitted orders discovered during cancellation no longer fabricate `order.cancel` audits or inflate halt cancellation counts, while unknown outcomes — including an acknowledged mirror missing at the exchange — still count as failed; not deployed.
- [x] Live resume/open-break race serialization: resumes re-check unresolved reconciliation breaks only after winning the shared control lock (plus the user lock for user resume), and new break records hold those locks through commit even when the halt update is already a no-op; regression covered for user and global races, not deployed.
- [x] Exchange credential/live-risk intervention detail: credential mutation audit rows carry non-secret before/after configured state, account-change/adapter-invalidation and ADR 039 evidence-window guidance, and effective live-risk rows carry the same guidance; not deployed.
- [x] Manual live-order intervention detail: successful manual exchange-order submissions now carry initiator/operator/evidence-window detail while bot submissions are marked bot-initiated without duplicate manual intervention guidance; not deployed.
- [x] Live resume race regression stability: lock-order tests now wait on `pg_blocking_pids` for the exact breaking backend rather than fragile query-text matching; test-only, not deployed.
