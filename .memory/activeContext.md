# Active context

**2026-12-23 — Paper global-halt race serialization.** Paper order placement checked the global kill switch without locking its control row, and paper LIMIT/STOP_LIMIT matching did the same before filling resting orders. A halt transaction could therefore commit after the check but before the paper transaction committed, letting an order or fill slip in after the kill switch. Both paths now lock the shared `trading_controls` row while reading the gate, ordering those paper transactions either before or after the halt commit; placement takes that lock before balance/order locks, matching the matcher. Race regressions now detect ungranted transactionid waits rather than statement text in `pg_stat_activity`, avoiding stale-query flakes while preserving the same concurrency assertions. Live trading, production deployment, collector and bot-source behavior are unchanged.

**2026-12-23 — Deterministic resume/break race tests.** The resume/open-break regression tests still detected the resumer's blocked lock by polling `pg_locks` for an ungranted transactionid wait inside a fixed window. Under CI load the wait was not always observed in time, flaking red on unrelated pull requests and on main; the xid comparison also depended on transaction-epoch representation. The tests now hook `_controls(lock=True)` and signal once the resumer attempts the controls row lock after the break transaction already holds it, making the commit-after-blocking ordering deterministic by construction without any lock-visibility polling. Runtime behavior, production deployment, collector, live-trading and bot-source behavior are unchanged; this is a test-only change.
**2026-12-23 — Exchange credential/live-risk intervention detail.** Follow-up ADR 039 review found credential mutations already wrote audit rows, but not the non-secret before/after state or evidence-window guidance needed for intervention-ledger review, and effective live-risk rows lacked evidence guidance. Credential update/delete rows now carry configured state, sandbox, key hint, account-change/adapter-invalidation detail and split-or-invalidate guidance without secret material; effective live-risk rows carry the same guidance. Runtime credential, order, production, collector and bot-source behavior are unchanged.

**2026-12-23 — Resume/open-break race serialization.** Live user and global resume previously checked unresolved reconciliation breaks before locking their halt state, while a break transaction could commit after that check but before the lock was won; when the halt was already set, its conditional update did not even need the row lock. Resumes now check open breaks only after locking the shared control row (and the user row for user resume), while `_record_break` holds those same locks before committing its halt even if the halt update is a no-op. Runtime order placement, production deployment, collector, live-trading and bot-source behavior are unchanged.

**2026-12-23 — Paper risk-update no-op precision.** Follow-up ADR 039 review found resubmitting unchanged paper risk limits wrote no intervention audit but still rewrote the settings row `updated_at`, falsely implying a control mutation. Unchanged submissions now leave the row untouched; effective updates still mutate and audit only changed fields. Runtime gates, production, collector, live-trading and bot-source behavior are unchanged.

**2026-12-23 — Paper-halt bot-stop audit detail.** Follow-up ADR 039 review found halting paper trading stops running bots, but the halt intervention did not identify those bots and an already-halted repeat that stopped a residual running bot could avoid audit entirely. Halt rows now carry the count and ids of stopped bots and effective repeated halts remain audit evidence; ineffective repeats stay no-ops. Runtime order behavior, production, collector, live-trading and bot-source behavior are unchanged.

**2026-12-23 — Restart cancellation attribution.** Follow-up bot lifecycle review found start/restart/relink cancellation marked pending intents `bot_stopped` even when the bot was restarting, misattributing restart interventions as stops in evidence. Lifecycle cancellation now uses `bot_restarted` for start/restart/relink and keeps `bot_stopped` only for stop. Runtime order behavior, production, collector, live-trading and bot-source behavior are unchanged.

**2026-12-23 — Repeated bot-stop no-op precision.** Follow-up ADR 039 review found repeating `POST /paper/bots/{id}/stop` on an already stopped bot rewrote the bot row timestamp even when it neither cancelled residual pending intents nor settled an open hedge, while any such effects were not distinguished in audit. Repeated stops now leave the bot row untouched when ineffective; effective repetitions write `paper.bot.stop` with cancellation/settlement detail. Production, collector, live-trading and bot-source behavior are unchanged.

**2026-12-23 — Paper resume no-op precision.** Follow-up audit review found repeating `POST /api/v1/paper/risk/resume` while not halted still rewrote the risk-settings row timestamp even though no audit intervention was recorded. Repeated resumes now leave the locked row untouched; effective resumes still clear the halt and audit once. Production, collector, live-trading and bot-source behavior are unchanged.

**2026-12-23 — Live user-resume audit precision.** Following the paper/global resume hardening, repeating `POST /api/v1/live/risk/resume` while neither user halt nor stored-key adapter-failure state remains no longer fabricates a `risk.resume` intervention. Effective resumes still clear the user halt and failure count in one locked transaction and audit once. Password confirmation, open-break blocking, production, collector, live-trading and bot-source behavior are unchanged.

**2026-12-23 — Stale-mark regression test isolation.** Follow-up review of the repeated-halt validation found the shared Compose database could already contain a real DOGEUSDT candle at the exact stale minute, so the risk-equity regression failed before its own fixture setup. The test now uses the test-only QTSTALEUSDT series and removes that series before and after the scenario, making repeated runs on a reused database idempotent without touching production-like symbols. Runtime behavior, production deployment, collector, bot-source and trading mode are unchanged.

**2026-12-23 — Global trading-resume audit precision.** Repeating `POST /ops/trading-resume` while neither global nor shared-key exchange halt state nor adapter-failure state remains is now a no-op rather than a fabricated `controls.global_resume` intervention. Effective resumes still clear all three states and audit once under the locked control row. Production, collector, live-trading and bot-source behavior are unchanged.

**2026-12-23 — Strict stored-hash hex validation.** Follow-up auth review found Python `bytes.fromhex` accepts ASCII whitespace, so a whitespace-padded malformed stored hash of the right text length could still reach scrypt before necessarily failing comparison. Verification now requires exact hex digits before decoding; canonical lowercase hashes and valid login semantics are unchanged. No schema, production, collector, live-trading or bot-source change.

**2026-12-23 — Repeated paper halt no-op precision.** Independent ADR 039 review found repeating `POST /paper/risk/halt` overwrote the original `halted_at` timestamp and appended another `paper.halt` intervention even when the account was already halted and no order remained to cancel. Repeated halts now preserve the first halt timestamp and are audit no-ops when they have no residual cancellation effect; residual active-order cancellation remains represented because it is a real intervention. Production, collector, bot-source and trading mode are unchanged.

**2026-12-23 — Stored password-hash fail-closed verification.** Independent auth review found malformed persisted `password_hash` values could make login raise a server error while splitting or hex-decoding the stored field. Verification now treats non-string, wrongly shaped, non-hex or extra-field hashes as invalid credentials before scrypt work; canonical hashes and valid login semantics are unchanged. No schema, production, collector, live-trading or bot-source change.

**2026-12-23 — Bot restart intervention audit.** Starting an already running bot is a runtime restart because it re-baselines the decision cursor and cancels pending intents. That transition now writes `paper.bot.start` even when status and configuration fingerprint are unchanged, and bot audit rows carry before/after candle baselines; relink-induced re-baselines remain represented by the relink intervention. Runtime behavior, production deployment, collector, bot-source and trading mode are otherwise unchanged.

**2026-12-23 — Paper risk valuation fail-closed on incomplete marks.** Manual and bot paper BUY risk valuation now requires every positive holding to have a positive 1m close no older than five minutes. Missing or stale marks refuse new BUY orders with `price_unavailable` and pause BUY limit matching without writing an incomplete daily-equity baseline; SELLs can still reduce inventory. Read-only account/risk status formatting, production, collector, bot-source and trading mode are unchanged.

**2026-12-23 — Session JWT type validation.** Independent auth review found a syntactically valid token with a non-string `jti` could escape authentication as a server error while constructing the session UUID. Authentication now rejects non-string `jti` values before UUID parsing; valid sessions, expiry, revocation, production, collector, bot-source and trading behavior are unchanged.

**2026-12-23 — Paper execution-cost configuration evidence.** `/api/v1/paper/execution-costs` now exposes the backend process's non-secret configured maker/taker fee rates, fixed slippage basis points and depth participation alongside measured costs, so forward evidence can be compared with the intended research protocol instead of relying on undocumented deployment environment. Execution behavior, production, collector, bot-source and trading mode are unchanged.

**2026-12-23 — Live risk-update audit precision.** Independent audit review found `PUT /api/v1/live/risk` wrote `risk.update` even when the submitted settings were already current, so no-op requests were indistinguishable from effective operator control changes. Updates now compare the locked current row, mutate only changed fields, and audit changed before/after values in the same transaction; numerically unchanged resubmission is a no-op. Password confirmation semantics, live-trading gates, production, collector and bot-source behavior are unchanged.

**2026-12-23 — Audit redaction contract consistency.** Follow-up review found the detailed API contract still described only punctuation-insensitive sensitive-key redaction after Unicode hardening merged. The contract now documents NFKC/casefold normalization and fail-closed redaction for keys that remain non-ASCII; runtime behavior is unchanged. No production deployment, collector start, live-trading or bot-source change.

**2026-12-23 — Backend deployment intervention audit.** ADR 039 already required deployment-event intervention records, but deploy provenance was read-only and no durable audit row distinguished one deployed backend revision/migration combination from another. API startup now records a deduplicated transaction-local `deployment.backend` row when `QT_DEPLOY_*` provenance is present, using a database advisory lock and including revision, branch, dirty flag, deploy timestamp and live migration revision. Missing/unparsable provenance stays null in the read-only endpoint and does not fabricate audit. No production deployment, schema migration, collector start, live-trading or bot-source change.


**2026-12-23 — Audit redaction Unicode hardening.** Independent security review found audit detail keys written with Unicode homoglyphs or compatibility spellings could bypass the defensive sensitive-key matcher. Key matching now uses NFKC plus casefolding and redacts any still-non-ASCII key as structurally uninspectable, so Cyrillic homoglyphs cannot expose accidental secrets while `key_hint` remains visible. Read-only endpoint semantics, normal audit writes, production, collector, bot-source and trading behavior are unchanged.


**2026-12-23 — Manual paper-order intervention audit.** Independent ADR 039 review found the protocol required audit/intervention records for manual orders, but successful manual paper-order creation and operator cancellation left only ordinary order rows. Creation now appends transaction-local `paper.order.create` rows and operator cancellation appends `paper.order.cancel`, including when the target is bot-generated; rejected orders write no intervention. Bot-created orders still do not write creation rows because their intents/events are the bot evidence, while halt-caused cancellations remain represented by the halt intervention. No schema, endpoint breaking change, production deployment, collector start, bot-source or trading-mode change.


**2026-12-23 — Redis unknown stream-lag hardening.** Independent ops review found Redis `XINFO GROUPS` can report `lag=NULL` when a consumer-group cursor cannot be compared with the stream (for example after an operator `XGROUP SETID` mistake). The previous `lag or 0` normalization silently converted that unknown backlog state to zero. Stream observation now treats unknown lag conservatively as all existing entries potentially undelivered and exposes per-group `lag_unknown` detail. No production, collector start, bot-source or trading behavior change.


**2026-12-23 — Audit-detail redaction hardening (merged in PR #126).** Independent security review found the defensive audit-log redactor only removed hyphens/underscores before matching sensitive keys, so separator variants such as `api.key` or `session cookie` could bypass the intended protection if a future audit writer accidentally recorded them. Key matching now strips non-alphanumeric separators and covers passphrases, access/private keys, sessions, cookies and credentials; `key_hint` remains visible because it is intentionally non-secret. Read-only endpoint semantics, normal audit writes, production, collector, bot-source and trading behavior are unchanged.


**2026-12-23 — Audit-log read endpoint (merged in PR #124).** Production interventions could not be re-queried externally because audit rows required direct database access. Authenticated `GET /api/v1/ops/audit-log` and BFF `/api/ops/audit-log` now expose newest-first audit rows with bounded `limit`, stable `before_id` pagination and exact `action` filtering. Detail is recursively redacted for keys containing password/secret/token/API-key markers as defense in depth; normal audit writes remain non-secret by design. Read-only; no production, collector, trading or bot-source change.


**2026-12-23 — Deployment provenance endpoint (merged in PR #123).** Production audits could not prove which git revision or migration the host was actually serving. The backend image now accepts optional non-secret build-time `QT_DEPLOY_*` provenance exported by `deploy/export-revision.sh`; `deploy-aws.sh` sources it for real deploys, while manual Compose operators must source it explicitly. Provenance is deliberately not persisted in `prod.env`, so stale files cannot misreport a later build. Authenticated `GET /api/v1/ops/deployment` and BFF `/api/ops/deployment` report revision/branch/dirty/deploy time plus the live `alembic_version`. No deployment, runtime trading, collector or bot-source change.


**2026-12-23 — Worker missing-heartbeat visibility (merged in PR #122).** Ops alerts previously stayed silent when the worker heartbeat key was completely absent, even though an expired heartbeat was critical. With worker cron enabled, a missing heartbeat now opens a process warning (startup/Redis-reset ambiguity), while an expired heartbeat remains critical; `QT_DISABLE_WORKER_CRON=1` suppresses the warning because no cron is expected. Dashboard and Telegram copy distinguish never-seen heartbeats instead of printing an empty/`None` age. No runtime trading, collector, deployment or bot-source change.


**2026-12-23 — Dependency vulnerability audit enforcement (merged in PR #121).** Manual production-dependency audits were clean but only point-in-time because CI did not audit backend or web dependencies. CI now runs pinned `pip-audit` against the hashed backend production requirements and `npm audit --omit=dev` against the web lockfile, so newly disclosed production dependency vulnerabilities fail pull requests before merge. This is CI-only: no runtime, production, collector, bot-source or trading change.


**2026-12-23 — Collector lightweight container healthcheck (merged in PR #120, not deployed).** The collector Docker check previously ran `python -m backend.collector --check`, importing the market/database collector stack merely to read one Redis heartbeat key. Compose now uses `python -m backend.collector_healthcheck`, reusing the lightweight Redis key checker; local import cost falls from about 0.80s to 0.19s on this VM. No collector restart, production change or bot-source change.

**2026-12-23 — Worker container health check fix (merged in PR #119, not deployed).** The Docker healthcheck imported the full ARQ worker settings just to read Redis, taking about 1.5 seconds even on a warm local VM against a 3-second timeout and plausibly timing out on a smaller/busier host. The worker also coupled sentinel writes to its main polling loop with only a one-second expiry margin. The worker now maintains an independent `qt:worker:arq-health` sentinel every five seconds (15-second TTL), and Compose uses a lightweight `backend.worker_healthcheck` module that reads that key without importing trading/backtest dependencies. Application-level ops alerts remain responsible for missed work. No production or trading change.

**2026-12-23 — Stream entry-ceiling exactness (merged in PR #118, not deployed).** Relay backpressure now clips each PostgreSQL outbox batch to the remaining Redis Stream capacity instead of overshooting `QT_STREAM_MAX_ENTRIES` by up to a full batch. Candles that do not fit remain unpublished in PostgreSQL until capacity returns. No collector restart, production change or bot-source change.

**2026-12-23 — Live startup/config hardening (merged in PR #117, not deployed).** The API lifespan now validates `QT_EXCHANGE_MODE` at startup just like the worker, so `live` without the exact `QT_LIVE_TRADING=real-money` acknowledgement fails closed before services start. The live roadmap now names the real acknowledgement variable instead of the stale `QT_LIVE_TRADING_ENABLED=1`. No live trading, credential, deployment or bot-source change.


**2026-12-23 — Stream reconnect/backlog remediation (merged in PR #116, not deployed).** Production evidence: reconnect storm plus >30k Redis entries, ~8h relay lag and ~1k unpublished outbox rows while ops alerts were empty. Code causes fixed in branch: hot relay no longer republishes slow consumer entries (batch first-publish only), stale republication is a 15-minute recovery sweep, monitor drains in batches, open bars no longer write PostgreSQL inside the WebSocket read path, backoff resets only after a stable 60-second session, relay pauses at the stream-entry ceiling, and ops alerts cover consumer lag/pending plus outbox backlog, with explicit dashboard/Telegram formatting. Bots remain REST/cron; no collector restart, production change or live trading.

**2026-12-23 — Rotation monitor warmup/funding read reduction (merged in PR #115).** Production rotation monitor endpoints for J1/R2b time out at the BFF because each request rereads up to 1,000 warmup bars for every rotation symbol and attaches funding for all ten symbols. The fix sizes warmup from the actual feature/regime/ATR/allocation/risk lookback (201 bars for the current 20/200 J1-R2b configuration instead of 1,000) and attaches funding only to the hedge symbol. Operator deploy notes now expect migration `0039` and the real Redis groups `candle-monitor`/`paper-bots`.

**2026-12-22 — Q10-A measured: fail (ledger N=113).** `scripts/research_q10.py` `prepare-perp` / `register` / `measure`: UM perp 1d snapshot (monthly archive + daily-file pass for missing dates, 0 gaps), registration pins proposal, snapshot and code hashes, then reserves N=111-113. Scores are the Q8-B composite on `q8b_series`; a bar without funding prints leaves the symbol unselected. Result OOS Sharpe 0.339 vs R2b-60 0.496, DSR 0.066, 7/12 profitable folds, MDD 42.5%, 12 short liquidations, fees 709 + funding 199 on 10k. First run crashed in the gate check before any figure (recorded `aborted`, fix pinned by `q10a-amendment-1.json`). H1 locked; market-neutral long/short on this composite does not beat the comparator.

**2026-12-22 — Q10-A long/short simulator (precondition only, not measured).** `backend/long_short.py`: dollar-neutral perp book, score at bar t close traded at t+1 open, top/bottom k equal weight (gross/2 per side), fee per fill on the slipped price, 1x isolated per leg (a short is liquidated for its margin when the bar high reaches twice its average entry), funding `-rate x qty x close` per print (longs pay positive, shorts receive), missing funding counted not imputed, flat below `min_symbols`. `walk_forward` picks the rebalance with the best train Sharpe per fold (clock restarts at fold and test start), then one continuous OOS book; per-fold fills/turnover/fees/slippage/funding/cost %/liquidations, DSR from returns (short trips do not fit `trade_returns`), capacity at 10k USDT vs trailing 30-day median quote volume. Ledger untouched, N=110.

**2026-12-22 — Ops alerts forwarded to Telegram.** Migration `0039_ops_alert_changed_at` adds `ops_alerts.changed_at`, set by `ops_health.record` on opened/reopened/resolved only. `telegram.alerts()` adds one line per change in the tick's `(cursor, until]` window (`ops_alert_line`), so a failed send is retried and each change goes out once; telemetry lines say "(telemetry)" and "nến vẫn mới (REST)". Uses the existing `QT_TELEGRAM_BOT_TOKEN`/`QT_TELEGRAM_CHAT_ID`.

**2026-12-22 — Per-fold and per-bot trading costs.** Walk-forward segments (`WalkForwardSegment`, generic/logistic/composite/rotation) now carry `fees`, `turnover`, `turnover_pct`, `slippage_cost` (fixed-bps model on the window's traded notional, an estimate), `funding_pnl` (rotation hedge funding by equity-curve time; null without funding data) and `cost_pct` = (fees + slippage − funding) / window start equity; returns stay net of them and no strategy result changes. Stored runs keep null cost fields. `GET /paper/execution-costs` adds `bots`: each bot's spot fills, hedge actions, turnover, fees, measured next-open slippage, hedge funding and net cost in USDT. Backtest fold table shows turnover %, fees, slippage, funding, cost %.

**2026-12-21 — Collector/worker alerts ([ADR 041](../.adr/041-ops-alerts.md)).** Production `connected=false` with `groups=[]` means no collector ran against that Redis (any collector creates `candle-monitor` within 0.5 s); the misleading values were 60/60 `live` rows that never expire and REST-fresh candles. Stream health now requires the `:alive` heartbeat for `connected`, reports `alive`, `heartbeat_age_seconds` and `stale` series. `backend/ops_health.py` + `ops_alerts` (migration 0037): collector/worker heartbeat 180 s, candle grace 3/4/5/10/15/60 min for 1m/15m/1h/4h/1d/1w, bot decision overdue; kinds telemetry/data/process/decisions; dedupe per key, 15-minute reopen window, recovery state. Worker cron and collector both sweep; `GET /api/v1/ops/alerts` evaluates on read; SSE `ops.alert`. In-app only; external channel waits on Lam.

**2026-12-21 — Q8-B (N=103-110): discovery pass, rotation fail.** Futures positioning on the Q8-A 30-symbol snapshot (`positioning.json` `5305960a…1f65`, preregistration `2df3c15c…fad`, committed `5f481b4` before measuring). Discovery [2022-02-01, 2023-08-01) (OI archive starts 2021-12): G01 OI change 20 low IC 0.060 ICIR 0.30, G02 0.063/0.29, basis G03/G04 ICIR 0.11/0.13 fail; selected G01+F05+F04. Rotation OOS 2023-08-19 to 2026-11-30, 12 folds: Sharpe 0.25, +7.3%, MDD 53.5%, 5/12 folds, DSR 0.25 at N=110, 1849 fills, vs R2b-60 same universe Sharpe 0.50, +50.0%, 733 fills. Rotation trials were `aborted` twice and re-run with the same frozen config: a report-schema KeyError before any metric, then result `d08dc60e` (Sharpe 0.25, +7.1%) superseded because `open_interest_change` scored windows with a missing interior day against the registered data rule; discovery rows were identical under the fix. No alpha passes; H1 locked. Offline-only features (`ResearchFeatureName`); API/bots keep `StudyFeatureName`.

**2026-12-21 — Q8-A (N=91-102): discovery pass, rotation fail.** 30-symbol universe by 2020-Q4 volume (`research/q8-2026-12/`). Discovery selected F05 (low vol) + F04 (MA gap 60, low); the composite rotation OOS 2023-2026 had Sharpe 0.08, -13.8%, 4/13 folds, DSR 0.20 at N=102, below R2b-60 on the same universe (0.50). Q8-B (open interest/basis) next with its own discovery window (metrics archive starts 2021-12). H1 locked.


**2026-12-21 — Q7-A funding verdict date fix (Devin Review on PR #102).**
Discovery now refuses to turn a trailing funding archive gap into missing
evidence before the plan §7.5(2) verdict date 2026-12-31
(`FundingEvidencePending`; the runner exits before any ledger event). Q7-A was
measured on 2026-12-20, so its F07/F08 verdict was early; recomputed with the
clock at 2026-12-31 the panel and selection are identical
(`insufficient_factors`): Binance has no daily funding archive and the December
monthly file cannot appear before January. No number, ledger event or trial
count changes; Q7-B is the registered funding re-measurement.

**2026-12-21 — Q7-B funding re-measurement: insufficient_factors.** Series cut at
2026-12-01 (last published funding print); full Q7-A panel re-run with funding
measured. F07 IC 0.050, ICIR 0.141 (< 0.15), q 0.043; F08 IC 0.028, ICIR 0.076.
Only the volatility family passes again, so rotation N=89-90 is `blocked`.
Cumulative trial count N=90. H1 stays locked.

**2026-12-20 — Q7-L low-volatility rotation: fail.** Registered after Q7-A
(N=85-86, `q7l-preregistration.json` committed before the run). OOS 13 folds:
Sharpe 0.67, return +65.5%, MDD 22.4%, DSR 0.63 at N=86, verdict `weak`
(5/13 profitable folds, need 7) and below the R2b-60 comparator (Sharpe 0.94,
+282.6%, MDD 52.8%). Cost scan 0.002/15 bps in `q7l-results.json` re-ran fold selection (Sharpe 0.45);
`q7l-cost-scan.json` holds each tuple fixed: rebalance 3 Sharpe 0.54 -> 0.38,
rebalance 7 0.27 -> 0.16. No rotation passes
the registered gate; cumulative trial count is now N=86. H1 stays locked.

**2026-12-20 — Q7-A discovery measured: insufficient_factors.** Snapshot
`2096ab33…62b6`, preregistration `a0b82f47…2051`, discovery artifact
`9e8153e1…8593`. Only the volatility family passed (F05 low-vol 20: signed IC
0.072, ICIR 0.175, q 0.021; F06 also eligible). F10 taker-buy 60 missed on ICIR
(0.138 < 0.15). F07/F08 were missing evidence (December funding archive
unpublished, plan decision 2). Selection needs at least two families, so the
Q7-A rotation trials (N=83–84) are ledger-`blocked` and no rotation was frozen.
F01–F10 consumed N=73–82. Any low-volatility follow-up is a new registration;
do not re-score F07/F08 or relax thresholds for this batch. H1 stays locked.

**2026-12-20 — Branch audit hygiene.** After the quant-evolution stack merged,
104 confirmed-merged non-backup branches were deleted. `plan/quant-upgrade`,
`research/round3-perfect-bot` and `design/short-hedge` were also deleted because
their document payloads are byte-identical in `main` and the branches are
therefore superseded. The remaining remote heads are `main` plus five
`backup/oregon-2026-12-12/*` research backups. The F14–F17 backups remain
unmerged by governance decision; the detached-run backups are preserved as
unaudited research evidence; the portfolio-optimizer backup is merged but kept
with the backup set until the owner explicitly retires it.

**2026-12-20 — Q7-A funding completeness masking.** Discovery measurement now
marks only bar buckets intersecting missing interior, leading or trailing
funding intervals as unavailable, so funding hypotheses cannot score partial
prints as complete evidence while non-funding hypotheses and unaffected windows
remain measurable. The check uses Binance UM's maximum eight-hour funding
cadence with a small timestamp tolerance. Funding attachment now uses each
bar's open/close boundaries, including first-bar prints without pulling older
history into that bar. Holdout remains locked.

**2026-12-20 — Rotation execution feasibility hardening.** A second ADR 038
review round closes four runtime edge cases: testnet top-ups are sized at the
rounded protected IOC price, policy-capped bots whose maximum possible order
cannot meet the 5 USDT minimum are rejected at admission, and mid-period risk checks
combine drifted current exposure with the last rebalance's zero-target exits so
partially filled exits still complete. H1, live venue and deployment remain
unchanged.

**2026-12-20 — Operator visibility/docs cleanup.** Workstream F documentation
now distinguishes ADR 038 allocation/risk API diagnostics from research approval
(`operational_observation`), updates English/Vietnamese roadmap and beginner
material for composite/rotation admission, fixed-budget delta targets,
reduce-only risk behavior and forward-validation evidence rules, and
disambiguates the duplicate legacy ADR 017 files without renaming them. The API
contract now reflects typed manifest provenance, fixed-budget monitor parity and
`rotation_risk` exits. No visual rotation diagnostics UI was added, because the
API response contract is not yet deployed/stable.

**2026-12-20 — Forward-validation protocol.** ADR 039 and
`docs/forward-validation-protocol.md` register the J1/R2b paper-bot evidence
protocol: exact production bot/run identities and legacy manifest hashes,
explicit runtime-policy discontinuity at ADR 038 deployment, separation of
alpha/comparator evidence from beta, execution noise, fees, funding, risk exits
and sample insufficiency, minimum 30-day/8-opportunity operational and
12-opportunity/10-fill evaluation thresholds, a 120-day maximum horizon,
intervention rules and stop/scale authority. Existing bots were only read, not
changed; no live bot/order, holdout opening or deployment is authorized.

**2026-12-20 — Rotation runtime review hardening.** Follow-up review fixes make
ADR 038 closer to the intended fixed-budget execution contract: mid-period
reduce-only checks use drifted current weights rather than stale stored targets,
policy-capped equal-weight targets are clipped to 45% per symbol/90% total,
paper and testnet BUY top-ups are clipped by actually free quote balance, and
exchange placement preserves the originating rotation/risk detail. The monitor
shadow now consumes exchange filled quantities as well as paper fills. H1,
live venue and deployment remain untouched.

**2026-12-20 — Q7-A review hardening.** Rotation-freeze review fixes close
several evidence-integrity holes before Q7-A is run: factor panels accept
snapshot `start_ms`/`end_ms`, report exclusive segment ends and suppress
floating-point false significance for constant IC grids; canonical snapshot rows
expose `open_ts` for the rotation engine; snapshot preparation/registration is
retry-pinned and refuses replacement or wrong windows; candidate freezes verify
discovery provenance; and holdout evaluation rejects boundaries the series
cannot satisfy instead of silently shortening H1.


**2026-12-20 — Rotation runtime delta/risk fidelity.** ADR 038 implements
Workstream D on the runtime branch: rotation decisions now target notional
deltas instead of set membership, paper/testnet execution recomputes increase or
trim quantities from actual holdings at submit time, mean-variance allocation is
wired into runtime selection, invalid/binding risk snapshots are reduce-only,
mid-period reductions do not move the rebalance clock, and typed freeze/policy
provenance is exposed in bot state. Composite factor rotation remains explicitly
out of runtime scope. No live venue, holdout opening or deployment is involved.

**2026-12-20 — Q7-A governance artifacts.** ADR 036 adds canonical
pre-registration generation, a hash-chained append-only trial ledger and the
`research_quant_upgrade.py` prepare/register/measure-discovery pipeline. H1 is
represented as locked and discovery refuses unreserved or snapshot-mismatched
runs. No real batch has been reserved or measured by the infrastructure change
itself.

**2026-12-20 — Q7-A factor-panel inference.** ADR 035 adds the offline
`study_factor_panel` measurement layer: signed cross-sectional IC, ICIR on the
3-bar grid, hole-preserving Newey–West/HAC inference, BH q-values, Holm adjusted
p-values and deterministic discovery selection. It does not execute the batch,
select real factors, open H1 or change gates.

**2026-12-20 — Q7-A research snapshot foundation.** ADR 034 adds the pure
`backend.research_data` snapshot layer: contiguous Spot clock validation,
canonical OHLCV/funding serialization, fingerprint v2, explicit missing-data
coverage, atomic artifacts, bounded public-data retries and shared no-look-ahead
funding bucketing. Runtime `attach_funding` now delegates to the pure helper
without changing output shape. No factor trial, holdout evaluation, gate, bot
or order behavior is introduced.

**2026-12-20 — Quant evolution consolidation.** The owner approved turning the
repository review into implementation work. `docs/quant-evolution-execution-plan.md`
now sequences audit consolidation, Q7-A factor-alpha foundations, rotation
freeze/evaluate separation, runtime rotation fidelity and forward-validation
governance. The final Quant upgrade plan and round-3 audit documents are being
brought onto the mainline; no holdout, live bot, real-money order or research
gate change is part of this consolidation.

**2026-12-14 — Paper rotation hedge capital cap.** Paper `HEDGE_OPEN` now
sizes from `min(shared free+locked USDT, bot order_notional_usdt)` before
applying `hedge_pct`, so one bot cannot use the shared account as every bot's
capital budget. The J1 4h bot with a 2,000 USDT budget now opens a 500 USDT
hedge at 25%; the J1 1d bot's 10,000 USDT budget remains approximately
account-sized. The backtest's own-equity sizing is unchanged.

**2026-12-20 — Account-level paper hedge cap.** ADR 040 caps aggregate open
hedge margin per paper account at a configurable share of equity (default 25%).
New hedge opens are serialized under shared balance/risk-row locks and reject as
`account_hedge_cap` when existing plus candidate margin exceeds the cap; the
code never resizes or force-closes grandfathered hedges. After the risk-row
serialization point, equity refreshes use a read-only statement snapshot rather
than locking newly inserted asset rows, avoiding lock-order deadlock with spot
orders. Malformed or unknown open-hedge state fails closed. Risk status exposes `hedge_margin_usdt`,
`hedge_margin_pct`, and `max_hedge_margin_pct`; the Trade risk panel edits the
cap and displays current aggregate usage. A cap change writes
`paper.risk.hedge_cap` with before/after values and splits the ADR 039 evidence
window. This is paper-only operational risk control, not research approval or
live authorization.

**2026-12-14 — Telegram Sharpe dash.** A6c, the daily A6b Telegram report and
Q9 are deployed (`dca81a8`). The Telegram monitor line prints `Sharpe —` instead
of `Sharpe None` when live Sharpe is undefined.

**2026-12-13 — Q9 paper execution-cost calibration.** Implemented ADR 033 on
independent branch `devin/1797174895-q9-execution-cost-calibration`, based on
`origin/main` at `98620ab`. The authenticated owner-scoped endpoint summarizes
linked spot bot MARKET fills against the next-interval candle open; the
non-SYNTH backtest form offers localized, manually applied fee/slippage
suggestions after 30 referenced fills. This remains advisory and does not
change orders, bots, risk controls, or historical run costs. Regenerated
OpenAPI and updated API/roadmap docs. Local execution-cost tests passed
(7 passed, 2 Compose-gated skips); the qtq2 tests service passed all 9 tests.
Ruff, web typecheck, 12 i18n tests and production build passed. Only the tests
image was rebuilt; qtq2 runtime container IDs were unchanged. No UI visual
check or CI run was performed.

**2026-12-13 — Daily A6b Telegram report.** The stacked Telegram branch extracts
`monitor_for_bot(connection, bot)` without changing owner-scoped API lookup,
then adds the read-only monitor lines and repeat-while-decaying warning to the
daily UTC report. Monitor-only reports are sent without equity snapshots; bot
calculation errors are isolated per nested transaction.

**2026-12-13 — A6c cap-aware alignment-gap review fix.** The rotation-only gap
check now compares `live_start` against the first of the newest
`MONITOR_MAX_LIVE_BARS` raw clock candles at or after `first_live_open`, avoiding
a false gap when the live window cap advances its start. A pure capped-history
test confirms complete alignment reports no gap; the missing-non-clock-candle
test still passes. Local monitor tests passed (24, 4 Compose-gated skips);
qtq2 tests passed all 28. Ruff and diff-check passed; only the qtq2 tests image
was rebuilt/run with `--no-deps`, and qtq2 API/worker/web stayed running.
`quanttrading-*` was untouched. PR #85 CI was paused at the `0f05050` snapshot
(2 passed, 0 failed, 4 pending, 1 skipped); no post-push checks were run.

**2026-12-13 — A6c leading alignment-gap review fix.** Rotation monitoring now
flags a leading gap when the first raw clock-symbol candle at or after
`first_live_open` precedes the aligned `live_start`; single-coin behavior and
parity-window counts remain unchanged. Local monitor tests passed (23, 4
Compose-gated skips); the qtq2 tests service passed all 27 tests. Ruff and
`git diff --check` passed. Only the qtq2 tests image was rebuilt/run with
`--no-deps`; qtq2 API/worker/web stayed running and `quanttrading-*` was
untouched. PR #85 CI remains paused at the 9f05608 snapshot (4 passed, 0
failed, 2 pending, 1 skipped).

**2026-12-13 — Alpha A6c rotation decay monitor.** Extended ADR 032's
read-only monitor to rotation bots, including hedge parity. Rotations use the
same successful owner-matched research gate, aligned per-symbol candles, the
worker's funding attachment, and a cadence-aligned shadow anchor. Parity
matches `(action, symbol, leg)` and excludes rebalance fills and the newest
live bar; spot/hedge differences and optional hedge-action counts are
displayed in EN/VI/ZH. Review fixes now bound warm-up rows per symbol, preserve
rebalance phase when the live window slides, and pass tuned parameters through
`params_at`. Local monitor tests passed (22, 4 Compose-gated skips); the qtq2
tests service passed all 26 tests. Ruff and diff-check passed. The qtq2 app
containers remained running; `quanttrading-*` was untouched. PR #85 CI remains
paused. The monitor-result visual check remains incomplete because the running
qtq2 API does not expose the endpoint. A6 is complete for supported bots;
logistic bot attachment remains out of scope.

**2026-12-09 — Research Lab and provenance.** ADR 028 adds a local, chronological
holdout with frozen walk-forward parameters and a fee/slippage grid. Successful
worker runs store their manifests in the existing result JSONB. Bot research
approval now requires recorded trials and a deflated-Sharpe probability of at
least 0.6 after the existing checks. Lam confirmed 0.5 on 2026-12-10 and
raised it to 0.6 the same day.
Core and Ruff passed. Three Compose tests fail because the bot response query
omits the saved robustness block. The create/start gate receives the full
result. Updating the response query requires permission to edit `backend/bots.py`.

**2026-12-08 — Alpha A6a composite paper bots.** Implemented ADR 027's
paper-only composite bot schema, frozen signal spec, matching research gate,
1,500-bar decision path and shared A3 scoring. Added migration 0031, funding
attachment reuse, localized creation/inspection UI and API/database/roadmap
documentation. Verification passed: backend target suites 73 passed / 81
skipped, Ruff, web typecheck, 38 Vitest tests and production build. A review
follow-up records that frozen weights use the stored report's four-decimal
precision and can differ from full-precision backtest weights near thresholds.
The `qtq2` test stack was rebuilt to migration 0031; all 93 targeted gated
tests passed across the full run and a migration-test rerun, including the
one-bar parity test. The separate `quanttrading` containers were untouched.
The UI is visually unverified. Review fixes also preserve the frozen signal
when relinking a composite bot and keep composite out of backtest strategy
validation while retaining it for bot responses.

**2026-12-08 — Vietnamese project documentation.** On branch
`devin/1796752525-project-docs-vi`, added the beginner-to-thesis documentation
set under `docs/tai-lieu-du-an/`, linked it from the root README and dashboard
guide, and corrected the guide's stale consensus-only mainnet text. Current
code requires matching approved walk-forward research for exchange/live bots;
consensus is refused. The reported SMA/BTCUSDT result is from
`docs/roadmap-alpha.md`; raw results are not in the repo for independent
reproduction. A local link/anchor and Mermaid check passed on 14 Markdown
files, all five Mermaid diagrams parsed, and no TODO/XXX markers were found.

**2026-12-08 — Alpha roadmap A5 non-price data.** Added taker-buy volume storage,
NULL-only closed-candle repair, and resumable USD-M funding-rate history with
gap retries on the shared backfill budget. The new A1 features are wired into
requested research paths only; plain backtests, SYNTH and bots remain
unchanged. Added EN/VI/ZH selectors, OpenAPI, API/database/roadmap docs and
regression/integration coverage. Open interest remains out of scope.

**2026-12-08 — Alpha roadmap A4 logistic model.** Implemented the strict
walk-forward-only logistic request, purged/embargoed NumPy Newton fitting,
per-fold and pooled diagnostics, worker dispatch and bot research-link refusal.
Added the localized Backtests form/report and strict client contract, and
updated OpenAPI plus the Alpha/API documentation. The focused backend suite
passed (102, 1 skipped), including the 10,000-bar, six-feature, 99,500-unit
logistic walk-forward benchmark in 5.356s. Web typecheck and 16 focused
logistic/i18n tests passed, and the production build passed. The UI is
visually unverified. The A4 review follow-up formats top-level logistic
walk-forward Sharpe values with the shared four-place half-even formatter;
LogisticReport diagnostics remain at six places.

**2026-12-08 — A3 review follow-up.** Walk-forward composite scoring now
evaluates only training/test ranges, retains no per-candidate full-history
scores, reuses forward-return targets and signed cross-sectional features, and
caches time-series IC target ranks across components. ICs at or below 1e-12
receive zero weight, explicit null capital/fee/allocation defaults are rejected
by the web contract, and the composite feature selector has a full-width row.
The single-coin composite budget is now 125,000 simulation units. Backend
composite, rotation and alpha-study tests passed (66); its 2-candidate,
995-fold, 99,500-unit benchmark completed in 4.235s, versus 16.179s for the
previous 5-candidate, 248,750-unit run. Ordinary SMA walk-forward at its
largest 250,000-unit grid (5 candidates, 995 folds) took 11.714s. The profiled
5-candidate composite run took 28.430s under cProfile; cumulative hotspots were
`simulate_coin` (17.965s), `canonical_csv_bytes` (6.900s), `compute_metrics`
(4.907s), time-series IC estimation (3.910s), and z-score calculation (3.811s).
The 10-symbol rotation benchmark completed in 8.179s. Web typecheck and the
focused 7-test contract suite passed. Backtest job timeout is 20s
(`JOB_TIMEOUT`); ARQ's worker timeout is 25s. The PR #68 CI loop remains
paused, and the UI is visually unverified.

**2026-12-08 — Alpha roadmap A3 composite score.** Implemented ADR 024's
single-coin and cross-sectional composite scoring, fold-local IC weighting,
walk-forward reporting, worker integration, and bot research-link refusal.
Added the EN/VI/ZH forms, strict BFF contracts, component and fold report UI,
OpenAPI, and roadmap/API docs. The focused backend suite passed (92, 1 skipped),
the isolated Compose worker/API integration passed (1), web typecheck and 16
contract tests passed, and the production build passed. Benchmarks: rotation
composite on 10 symbols × 10,000 bars × 6 components at R=1 in 4.039s; largest
single-coin grid (20 values, 10 folds, 900 train bars; 180,000 budget units) in
6.294s. The UI is visually unverified; no live/order/production path was used.

**2026-12-08 — Offline report assumptions.** The standalone backtest HTML
report now discloses slippage (including the optimistic zero-slippage caveat),
fee rounding, next-open execution, no forced liquidation and any unrealized
final position. Summary/CSV output contracts and golden files remain unchanged.
All 163 tests and Ruff 0.8.6 passed; `make demo` rendered
`/home/ubuntu/pilot_check/out/report.html`; `git diff --check` passed. Push
remains.

**2026-12-08 — A2 review follow-ups.** Rotation rebalances reuse pre-trade
drift, walk-forward decisions use the test window containing the decision bar,
and periods without train feature history fail early. Reports now distinguish
rebalance fills from decision bars while accepting older results without the
optional decision count. Rotation walk-forward validation uses searched
periods, and the UI localizes validation, decision and direction-aware filter
labels. The focused backend suite passed (16), web typecheck passed and the
rotation contract suite passed (10); OpenAPI was regenerated and diff checking
passed. The PR #66 CI loop remains paused, and the UI is visually unverified.

**2026-12-08 — Alpha roadmap A2 rotation.** Implemented ADR 023's candle-only
cross-sectional rotation engine, bounded walk-forward search, backtest worker
integration, result reports and bot research-link refusal. Added the localized
Backtests form/report and strict BFF contract, regenerated OpenAPI, and updated
API/roadmap docs. The review fix confirms explicit nulls are valid for
exclusive strategy fields; backend and BFF reject only non-null values,
preserving normal request serialization. A round-trip schema test covers
worker revalidation. Backend coverage passed across 86
tests plus the targeted worker integration retry; web typecheck/build passed
and 204 tests passed. Plain 10-symbol × 10,000-bar R=1 benchmark: 1.996s;
largest tested walk-forward budget (996,000): 5.126s. UI is visually
unverified. No CI checks are in scope for this handoff.

**2026-12-08 — Alpha A1 follow-up.** Hardened study t-statistics against
near-zero subsample variance, made volatility exactly zero for constant-return
windows, and made volume-ratio null for zero-volume windows. Cross-sectional
spread now allocates boundary ties equally per ADR 022, and the report uses a
full-width row below the form/list grid with an internally scrolling table.
Fixed the CI Ruff findings by explicitly re-exporting `JOB_TIMEOUT` and
removing the unused `StudyRequest` import. Verification passed: 55 backend
feature/study tests, targeted Ruff, web typecheck, and 198 web tests; the
10×10,000×8×4 benchmark completed in 8.548s. The UI remains visually
unverified, and CI was not monitored after push per scope.

**2026-12-08 — Alpha roadmap A1 signal research.** Implemented the candle-only
OHLCV feature library, pure ADR 022 study/statistics engine, bounded request
schema, owner-scoped queued studies API and worker, migration `0029`, and the
Signal Research dashboard with EN/VI/ZH text. The new path reads Binance Spot
candles only and does not feed strategies, bots, orders, live execution, or the
collector. The focused backend suite passed (66 tests), web typecheck and build
passed, 198 web tests passed, and the 10×10,000×8×4 benchmark completed in
8.791s. The UI was not visually verified.

**2026-12-08 — One-minute paper bots.** Bot requests and paper strategy
evaluation now support `1m` candles, including the persisted database interval
constraint; backtests remain limited to `15m`, `1h`, `4h` and `1d`. Exchange/live
bots still require matching walk-forward research, which has no 1m interval,
so the existing research gate blocks them. The one-minute stale threshold
remains unchanged at 120 seconds after candle close.
The worker schedules at second 5, and normal evaluation is expected roughly
5–15 seconds after close if sync completes promptly. Actual collector latency
was not measured; all requests reaching their 10-second timeout could
theoretically take about 120 seconds across the configured concurrency, plus
the 5-second schedule offset.

**2026-12-07 — Research-backed live bots.** The live venue now accepts
walk-forward-supported strategies under ADR 017's fixed 10 USDT entry and
50 USDT total capital cap. Create and start still require matching approved
research and password confirmation; `consensus` is schema-allowed but remains
blocked by `research_required`. Non-consensus positions without
`state.entry_price` count as full 10 USDT entries. Backend tests use a fake
exchange; production was not changed. Exchange/live non-consensus SELL signals
now persist as exit intent until the bot is flat, retrying after rejected,
expired or partial fills; filled-sale dust below exchange lot/notional
minimums is booked flat, including consensus, while paper behavior is unchanged.

**2026-12-07 — Sandbox dashboards.** The training page uses sortable tables
with tick-rounded open-position prices, mark timestamps, unrealized PnL and
actual reconciled fills. The trading screen's Open Orders, Order History,
Trade History and Holdings tabs show paper and sandbox activity for the
selected chart pair; the existing all-symbol Exchange sandbox panel stays.
Chart-tab mirror history is restricted to the current sandbox binding; wallet
marks and training marks both come from the worker's sandbox snapshot.
The training universe excludes known pegged and tokenized assets from new
entries only. Additional base assets can be configured with
`QT_TRAINING_EXCLUDE_BASES`. No production changes in this branch.

**2026-12-06 — Sandbox training.** Added opt-in sandbox training jobs and
`/training` dashboard; see `docs/prd/testnet-training.md`. The shared
production sandbox key authenticated against Demo Trading, not Spot Testnet.
The owner will switch the environment and deploy; no production changes were made.
Training entries and exits respect the shared-key exchange halt. Remnants
below the sell lot/notional minimum at the best bid close as dust at zero
residual proceeds. Fills are booked without loading current symbol filters.

**2026-12-06 — Production env overrides.** The instance role cannot write
`quanttrading/prod`. The deploy script supports a root-owned mode-0600 override
file merged into `prod.env`. The production Demo switch is pending merge and
explicit follow-up; no host file or IAM policy was changed.

**2026-12-06 — Bot exit-cap fix.** `live.place_order` derives reduce-only
eligibility from the owned exchange/live bot row and booked position inside
the order transaction. Only a SELL no larger than that position skips
`risk_order_notional`; all other risk checks remain. Ruff passed and Compose
`test_live.py` passed (60) with the worker online and cron disabled. The worker
was restored to its default cron setting. Production is not touched.

**2026-12-06 — PR #58 review follow-up.** Compose passes `QT_API_DOCS` through
to FastAPI and the setting is documented in README and `.env.example`. The dev
lock is universal with hashes, includes the Windows `colorama` marker, and
pins PyYAML 6.0.3 for CPython 3.14 wheels. Both Python locks audit cleanly;
root pytest (161), Ruff, Linux Python 3.10/3.12 resolution, Windows Python
3.14 resolution, and Compose `test_compose.py` (9) passed. CI monitoring is
paused pending the next handoff.

**2026-12-06 — Step 6a security and UX hardening.**
Upgraded the vulnerable Python locks with uv-generated hashes; disabled
FastAPI docs routes unless `QT_API_DOCS=1`; added route-wide CSP and a browser
assertion; required authenticated Redis in Compose and deploy rendering; and
removed exchange/integration credentials from the collector environment.
Localized no-source Knowledge responses, initial candle backfill feedback,
Buy-only daily-loss warnings, and paper-mode copy. Backend/dev pip-audit found
no known vulnerabilities; root pytest passed (161), Ruff passed, web
typecheck/Vitest/build passed (189 tests), deploy tests passed, Compose
`test_compose.py` passed (7), and E2E passed (1). A broad Compose backend run
was interrupted after 258 passes at 590 seconds; no failures had appeared.
OpenAPI was regenerated with Python 3.12. Root `requirements.txt` is absent,
so `requirements-dev.txt` was audited instead.

**2026-12-06 — PR #57 review follow-up.**
Consensus bots share the 26-bar warmup with backtests and skip a short post-gap
window after advancing `last_candle_open_ts`, without clearing stopped state.
Bot-list approval now includes the linked run's `result.history`, so gapped
research appears as `research_data_gap`. Ruff and focused Compose regressions
passed (52 tests in `test_bots.py` and `test_walk_forward.py`; 2 targeted
`test_trading.py` tests). Open consensus positions still evaluate available
exit voters on short post-gap windows; only flat entry/stopped-clear decisions
skip below the warmup.

**2026-12-06 — Contiguous backtest, research and bot candle handling.**
Non-SYNTH ranged/portfolio backtests reject missing intervals with `data_gap`;
research approval rejects recorded gaps, and bots calculate signals only on
the newest contiguous segment of their 500 closed candles. The web localizes
both backtest and research gap errors. Added seeded rolling-window parity
coverage for all five supported strategies and clarified weak walk-forward
copy when in-sample Sharpe is nonpositive. No parity mismatches were found.
Ruff passed; the selected Compose tests passed after correcting one missing
test import, and the bot gap regression passed after adding cleanup for market
series state; web Vitest (12), typecheck and build passed.

**2026-12-06 — CI and exchange-panel browser checks.** GitHub Actions runs
the core pytest suite, Ruff, web typecheck/tests/build, Compose backend tests,
and a Chromium Playwright flow in paper mode. Compose test environments set
`QT_DISABLE_WORKER_CRON=1`; the worker remains online for queued backtests and
explicit reaping while market sync, backfill, paper matching and reports are
not scheduled. Compose coin, portfolio and walk-forward tests wait for queued
backtests to finish in the real worker and isolate/restore their candle rows.
Local verification passed: root pytest, Ruff `E9`/`F`, web tests/typecheck/build,
three consecutive Compose backend runs (338 passed each), and the exchange
panel E2E (1 passed). PR #56's first snapshot had core/lint/web green with
backend/e2e/Devin Review pending. Review fixes raise only the disposable
Compose login limit to its bounded maximum and guard candle restoration with
the seed transaction's commit state; focused backend tests and Ruff pass.

**2026-12-06 — Live order safety.** Manual requests accept an optional
`client_request_id` and reuse/conflict checks are enforced in `backend/live.py`.
Submission rechecks halts and cancels an active exchange order immediately;
global paper halt skips resting-order matching. Password confirmation is
required for live-risk increases, live/global resume, and live bot create/start.
Only fake adapters are used in tests; production was not touched.

**2026-12-04 — Telegram alerts and daily PnL report.** The worker's
`telegram.tick` (every minute) sends bot orders/refusals and paper, live-user,
and system halts from the audit log after a five-minute settle delay. Live user
and global halt audit rows are emitted only when the halt state changes. Once
per UTC day after 00:05 it reports the
previous day's PnL from opening equity snapshots (`telegram_state`, migration
`0025`), suppressing live PnL when a credentials audit follows the previous
live snapshot.
Read-only; off until `QT_TELEGRAM_BOT_TOKEN` and `QT_TELEGRAM_CHAT_ID` are in
the `quanttrading/prod` secret. Messages are Vietnamese.

**2026-12-04 — Breakout and momentum strategies.** `breakout` (close above
the highest close of the last `period` bars; out below the lowest of the last
`exit_period`) and `momentum` (close `entry_pct` above the close `period` bars
ago; out once it is `exit_pct` below it) run through the shared
`strategies.indicators`/`decide`, so coin and portfolio backtests, walk-forward
and bots take them (migration `0024`). Not consensus members; live use still
requires approved walk-forward research (ADR 017). Next: Telegram daily PnL
report and alerts.

**2026-12-06 — Quant roadmap, phase Q6: research approval gate.** Exchange/live
bots require a matching linked run at create and start, with a good verdict,
four folds, ten out-of-sample fills, realistic fees/slippage, and a run and
last fold no older than 30 days. `research` exposes approval and rejection
reason; paper bots remain unblocked by approval. Consensus has no walk-forward,
so consensus exchange/live bots are refused with `research_required`.

**2026-12-04 — Mainnet warning text.** The exchange panel's real-money warning
names the manual 20 USDT cap and live-bot limits (10 USDT per entry,
50 USDT total) instead of saying bots cannot trade.

**2026-12-04 — Beginner user guide (Vietnamese).** [docs/user-guide/huong-dan-nguoi-moi.md](../docs/user-guide/huong-dan-nguoi-moi.md) walks the dashboard top to bottom (login, Trade desk, tabs, bots incl. consensus and the live 10/50 USDT caps, paper risk, exchange panel, stream health, Backtest with walk-forward and robustness, Knowledge) with annotated screenshots in `docs/user-guide/assets/`. Screens are from local Compose in paper mode; the production exchange shot is read-only with balances, orders and the key hint blurred. The real-money panel warning describes live-bot research eligibility and caps. Docs only, no code change.

**2026-12-03 — Quant roadmap, phase Q5: portfolio backtest.** A coin backtest
takes an optional `portfolio` (symbols, `equal` or `inverse_volatility`
weighting, `rebalance_bars`) and runs `backend/portfolio.py:
simulate_portfolio` (ADR 019): one strategy, several coins, one cash balance,
shared bars only. The result adds per-coin rows and a correlation matrix. One
symbol equals `simulate_coin`. Next: Q6, research-to-bot gate.

**2026-12-03 — Quant roadmap, phase Q4: volatility-targeted sizing.** Coin
backtests and bots take an optional `risk_pct`; both size an entry with
`backend/sizing.py: entry_budget` (ADR 018), which cuts the budget so one
14-bar ATR move costs that percent of it. Without it sizing is unchanged.
Migration `0022` adds `paper_bots.risk_pct`. Next: Q5, portfolio backtest.

**2026-12-03 — Quant roadmap, phase Q3: statistical robustness.** Coin
backtest results carry `robustness` (`backend/robustness.py`, ADR 017): block
bootstrap range of Sharpe and return, trade-order Monte Carlo drawdown, and
the deflated Sharpe for the walk-forward grid size, all with a fixed seed.
The Backtests page shows them in a card with a verdict. Next: Q4,
volatility-targeted sizing.

**2026-12-03 — Consensus bot (ADR 016).** Strategy `consensus` sizes an entry
at 5/8/40% of free USDT by how many of the three strategies agree, sells
everything 20% below the entry (checked each minute on the 1m price), and
sells half when Bitcoin falls 2.5% in an hour. Migration `0020` adds
`paper_bots.state`. Paper and Demo only for this strategy; consensus remains
blocked on live by `research_required` because it has no walk-forward run. The
later ADR 017 amendment permits other walk-forward-supported strategies.

**2026-12-03 — Quant roadmap, phase Q2: deep history.** The worker cron
`backfill_history` pages older Binance candles into `candles` and re-requests
holes (`backend/history.py`, ADR 015); progress is the table itself. Coin
backtests take `start_time`/`end_time` (up to 10000 bars) and results carry
`history` coverage; `GET /candles/coverage` reports what is stored. The
Backtests form has a date-range option. Next: Q3, statistical tests.

**2026-12-03 — Quant roadmap, phase Q1: walk-forward.** [docs/roadmap-quant.md](../docs/roadmap-quant.md)
plans six phases (walk-forward, deep history, statistical tests, risk-based
sizing, portfolio backtest, research-to-bot gate). Q1 is in: a coin backtest
with `walk_forward` searches a parameter grid on each train window and
reports one run over the test windows only (`backend/walk_forward.py`,
ADR 014). `simulate_coin` takes `start` and `decide_at`;
`strategies.indicators`/`decide` give the same decisions as `signal` from a
precomputed series. The Backtests form has a walk-forward option and a report
card. Next: Q2, paged history backfill and date-range backtests.

**2026-12-03 — MA-deviation strategy and chart analysis.** `ma_deviation`
(`backend/strategies.py`) buys when the close is `entry_pct` or more below the
`period`-bar average but still above `stop_pct`, and sells at `exit_pct` below
the average or at the stop. Coin backtests and paper bots accept it (migration
`0019` widens `ck_paper_bots_strategy`). `web/src/lib/ma-deviation.ts` mirrors
the rule for `MarketCandleChart`, which draws the entry and stop bands, the
trend of the average and entry/target/stop markers on closed candles. The
markers are the rule applied to past candles, not a forecast, and the chart
places no orders. Live use requires approved walk-forward research under
ADR 017.

**2026-12-02 — User-data stream.** The worker runs `backend/user_stream.py`
as a background task in sandbox mode: one WebSocket API connection per
sandbox (`ws-api.testnet.binance.vision`, `demo-ws-api.binance.com`),
subscribed with an HMAC signature. `executionReport` events update
`live_orders` and insert `live_fills`; reconciliation remains the repair
path and the only source of breaks. Not yet run against a real sandbox.

**2026-12-02 — Exchange sandbox panel.** The Trade view has an `ExchangePanel`
(`web/src/components/exchange-panel.tsx`) over new BFF routes `/api/live/*`
and `/api/ops/trading-halt|resume`: sandbox orders, balances, risk limits
with password confirmation, user and global kill switches, reconciliation
breaks. `LiveStatus` now reports `sandbox`. Demo Trading was exercised from
production: resting LIMIT + cancel, MARKET buy/sell, a partial fill completed
by reconciliation, and an exchange rejection (`-1013` → `exchange_-1013`).
Next: opt-in exchange bots, user-data WebSocket, per-user credentials.

**Per-user exchange keys (2026-12-02).** `PUT`/`DELETE /api/v1/live/credentials`
store a user's own sandbox key in `exchange_credentials` (migration `0017`),
AES-256-GCM under `QT_CREDENTIALS_KEY`, bound to (username, sandbox, column).
`credentials.Accounts` resolves the user's adapter and falls back to the
environment key only when the user has no row. Reconciliation, halts, bots and
the user-data stream run per account; a user's key failing halts that user
only. Verified on Demo Trading from production. Review fixes (2026-12-03,
migration `0018`): the row stores the exchange `uid` as `account_id`; a key of
the same account may replace the stored one with orders open; any other change
needs no open orders and no running or holding exchange bot; `place_order`
refuses an adapter older than the stored row (`credentials_changed`);
`exchange_halt` applies to users on the shared key only.

**2026-12-02 — Dashboard i18n.** UI strings live in
`web/src/lib/i18n/messages/{en,vi,zh}.ts`; components read them with
`useI18n()` from `locale-provider.tsx`. New UI text needs a key in all three
files (`web/tests/i18n.test.ts` enforces parity). Locale is the `qt_locale`
cookie.
A new server or BFF error text needs an entry in
`web/src/lib/i18n/server-errors.ts` (`tError`), a new exchange code a
`live.err.<code>` key (`liveMessage`). Format dates with
`formatDateTime`/`formatTime(value, locale)`; numbers stay dot-decimal.

**2026-12-02 — Binance Demo Trading.** `QT_BINANCE_SANDBOX=demo` points the
adapter at `demo-api.binance.com` (test funds); default stays the Spot
testnet. The owner's production keys are Demo Trading keys. Mainnet hosts
are still refused.
Switching sandbox takes effect only once no mirrored exchange order is open (`trading_controls.sandbox`, `sandbox_switch_pending`).

**2026-12-02 — Exchange-only halt.** Five adapter failures set
`trading_controls.exchange_halt` (migration `0014`) instead of the global
halt, so a Binance testnet outage no longer refuses paper orders.
`/ops/trading-resume` lifts both. Production runs `paper` until the testnet
answers again; keys are still unverified against it.

**2026-12-02 — Testnet keys in the AWS recipe.** `deploy/deploy-aws.sh`
passes `QT_EXCHANGE_MODE` and the two `QT_BINANCE_TESTNET_*` keys from the
`quanttrading/prod` secret to the env file. Still unverified against the
real testnet; the EC2 region must be one Binance serves.

**2026-12-02 — Phase 4 testnet orders (Sixth PR).** On
`devin/1796154074-testnet-adapter`, `backend/exchange.py` signs Binance Spot
testnet REST calls and `backend/live.py` holds the risk gate, kill switches,
reconciliation and audit log (migration `0013_live_trading`, ADR 012).
`QT_EXCHANGE_MODE` defaults to `paper`; `live` fails at startup. The global
halt also blocks paper orders. Tests use a fake exchange because the dev VM
gets HTTP 451 from `testnet.binance.vision`; nothing ran against the real
testnet. Next: owner runs it against the testnet from an eligible host;
mainnet needs separate approval.

**2026-12-02 — Phase 2 review fixes.** On `devin/1796153522-review-fixes`:
the `0011_paper_fills` downgrade unlocks partial-fill reservations, resting
BUY fills waive per-fill fee rounding dust (`ROUNDING_DUST`), and bot BUY
orders are sized by walking the asks (`trading.buy_quantity_for`). Next: Phase 4 on Binance testnet only
(owner approved testnet; live orders still need separate approval).

**2026-12-02 — Phase 3 stream bots (Fifth PR).** On
`devin/1796148218-stream-bots`, bots write `paper_bot_intents` (migration
`0012_paper_bot_intents`) in `bots.decide` and place orders in
`bots.execute_intents`; the minute tick and the `paper-bots` stream group
(`QT_BOTS_SOURCE=stream`, run by the collector) share both. `GET
/api/v1/events` + BFF `/api/events` send SSE refresh hints. ADR 011 lists the
differences from the roadmap. Next: Phase 4 needs separate owner approval;
nothing in it has been started.

**2026-12-02 — Phase 2 realistic matching (Fourth PR).** On
`devin/1796146803-matching-parity`, paper orders fill against the public
depth snapshot through the shared `quanttrading/execution.py` model: taker
book walks, maker fills for resting orders, a 25% per-level participation
cap, partial fills recorded in `paper_trade_fills` (migration
`0011_paper_fills`). The offline engine gained opt-in slippage, `reject`
mode and `metrics.json` with Sortino; default golden outputs are unchanged.
Tests that place paper orders must seed the Redis depth key
(`qt:mkt:depth:<SYMBOL>`). Next: Phase 3 (Fifth PR) stream-driven bots.
Still public data and virtual balances only.

**2026-12-02 — Live roadmap (planning only).** On
`devin/1796142651-roadmap-live` from `main` at `8c57a77`, added
[docs/roadmap-live.md](../docs/roadmap-live.md) and linked it from
architecture and README. Next step: Phase 1 (Third PR) persistent Binance
market streams, then Phase 2 matching/backtest parity; Phases 3–4 follow, and
Phase 4 live trading needs separate owner approval. No code changed.

**2026-11-30 — Binance Spot coin backtests and metrics.** On
`devin/1796059927-coin-backtest-metrics` from `main` at `4624cc4`, the
dashboard supports closed public Binance Spot candles with shared SMA/RSI
signals, next-open paper simulation, fractional units, and additive metrics.
The canonical SYNTH engine and synthetic semantics are unchanged. Compose
backend/golden tests passed (177 plus 6 worker-backed Compose tests); web
typecheck, 87 Vitest tests, and build passed. OpenAPI was generated with
Compose Python 3.12. The authenticated BTCUSDT 1h SMA Cross run succeeded;
the 1440-wide full-page screenshot is
`/home/ubuntu/qt-coin-backtest-screenshots/binance-btcusdt-1h-sma-cross.png`.
Public candles only; no exchange credentials or live/testnet execution.

**2026-12-01 — Paper trading risk controls.** On
`devin/1796053347-paper-risk-controls` from `main` at `e038a1d`, adding
per-admin notional, position and daily-loss limits; UTC day-start equity
snapshots; halt/resume that cancels and releases open paper orders; FastAPI
and authenticated BFF endpoints; and a Risk tab in the Binance-style Trade
view. The product boundary remains virtual balances, public Binance prices,
no exchange keys and no live/testnet orders. Verification passed: 29 targeted
Compose trading tests, 80 web tests, typecheck/build, migration upgrade and
downgrade, and an authenticated Risk BFF request. OpenAPI is regenerated; the
full-page Risk screenshot is `/home/ubuntu/qt-risk-screenshots/trade-risk-1440x900.png`.
The branch is ready for commit and push; no PR or deployment.

**2026-12-01 — Binance Spot-style paper-trading UI and market data.** Baseline:
`main` at `0001e428`; working branch:
`devin/1796048454-binance-style-trade-ui`. The owner-approved boundary is public
Binance Spot data with virtual-money paper execution only: no exchange keys,
signed/private endpoints, live/testnet orders, billing, or AWS deployment.
Dashboard backtests support `SYNTH` and historical Binance Spot candles.
The canonical offline engine and fixture remain unchanged; coin simulations
use the shared SMA/RSI signals and closed-candle market data. Market-data sync
is worker-side, and manual paper orders use tables separate from replay.

Implemented six candle intervals, latest-1m paper pricing and equity, cached
public depth/trades/ticker APIs, STOP_LIMIT orders, authenticated same-origin
BFF routes, and a responsive Trade view with a client-side Backtest tab.
Background order feedback is isolated from refresh errors. API/UI contracts,
OpenAPI, tests, ADR, PRD, and session memory are updated. Web and Compose
verification and live public-data smoke checks have been run. Full-page
screenshots are stored at `/home/ubuntu/qt-binance-screenshots/`.

**2026-11-30 — design system.** [DESIGN.md](../DESIGN.md) is the UI authority;
read it before any `web/` UI change. PR #11 introduced IBM Plex Sans/Mono and
the `text-meta`/`text-figure` tokens. The owner's newer explicit direction is a
Binance Spot-style trading terminal: white panels, black bars, yellow accent,
and Binance green/red status colours. This branch merges `main` at `8efd6ba`;
DESIGN.md is updated to v1.2.0 to match that direction.

**PR #13 review fixes (2026-12-01).** On top of merge commit `87b491d`,
corrected Binance trade recency/order, balance-safe slider precision, fill-to-
candle mapping, market quote consistency with 1m paper equity, and best-first
ask depth accumulation. API documentation now describes newest-first trades
and 1m market quotes with a 15m fallback. Web and targeted Compose verification
passed; OpenAPI was unchanged because no response schema changed.

Follow-up Devin Review fix: 100% Sell slider selection now preserves the
available-balance decimal string, and partial Sell flooring tolerates binary
floating-point dust. The Buy overshoot guard is unchanged. Web typecheck and
Vitest pass with 77 tests across 15 files.

**Paper strategy bots (2026-12-02).** Implemented server-side SMA-cross and
Wilder-RSI bots on `devin/1796055941-paper-strategy-bots`, including migration
`0008_paper_bots`, independent candle-driven execution, shared risk-gated
paper order placement, owner-scoped API/BFF routes, and the Trade Bots tab.
Compose tests passed (49); web typecheck/build and 84 Vitest tests passed;
migration downgrade to `0007_paper_risk` and re-upgrade passed; authenticated
BFF create/list/stop/delete smoke passed. The 1440×900 screenshot is
`/home/ubuntu/qt-bots-screenshots/trade-bots-1440x900.png`. Public market data
and virtual execution only; no exchange credentials or live/testnet orders.

**Knowledge RAG (2026-12-02).** The current branch
`devin/1796138119-knowledge-rag` adds an authenticated public-source library,
Firecrawl ingestion, pgvector/Vertex retrieval, and cited Gemini answers. The
LLM is advisory only and has no path to paper orders, bots, or risk settings.
Credentials are optional. Compose/backend and deployment checks passed; web
typecheck, 91 Vitest tests and build passed. The unconfigured 1440×900
full-page screenshot is `/home/ubuntu/qt-knowledge-screenshots/knowledge-unconfigured.png`.

**Knowledge RAG review follow-ups (2026-12-01).** On
`devin/1796138119-knowledge-rag`, committed six review fixes separately:
embedding batches of 16; model-aware source vectors and retrieval; generation-
guarded ingestion and queued weekly recrawls; a 60-second ask BFF timeout;
six-day recrawl cutoff; and root-path normalization for bare-domain URLs.
Compose migration downgrade/upgrade and `test_knowledge.py` passed (21 tests);
web typecheck/build passed and the targeted timeout Vitest files passed (3
tests). Credentials remain optional; the LLM remains advisory-only.

**Phase 1 market streams (2026-12-02).** On `devin/1796143389-market-streams`,
added `backend/collector.py` (one combined Binance WebSocket, `k.x` close
flag, per-series cursor, REST gap backfill, `gap` state), `backend/streams.py`
(per-source relay, `candle-monitor` group, MINID retention that keeps pending
entries, outbox pruning, stream-health percentiles), migration
`0010_market_streams`, `GET /api/v1/ops/stream-health` with a BFF route and
status panel. The collector is opt-in (`COMPOSE_PROFILES=stream`); REST
polling stays the default until `QT_MARKET_SOURCE=stream`. Still paper-only:
no keys, signed endpoints or orders. Next is Phase 2 (Fourth PR).

**Exchange sandbox bots (2026-12-02).** `paper_bots.venue = exchange` routes a
bot's intents to `live.place_order` (order ID = intent ID, `live_orders.bot_id`,
migration `0016`). Executed only by the worker minute tick, which owns the
exchange client. Not yet run against the real sandbox. Next: user-data
WebSocket, per-user encrypted credentials; mainnet stays out of scope.

**Mainnet manual orders (2026-12-03, ADR 013).** `QT_EXCHANGE_MODE=live` now
starts only with `QT_LIVE_TRADING=real-money`, uses `QT_BINANCE_LIVE_API_*`
and the environment name `mainnet`. The original manual-order path has a fixed
20 USDT cap (`live_order_cap`) and resets `live_enabled` for everyone on a
switch into or out of mainnet; ADR 017 later adds capped, research-approved
live bots.

**Mainnet live bots (2026-12-03, ADR 017; amended 2026-12-07).**
`paper_bots.venue = live` (migration `0021`) allows strategies with approved
walk-forward research: 10 USDT per entry sized at the top of the price band,
50 USDT across a user's live bots (`live_bot_capital`), enforced in
`place_order`. Non-consensus positions without an entry price count as a full
10 USDT. A guard half sale under the minimum notional sells the whole
position. Fake-exchange tests only; no real-money bot was created or run.

Dashboard Binance backtests default slippage to 5 bps. An exchange/live bot with expired or rejected research can be restarted by linking a fresh matching walk-forward run at start.

**Q7-A rotation freeze separation (2026-12-20, ADR 037).**
`freeze_rotation_lab` freezes multi-symbol rotation parameters from only the
pre-holdout prefix and emits a deterministic fingerprint-bound artifact with the
fold clock and per-fold rebalance phase. `evaluate_rotation_holdout` verifies the
artifact and prefix before running exactly one frozen tuple once. The quant
upgrade runner now has `freeze` and authorization-gated `evaluate` stages;
R2b-60 is a separate comparator on the same clock. Manifest provenance can bind
fingerprint v2, policy version and freeze hashes as typed verified fields. H1
remains locked and no real batch, bot, order or deployment occurred.

**Rotation runtime delta/risk fidelity (2026-12-20, ADR 038).**
Rotation paper/testnet bots now use `order_notional_usdt` as a fixed total
rotation budget and compare actual position notional with target notional,
emitting increase, trim, entry and exit intents. Migration `0035` persists
intent target notional and policy version; execution recalculates quantity at
submit time for partial-fill/restart correctness. Runtime mean-variance uses the
shared allocator and configured VaR/CVaR/stress gates fail closed reduce-only at
rebalance, mid-period monitoring and pre-submit projection. Typed manifest
provenance binds data/policy/freeze/frozen-parameter hashes where present.
Monitor spot parity now uses a fixed-budget runtime shadow conditional on placed
intents, separate from compounding research performance. API state labels these
diagnostics `operational_observation`; live rotation remains refused, composite
factor rotation is still outside runtime scope, H1 remains locked, and no real
batch, live bot/order or deployment occurred.

Deploy plan for ADR 041 ops alerts prepared in `docs/deploy-ops-alerts.md` (pre/post checklists, stream
collector in parallel with REST/cron, Telegram wiring proposal without new secrets). Nothing deployed;
production deploy, stream and Telegram remain separate Lam decisions. Ops alerts are not yet forwarded
to Telegram (needs a small code PR: `ops_alerts.changed_at` + `telegram.alerts()`).

Per-bot paper capital (ADR 042, migration `0038`): `paper_bots.capital_usdt` backfilled from
`order_notional_usdt`; read-only `GET /api/v1/paper/bots/capital` reports each bot's equity and return
on its own capital with `capital_exceeded`, `hedge_journal_gap`, `unmarked_symbols` and unattributed
account P&L. Shared balance, pre-trade checks, hedge cap and running orders unchanged.

Q10-A proposal (`research/q10-2026-12/`): dollar-neutral long/short perps on the frozen Q8-B composite,
3 trials N=111–113, comparator R2b-60 and gates unchanged. Proposed only: not in the ledger, not
measured; needs Lam's approval, a long/short simulator PR and a perp kline snapshot first. N stays 110.

Backup evidence monitoring (2026-12-23): backup writes are now verifiable in code through
`qt:backup:heartbeat` only after encrypted S3 upload, while incomplete pg_dump output is
rejected using PostgreSQL's completion marker. Ops health alerts `backup.heartbeat` only
when `QT_BACKUP_S3_BUCKET` is configured; no backup/restore rehearsal or production deploy
has occurred.

Stream alert group fidelity (2026-12-23): ops health now distinguishes `candle-monitor`
from `paper-bots` lag. When bots use stream mode, `paper-bots` is the decision-critical
alerting group; a missing consumer group counts existing entries as undelivered. This is
code-only and does not enable the collector or stream bot source.

Ops alert escalation visibility (2026-12-23): a material kind/severity change on an already
open alert now updates `changed_at`, so Telegram consumers can observe collector telemetry
escalating to critical data loss. SSE snapshots also key off `changed_at`; before that fix,
escalating an already open alert could remain invisible to the dashboard event stream.
Detail-only refreshes still do not create transitions. This is code-only and does not change
production or trading behavior.

Backup restore rehearsal (2026-12-23): backend CI now validates the plain SQL logical dump
by restoring it into a uniquely named scratch TimescaleDB database with
`timescaledb_pre_restore()`/`post_restore()`, a sentinel hypertable row, migration revision
and catalog checks. This proves the logical format/procedure in CI only; it is not evidence
that a production S3 object or replacement host has been restored.

Exact stream recovery evidence (2026-12-23): migration `0041` adds nullable
`candle_outbox.stream_message_id`. Exchange and synthetic relays store the Redis Stream id of
the latest publication; the slow sweep now republishes only when that entry is missing or the
active consumer-group cursor passed it without a pending delivery. Slow unread/pending work no
longer duplicates merely because it is old. Rows published before migration have NULL ids and
use only empty-stream/unknown-lag evidence; partial loss of those legacy rows can still require
operator recovery. This is code-only and does not enable the collector or stream bot source.

Stream retention group safety (2026-12-23): trimming now receives the collector's active
consumer groups and stops entirely while any expected group is missing. Because groups are
recreated at `0-0`, entries trimmed before such a group exists would be manufactured Redis
loss. This is code-only and does not enable the collector or stream bot source.

Stream dead-letter alerting (2026-12-23): ops health now counts dead letters per active
consumer group. Monitor dead letters remain telemetry warnings; `paper-bots` dead letters are
process-critical when bots consume the stream because those events were permanently skipped.
The alert stays open while the dead-letter rows remain, so remediation is explicit rather than
silent. This is code-only and does not enable the collector or stream bot source.

Stream dead-letter detail visibility (2026-12-23): stream health now returns the newest 20
dead-letter rows with consumer group, Redis message id, nullable candle event id, error code,
delivery count and recording time. The dashboard renders those rows under the aggregate count,
so an operator can inspect the evidence before deciding how to remediate a permanent skip.
This is read-only and does not requeue, delete or alter dead letters.

Fresh pre-trade exposure marks (2026-12-23): exchange-order risk valuation now ignores zero
balances and requires every positive tracked holding and open market-buy remnant to have a positive 1m close
no older than five minutes before a buy. A missing or stale mark refuses the buy with `price_unavailable`
rather than understating position, total-exposure or daily-loss checks, and the incomplete
valuation is not written as the day baseline. Sells still stop after the balance check so Spot
inventory can be reduced during incomplete market data. This is a code-only guardrail change;
it does not enable testnet/live orders.

Reconciliation fill-sync failure accounting (2026-12-23): if reading trades during fill sync
fails, that failure now remains an adapter failure for the whole reconciliation pass. The final
unknown-order bookkeeping no longer resets the consecutive-failure counter merely because the
earlier open-order read succeeded, and `reconciled_at` is not updated for an incomplete pass.
This lets repeated fill-read failures reach the automatic exchange halt. Code-only; no trading
mode or production change.

Multi-account reconciliation freshness (2026-12-23): `reconciled_at` is now updated once by
`live.reconcile` only after every known exchange account completes its account-level pass. A
healthy shared account no longer makes the mirror look fresh while a user's own key has a
fill-sync/order-state failure or a stored key cannot be decrypted. Per-account failure counters
still reset independently after that account succeeds. Code-only; no production or trading-mode
change.

Rotation risk close-history freshness (2026-12-23): the runtime risk overlay now requires the
full contiguous close-return window of every configured symbol to end at the exact required
bar. Rebalance and mid-period checks use the decision candle; pre-submit BUY checks compute the
newest candle that should already be closed at execution time. Uniformly old but internally
aligned history is now `missing_close_history` and reduce-only rather than a valid snapshot.
The runtime monitor shadow passes the same timestamp so parity replays runtime behavior.

Bot intervention audit trail (2026-12-23): successful paper-bot create, start, stop,
research relink and delete mutations now append owner-scoped `paper.bot.*` audit rows in the
same transaction. Rows carry actor, timestamp, action-derived operator reason, before/after
status, research links and runtime-configuration fingerprints using the ADR 039 canonical
payload keys. The fingerprint preserves the API decimal representation rather than normalizing
trailing zeros. These rows support forward-validation evidence splitting/invalidation; they do
not authorize mutating registered bots. Code-only; no production mutation.

Paper halt/resume intervention audit (2026-12-23): paper halt rows now carry before/after halt
state and cancellation count; an actual halt→resume transition appends `paper.resume` with the
same intervention guidance. Repeated resume while already active is a no-op and does not fabricate
an intervention. Telegram halt wording is unchanged because the audit field is `operator_reason`,
not the `reason` field used for operator-supplied halt causes. Code-only; no production mutation.

Paper risk-limit intervention audit (2026-12-23): effective changes to any paper risk limit now
append `paper.risk.update` with only the changed before/after fields. Unchanged updates do not
fabricate interventions. This closes the ADR 039 gap in which only hedge-cap changes were audited
while order-notional, position and daily-loss changes could alter evidence behavior without an
intervention row. Code-only; no production mutation.

Exchange-cancel audit/count precision (2026-12-23): live cancellation handling now distinguishes a
cancellation confirmed by the current request from an order the exchange reports as already terminal
or never submitted. Only the confirmed cancellation writes `order.cancel` and counts in halt
`cancelled_orders`; already-settled orders are neither counted as cancellations nor as failed
cancels. A cancel whose outcome or remaining exchange-active state is unresolved still fails closed
as unavailable; an acknowledged mirrored order missing from the exchange is unresolved rather than
being mislabeled never-submitted. Runtime order placement, production deployment, collector,
live-trading and bot-source behavior are unchanged.
