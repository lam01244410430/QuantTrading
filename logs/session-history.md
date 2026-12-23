# Session history

## 2026-12-23 — Devin

Implemented restart cancellation attribution on `devin/1798032679-restart-intent-detail`. Start,
restart and relink lifecycle control previously cancelled pending intents with detail
`bot_stopped`, misattributing restart interventions as stops in downstream evidence. Lifecycle
cancellation now uses `bot_restarted` for start/restart/relink and keeps `bot_stopped` only for
stop. Runtime order behavior, production deployment, collector, live-trading and bot-source
behavior are unchanged.

Verification: Ruff passed for the changed backend files; root offline pytest passed 163 tests;
focused Compose regressions passed 3 tests, and the full Compose `test_trading.py` plus
`test_rotation_bots.py` run passed 127 tests. ADR 039, the API contract and repository memory were
updated in the same change.

## 2026-12-23 — Devin

Implemented repeated bot-stop no-op precision on `devin/1798031718-repeat-stop-noop`. Repeating
`POST /paper/bots/{id}/stop` while already stopped previously rewrote the bot row timestamp even
when it neither cancelled residual pending intents nor settled an open hedge, and the audit trail
did not distinguish those real residual effects. Repeated stops now leave the bot row untouched
when ineffective; effective repetitions write `paper.bot.stop` with cancellation/settlement detail.
Runtime order behavior, production deployment, collector, live-trading and bot-source behavior are
unchanged.

Verification: Ruff passed for the changed backend files; root offline pytest passed 163 tests;
focused Compose regressions passed 3 tests, and the full Compose `test_trading.py` plus
`test_rotation_bots.py` run passed 126 tests. ADR 039, the API contract and repository memory were
updated in the same change.

## 2026-12-23 — Devin

Implemented paper resume no-op precision on `devin/1798030734-paper-resume-noop`. Repeating
`POST /api/v1/paper/risk/resume` while not halted previously rewrote the risk-settings row
timestamp even though no intervention was recorded. Repeated resumes now leave the locked row
untouched; effective resumes still clear the halt and write one `paper.resume` audit row. Runtime
order behavior, production deployment, collector, live-trading and bot-source behavior are unchanged.

Verification: Ruff passed for the changed backend files; root offline pytest passed 163 tests; the
focused Compose regressions passed 2 tests, and the full Compose `backend/tests/test_trading.py`
suite passed 87 tests. The API contract and repository memory were updated in the same change.

## 2026-12-23 — Devin

Implemented live user-resume audit precision on `devin/1798029850-live-user-resume-noop`. Repeating
`POST /api/v1/live/risk/resume` while neither user halt nor stored-key adapter-failure state
remains is now a no-op rather than a fabricated `risk.resume` intervention. Effective resumes
still clear the user halt and failure count in one locked transaction and audit once; password
confirmation and open-reconciliation-break blocking are unchanged. No schema migration, production
deployment, collector start, live-trading or bot-source change.

Verification: Ruff passed for the changed backend files; root offline pytest passed 163 tests.
The Compose-backed regression was not run locally because the QuantTrading Compose stack is not
running on this VM; GitHub CI remains the full-suite gate. The API contract and repository memory
were updated in the same change.

## 2026-12-23 — Devin

Implemented stale-mark regression test isolation on
`devin/1798027712-stale-mark-test-isolation`. The risk-equity test previously inserted a stale DOGEUSDT one-minute candle into the shared Compose database. A reused
database could already contain that real series at the same minute, so the insert collided before
the test's cleanup could run. The regression now uses test-only QTSTALEUSDT data and removes that
series before and after the scenario, making repeated local runs idempotent without touching
production-like symbols. Runtime order behavior, production deployment, collector, live-trading
and bot-source behavior are unchanged.

Verification: Ruff passed for `backend/tests/test_trading.py`; root offline pytest passed 163 tests.
The Compose-backed regression was not run locally because the QuantTrading Compose stack is not
running on this VM; GitHub CI remains the full-suite gate. Repository memory was updated in the
same change.

## 2026-12-23 — Devin

Implemented global trading-resume audit precision on
`devin/1798027088-global-resume-noop`. Repeating `POST /ops/trading-resume` while neither global
halt, shared-key exchange halt nor adapter-failure state remains is now a no-op rather than a
fabricated `controls.global_resume` intervention. Effective resumes still clear all three states
and audit once under the locked control row; password confirmation and open-reconciliation-break
blocking are unchanged. No schema migration, production deployment, collector start, live-trading
or bot-source change.

Verification: Ruff passed for the changed backend files; root offline pytest passed 163 tests; the
full Compose `backend/tests/test_live.py` suite passed 81 tests. The API contract and repository
memory were updated in the same change.

## 2026-12-23 — Devin

Implemented fail-closed stored password-hash verification on
`devin/1798025783-auth-hash-failclosed`. Independent auth review found malformed persisted
`password_hash` values could make login raise a server error while splitting or hex-decoding the
stored field. Verification now treats non-string, wrongly shaped, non-hex or extra-field hashes as
invalid credentials before scrypt work; canonical salted hashes and valid login semantics are
unchanged. The same change corrects stale progress entries that still described the already merged
worker and collector healthcheck PRs as merely in review. No schema migration, production
deployment, collector start, live-trading or bot-source change.

Verification: focused backend unit regressions passed 12 tests; root offline pytest passed 163
tests; Ruff passed for `backend/auth.py` and `backend/tests/test_unit.py`. The full-backend Compose
suite was not run locally before PR creation; GitHub CI remains the full-suite gate.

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

## 2026-12-01 — Devin

Implemented the Binance Spot-style paper-trading view on
`devin/1796048454-binance-style-trade-ui` from the merged `0001e42` baseline.
Added `1m/15m/1h/4h/1d/1w` public candle sync and charting, 1m paper execution
and equity pricing, STOP_LIMIT orders, cached public depth/trades/ticker APIs,
same-origin authenticated BFF routes, and the three-column Trade UI with
separate order feedback. Backtests remain SYNTH-only. Updated OpenAPI, API and
architecture contracts, database documentation, PRD, design system, ADR 005,
and repository memory. No exchange keys/private APIs, real or testnet orders,
AWS deployment, or PR creation.

Verification: web typecheck and build passed; Vitest passed 64 tests across 9
files. The full Compose backend suite passed 65 tests with one Starlette
deprecation warning while market sync was disabled. With sync enabled, the
worker ingested all six BTCUSDT intervals (486–509 candles each, as returned
by the API); authenticated BFF depth (20 levels), trades (30), and ticker
returned live data. Captured full-page screenshots with a 1440×900 viewport:
`/home/ubuntu/qt-binance-screenshots/trade-1440x900.png` and
`/home/ubuntu/qt-binance-screenshots/backtest-1440x900.png`. Compose remains
running with sync enabled.

## 2026-12-01 — Devin (PR #13 review fixes)

Fixed five confirmed defects on `devin/1796048454-binance-style-trade-ui`:
Binance trade responses now retain the newest requested rows and the Trade
view sorts them newest first; order-form slider quantities floor to eight
decimals and Buy quantities remain within available USDT; filled-order
markers map by binary search to the last candle open at or before fill time;
market quotes use the latest 1m close with a 15m fallback while retaining the
15m 24h baseline; and ask depth bars accumulate before display reversal.
Updated the API/specification docs, memory and this log. No response schema
changed, so OpenAPI was not regenerated.

Verified web typecheck, 75 Vitest tests across 15 files, and the production
build. The Compose `test_market.py` and `test_trading.py` files passed 29
tests with market sync disabled. The existing Compose stack was reused.

## 2026-12-01 — Devin (Sell quantity precision fix)

Addressed the floating-point dust finding in percentage-based Sell quantities.
At exactly 100%, the order quantity now uses the available-balance decimal
string with trailing zeros trimmed; partial percentages use the requested
epsilon before flooring. The Buy overshoot guard remains after flooring.

Verified `npm run typecheck` and `npm test` (77 tests across 15 files). The PR
CI loop was paused at the owner's direction; no post-push checks were run.

## 2026-12-01 — Devin (Paper-trading risk controls)

Added per-admin paper risk limits, UTC day-start equity snapshots, ordered BUY
gates, halt/resume with atomic open-order cancellation and reservation release,
and halted-user matcher protection. Added authenticated FastAPI and BFF risk
routes, validation, the Trade Risk tab, and updated API/database documentation
and OpenAPI. Backtests remain SYNTH-only; no exchange keys, live/testnet orders,
deployment, or PR.

Verification: targeted Compose trading tests passed (29); web typecheck and
build passed, with 80 Vitest tests across 16 files. Migration upgrade to head,
downgrade to `0006_stop_limit`, and upgrade to `0007_paper_risk` passed. The
session-authenticated Risk BFF GET returned 200. Captured the full Trade page
with the Risk tab active at a 1440×900 viewport:
`/home/ubuntu/qt-risk-screenshots/trade-risk-1440x900.png` (1440×1482).

The host `.venv` uses Python 3.10 and could not import the Python 3.11+
`asyncio.timeout`; OpenAPI generation succeeded in the Compose Python 3.12
image instead. Docker Hub rate-limited the Node image, so the web Compose
rebuild used `mirror.gcr.io`. Compose remains running.

PR #14 review fixes: resting BUYs count toward position caps, fees reduce
projected equity, daily-loss breaches pause BUY matching, snapshots precede
matching, and Risk form polling preserves unsaved edits.

2026-12-02: Started paper strategy bots on `devin/1796055941-paper-strategy-bots`.
Added database metadata/migration, SMA/RSI signal functions, API schemas/routes,
bot runner scaffolding, BFF validation/routes, and a Bots tab. Verification and
delivery remain in progress; paper-only and SYNTH-isolation boundaries apply.

2026-12-02: Completed paper strategy bots on `devin/1796055941-paper-strategy-bots`.
Compose tests for bots, strategies, and trading passed (49); web typecheck/build
and Vitest passed (84); migration downgrade to `0007_paper_risk` and re-upgrade
passed. Authenticated BFF create/list/stop/delete smoke passed, and the Bots tab
was captured at 1440×900 in
`/home/ubuntu/qt-bots-screenshots/trade-bots-1440x900.png`. OpenAPI was
regenerated using Compose Python 3.12. A BFF smoke initially found and led to a
fix for bot parameter serialization. A live worker market-sync tick raced a
STOP_LIMIT test; rerunning with the worker stopped passed, and the worker was
restored with market sync enabled. No exchange keys, live/testnet orders, PR,
or deployment.

2026-12-02: Implemented seven paper-bot review follow-ups: ordered halt locks,
serialized lifecycle checks, wall-clock candle baselines, shared-balance
position clamps, reserved-SELL rejection handling, strict BFF parameter
validation, and a 10 USDT bot minimum. See the handoff for verification results;
paper-only boundaries remain unchanged.

2026-11-30: Added historical Binance Spot coin backtests and shared performance
metrics on `devin/1796059927-coin-backtest-metrics`. Compose backend/golden
tests passed (177), followed by 6 worker-backed Compose tests; web typecheck,
Vitest (87 tests across 18 files), and build passed. OpenAPI was regenerated
with Compose Python 3.12. An authenticated BTCUSDT 1h SMA Cross dashboard run
succeeded with `coin-strategy/v1` and all seven metrics; its full-page 1440×2205
screenshot is `/home/ubuntu/qt-coin-backtest-screenshots/binance-btcusdt-1h-sma-cross.png`.
The canonical SYNTH engine and synthetic semantics remain unchanged; no
exchange credentials or live/testnet execution were introduced.

2026-12-02: Implemented the Knowledge/RAG feature on
`devin/1796138119-knowledge-rag`: migration `0009_knowledge`, optional
Firecrawl/Vertex settings, fake-friendly ingestion and retrieval, authenticated
API/CLI, BFF routes, and the Knowledge dashboard. Added deployment wiring that
only mounts an existing WIF config and does not create the file. OpenAPI was
regenerated with Compose Python 3.12; migration upgrade → downgrade to `0008`
→ upgrade passed; Compose knowledge/OpenAPI tests passed (29); deployment
script tests passed (6); web typecheck/build passed and Vitest passed (91 across
18 files). The unconfigured Knowledge tab was visually checked in a 1440×900
full-page screenshot at
`/home/ubuntu/qt-knowledge-screenshots/knowledge-unconfigured.png`. Compose
services were left running. The first backend test pass exposed a chunk-overlap
bug and an outdated test image for OpenAPI; the chunker was fixed and the test
image rebuilt before the passing rerun.

2026-12-01: Followed up on six Devin Review findings for
`devin/1796138119-knowledge-rag`, each in a separate fix commit: reduce Vertex
embedding batches to 16; record embedding-model identity and re-embed unchanged
content after a model switch; guard ingestion writes with per-source
generations and enqueue weekly recrawls; extend only Knowledge Ask's BFF
timeout to 60 seconds; change the weekly cutoff to six days; and normalize
bare-domain URLs to `/`. Also moved the new timeout tests under the configured
Vitest test-discovery directory. The `0009_knowledge` downgrade to `0008` and
upgrade back to head passed; Compose `test_knowledge.py` passed (21 tests);
web typecheck/build passed and the targeted Vitest tests passed (3 tests).
Docker Hub rate-limited `node:24-alpine`; rebuilding with the configured
`mirror.gcr.io/library/node:24-alpine` succeeded. No OpenAPI regeneration was
needed because response schemas did not change.

2026-12-01: Updated Vertex defaults to `global` and
`gemini-3-flash-preview` after production probes showed the previously
configured Gemini models returned 404 in `asia-southeast1`, `global`, and
`us-central1`, while Gemini 3 Flash Preview worked in `global`. Removed the
explicit low temperature so Gemini 3 uses its recommended default; the
multilingual embedding model remains unchanged.
2026-12-01: Updated Knowledge citation rendering to link each number in a
grouped reference independently, while preserving unmatched numbers as plain
text. The backend prompt now requests one citation number per bracket to
discourage grouped citations from Gemini.

2026-12-01: Added Firecrawl retry backoff handling for 429/5xx responses,
honoring numeric `Retry-After` values up to 30 seconds or 2/4/8-second fallback
delays. Firecrawl 403 records `source_blocked`, distinct from scrape failures.

2026-12-02: Wrote the live roadmap on `devin/1796142651-roadmap-live`:
`docs/roadmap-live.md` covers Phase 1 persistent Binance streams, Phase 2
depth-aware matching and backtest parity, Phase 3 stream-driven bots and
dashboard events, and Phase 4 owner-gated live trading. Linked it from
`docs/architecture.md` (new "Planned PR sequence") and `README.md`. The
baseline review found Sharpe and win rate already in `backend/metrics.py`, so
Phase 2 adds Sortino and moves the maths into `quanttrading/` without changing
golden offline checksums. Documentation only; no code, schema or deployment
changes.

2026-12-02: Implemented roadmap Phase 1 on `devin/1796143389-market-streams`.
A new opt-in `collector` Compose service keeps one combined Binance
WebSocket for 60 kline streams, closes bars only on the exchange flag,
repairs gaps over REST from a per-series cursor and leaves unrepairable
series in `gap`. Exchange candles reuse `save_candle` and the outbox, relay
to `qt:candles:binance:spot`, and a `candle-monitor` group proves delivery.
`processed_candle_events` and `candle_dead_letters` are now per consumer
group (migration `0010_market_streams`). Retention trims by MINID below every
group's pending and unread entries; `GET /api/v1/ops/stream-health` reports
relay/consumer lag p50/p95/p99. ADR 009 records the design.

2026-12-02: Moved Firecrawl 429/5xx handling to deferred ARQ requeues using
`Retry-After` or 2/4/8-second delays, so ingest workers no longer sleep while
waiting. Requeued jobs preserve generation guards and mark sources
`scrape_failed` after three retries.

2026-12-02: Implemented roadmap Phase 2 on `devin/1796146803-matching-parity`.
`quanttrading/execution.py` and `quanttrading/metrics.py` hold the shared
fee, slippage, book-walking and Sharpe/Sortino/win-rate maths. Paper orders
now fill against the public depth snapshot with taker/maker liquidity, a
per-level participation cap and partial fills (`paper_trade_fills`,
migration `0011_paper_fills`, `GET /api/v1/paper/orders/{id}/fills`). The
offline CLI gained `--slippage-bps`, `--on-insufficient-cash reject` and
`--metrics`; default golden checksums are unchanged. Coin backtests accept
`slippage_bps` and report `execution_model` and `sortino`. ADR 010 records
the design; `ohlc-signal/v3` is still not started.

2026-12-02: Implemented roadmap Phase 3 on `devin/1796148218-stream-bots`.
Bot decisions and orders are split by `paper_bot_intents` (migration
`0012_paper_bot_intents`): `bots.decide` runs from the minute tick and from
the `paper-bots` consumer group (`QT_BOTS_SOURCE=stream`), and
`bots.execute_intents` places each intent once through the manual-order risk
gate. `GET /api/v1/events` and the BFF route `/api/events` push SSE refresh
hints to the Trade view. ADR 011 records the design and where it differs
from the roadmap. Phase 4 has not been started.

2026-12-02: Fixed three review findings left open on Phase 2
(`devin/1796153522-review-fixes`). The `0011_paper_fills` downgrade now
unlocks the reservation of each partially filled order before cancelling
it. `_apply_fills` waives up to 100 quanta of per-fill fee rounding so a
resting BUY can always finish inside its reservation. Bot BUY orders are
sized by walking the asks (`trading.buy_quantity_for`) instead of dividing
by the last 1m close. Phase 4 has not been
started.

2026-12-02: Implemented the testnet part of roadmap Phase 4 on
`devin/1796154074-testnet-adapter`. `backend/exchange.py` is a signed Binance
Spot REST adapter that only accepts the testnet host; `backend/live.py` adds
the pre-trade risk gate, per-user and global kill switches, one-minute
reconciliation with automatic halts, a per-user order rate limit and
`audit_log` (migration `0013_live_trading`, routes under `/api/v1/live` and
`/api/v1/ops`). `QT_EXCHANGE_MODE=live` is rejected at startup. Verified with
a fake exchange only: the VM gets HTTP 451 from the real testnet. ADR 012
lists what differs from the roadmap.

2026-12-02: `deploy/deploy-aws.sh` now copies `QT_EXCHANGE_MODE`,
`QT_BINANCE_TESTNET_API_KEY` and `QT_BINANCE_TESTNET_API_SECRET` from the
`quanttrading/prod` secret into the env file; before this the allowlist
dropped them and a deploy stayed in `paper` mode. `docs/deploy-aws.md` and
`backend/.env.example` document the three keys.

2026-12-02: First production deploy of Phase 4 with `QT_EXCHANGE_MODE=testnet`
hit Binance Spot testnet maintenance (`502` on every `/api/v3/*` path). Five
failed reconciliations set the global halt, which refused paper orders for
about two minutes; production was put back on `paper` and the halt lifted.
Fix: adapter failures now set `trading_controls.exchange_halt` (migration
`0014`), which refuses exchange orders only. Reconciliation breaks still set
the global halt.

2026-12-02: After the testnet came back, the owner's keys got `401 -2015`
from `testnet.binance.vision` but `200` from `demo-api.binance.com`: they are
Binance Demo Trading keys, a separate test-fund environment. Added
`QT_BINANCE_SANDBOX` (`testnet` default, `demo`) to pick the base URL; the
adapter allows exactly that one `binance.com` host and still refuses mainnet.

2026-12-02: Review of the sandbox selector found that the order mirror and the
daily equity baseline carry no account identity. `trading_controls.sandbox`
(migration `0015`) now records the bound sandbox; after `QT_BINANCE_SANDBOX`
changes, reconciliation waits until no mirrored order is open, then rebinds.
Placing and cancelling exchange orders get `sandbox_switch_pending`
meanwhile. Day-start equity baselines are keyed by sandbox.

2026-12-02: Added dashboard i18n for English (default), Vietnamese, and
Chinese. No i18n dependency: `web/src/lib/i18n/messages/{en,vi,zh}.ts` are
typed against the English keys, `LocaleProvider` reads the `qt_locale` cookie
in the root layout (so SSR renders the chosen language), and
`LanguageSwitcher` sits on the login page and the header. Server-originated
error strings and BFF contract validation messages stay English.

2026-12-02: Exercised Binance Demo Trading from production with test funds:
an exchange-side rejection (BTCUSDT below min notional, `-1013`, mirrored as
`rejected`/`exchange_-1013`, no remote order) and a partial fill (AVAXUSDT
LIMIT BUY 7.41: 3.94 taker, then 3.47 maker; reconciliation moved the mirror
from `partially_filled` to `filled` with both trades). Cancelling the rest of
a partial fill is still untested. Added the dashboard `ExchangePanel` and BFF
routes `/api/live/*`, `/api/ops/trading-halt|resume`; `LiveStatus.sandbox`.

2026-12-02: Exchange sandbox bots. `paper_bots.venue` (`paper` default,
`exchange`; migration `0016`) makes a bot opt in to sending its intents to the
Binance sandbox as MARKET orders through `live.place_order`, so the live risk
gate, both kill switches and `live_enabled` apply unchanged. The intent ID is
the exchange order ID: a retry after a timeout finds the first attempt and
waits for reconciliation instead of submitting twice. `live_orders.bot_id`
links the order to the bot. Only the worker's minute tick has the exchange
client; the stream consumer leaves exchange intents pending. Tested against
the fake exchange only; mainnet stays blocked.


2026-12-02: Added the Binance user-data stream for sandbox orders.
`backend/user_stream.py` runs inside the worker (no new container), subscribes
with `userDataStream.subscribe.signature` on the sandbox WebSocket API and
mirrors `executionReport` events into `live_orders` and `live_fills`.
`_apply_exchange_order` now refuses an update whose filled quantity is lower
than the stored one, so a late stream or REST snapshot cannot undo a fill.
The stream never halts trading; reconciliation still does. Tested with a fake
socket; the real sandbox endpoints are unreachable from the dev VM.

2026-12-02: First production run of the user-data stream failed: Binance
rejects WebSocket API request IDs outside `^[a-zA-Z0-9-_]{1,36}$` with
`-1135` and a null `id`, and `qt-userDataStream.subscribe.signature` is both
too long and contains dots, so the worker reconnected in a loop. Request IDs
are now `uuid4().hex`, a null-ID error reply fails the call, and the fake
socket enforces the same rule. REST reconciliation kept the mirror correct
meanwhile.

2026-12-02: Per-user sandbox credentials. `exchange_credentials` (migration
`0017`) holds one AES-256-GCM encrypted key pair per user, bound to
(username, sandbox, column) as associated data; the master key is
`QT_CREDENTIALS_KEY`. `PUT /api/v1/live/credentials` needs the account
password and a signed read accepted by the sandbox, and is refused while the
user has open exchange orders. `credentials.Accounts` replaces the single
`app.state.exchange` adapter; reconciliation runs once per account, an
unknown order in a user's own account halts that user instead of everything,
and the user-data stream holds one subscription per account. Tested with fake
exchanges only.

2026-12-03: Review fixes for per-user credentials. `exchange_credentials`
gains `account_id` (migration `0018`), the exchange's `uid` read when a key is
saved. A key for the same account replaces the stored one even with orders
open, so a revoked or undecryptable key no longer traps them; any other
change is also refused while an exchange bot runs or holds a position
(`exchange_bots_active`). Adapters carry the `updated_at` of the row they
were built from; `place_order` and the day-baseline snapshot re-check it under
the user's settings lock and refuse with `credentials_changed` or skip.
`exchange_halt` and its cancel sweep now apply only to users on the shared
key. A stored row without a readable master key no longer falls back to the
shared account. Tested with fake exchanges; the stored production key has a
NULL `account_id` until it is saved again.
2026-12-03: Mainnet code path (ADR 013). `QT_EXCHANGE_MODE=live` is accepted
only with `QT_LIVE_TRADING=real-money`; it uses `api.binance.com`,
`ws-api.binance.com` and `QT_BINANCE_LIVE_API_KEY`/`_SECRET`, with stored keys
bound to the environment `mainnet`. Orders are manual only
(`live_bots_disabled`) and capped at 20 USDT each (`live_order_cap`);
switching into or out of mainnet turns `live_enabled` off for every user. The
panel shows a real-money warning. No migration. Tested with fake exchanges
only; not deployed and no mainnet request was made.
2026-12-03: `ma_deviation` strategy. Buys a close `entry_pct` below the
`period`-bar average (default 25, 5%) unless it is already past `stop_pct`
(10%); sells back at the average (`exit_pct`, 0%) or at the stop. Available to
coin backtests and paper bots; migration `0019` widens the bot strategy check
and its downgrade deletes `ma_deviation` bots. The Trade chart draws the same
rule from `web/src/lib/ma-deviation.ts`: entry and stop bands, trend of the
average over five bars, and entry/target/stop markers on closed candles.
Backend and web tests pass; the chart was not yet checked in a browser.
2026-12-03: Review fixes for `ma_deviation`. The rule now compares the close
with price levels instead of a rounded percentage, in the backend and on the
chart. The chart treats the newest candle as open: it moves the bands but
gives no signal and does not change the holding state. The chart card sizes
the plot to the space left under its header. The `0019` downgrade also deletes
`ma_deviation` backtest runs, which the older request schema rejects.
2026-12-03: Chart markers carry no text. Strategy signals are green entry
circles, yellow target circles and red stop squares; paper fills stay arrows.
The header names the latest entry, the latest exit and the latest paper fill,
because marker text overprinted on neighbouring candles and was clipped at the
right edge. The MA(99) legend sits on a light chip.
2026-12-03: Restore drill. The newest S3 backup
(`quanttrading-20261203T073410Z.sql.gz`) was restored on the production host
into a throwaway `timescale/timescaledb:2.19.3-pg16` container with no
network, bracketed by `timescaledb_pre_restore()`/`_post_restore()`. It loaded
in 11 s with all 30 public tables, Alembic `0018_credential_account_id`, one
hypertable and the `vector`/`timescaledb` extensions; the container and dump
were removed afterwards and the live database was not touched. Wait for the
new server with `pg_isready -h 127.0.0.1`: the socket check passes during the
init restart.
2026-12-03: i18n completion. `ExchangePanel` reads all text from the
dictionaries. Exchange error codes are `live.err.<code>` keys read by
`liveMessage(code, fallback, t)`; English texts sent by the BFF and backend
are mapped to `srv.*` keys in `web/src/lib/i18n/server-errors.ts` and
translated where shown with `tError(t, text)`, unknown texts passing through.
Dates and times use `formatDateTime`/`formatTime` with the selected locale
(24-hour). Numbers stay dot-decimal in every locale, because the inputs only
accept that form. Web tests, typecheck and build pass; not checked in a
browser.
2026-12-03: Production check after sign-in (English, Vietnamese, Chinese).
The market chart title and description were still English; they now use
`chart.marketTitle` and `chart.marketDesc`. The stream health panel showed
"offline" on production because the collector is opt-in
(`COMPOSE_PROFILES=stream`) and is not started there (`QT_MARKET_SOURCE=rest`,
`QT_BOTS_SOURCE=cron`); candles come from REST polling. `streamState` now
returns `not_running` when the collector never sent a message and no series is
tracked, and the panel explains that REST polling is in use.
2026-12-03: Stream collector enabled on production at the owner's request.
`deploy/deploy-aws.sh` now defaults `COMPOSE_PROFILES=stream`, so every deploy
keeps the collector container. `QT_MARKET_SOURCE=rest` and
`QT_BOTS_SOURCE=cron` are unchanged. Local Compose keeps the collector opt-in.
2026-12-03: Collector gap retry no longer resets a `gap` series to
`backfilling` before the REST repair page arrives, so exchange orders and cron
bots stay blocked until the missing candles are back.
2026-12-03: Quant roadmap and phase Q1 (Devin). Added `docs/roadmap-quant.md`.
Coin backtests accept `walk_forward` (train/test bars, objective, parameter
grid): `backend/walk_forward.py` picks the best grid point on each train
window and returns one simulation over the test windows, with per-fold
in-sample and out-of-sample figures (ADR 014). `simulate_coin` gained `start`
and `decide_at`; `strategies.indicators`/`decide` are tested to decide exactly
like `signal`. Dashboard: walk-forward fields in the Backtests form and a
report card, in English, Vietnamese and Chinese. Checks: Compose backend
tests, web typecheck, Vitest and build.
Review fixes: a fold's out-of-sample figures stop at its own last bar, fixed
parameters are validated only in combination with the grid, and requests whose
windows exceed 1000 bars or whose train window is under twice the longest
warm-up are refused. Checked at commit d20f1c4 in a browser on a local stack:
form, a BTCUSDT run and its report.

Quant roadmap Q2 (ADR 015): `backend/history.py` backfills closed Binance
candles in 1000-bar pages from a worker cron, resuming from the oldest stored
bar and re-requesting holes. Coin backtests accept `start_time`/`end_time`
(at most 10000 bars), report the bars used as `history`, and
`GET /candles/coverage` reports a stored series. `simulate_coin` now reads a
precomputed indicator series. Dashboard: date-range fields with stored
coverage in the Backtests form, in English, Vietnamese and Chinese. Checks:
Compose backend tests, web typecheck, Vitest and build.

Q2 review fixes: the backfill's "nothing more" cache is module-level because
ARQ copies the job context, run charts load the span of the run's equity
curve, and date ranges count candle opens.

Quant roadmap Q3 (ADR 017): `backend/robustness.py` adds a `robustness`
report to coin backtest results: block-bootstrap 5–95% range of Sharpe and
return, max drawdown under shuffled trade order, and the deflated Sharpe for
the walk-forward grid size, with a fixed seed. Dashboard: a robustness card
with a verdict, in English, Vietnamese and Chinese. Checks: Compose backend
tests, web typecheck, Vitest and build.

2026-12-03: Consensus bot (ADR 016). Strategy `consensus` for paper/Demo bots
and coin backtests: entry 5/8/40% of free USDT by agreeing strategies, hard
stop 20% below the entry on the 1m price, half sold when Bitcoin falls 2.5% in
an hour, no re-entry after a stop until the BUY votes end. Migration `0020`
adds `paper_bots.state`. On 2,999 1h Binance bars to 2026-12-03 (0.1% fee,
5 bps slippage) it returned between -1.4% and +0.4% on BTC, ETH, SOL, DOGE and
XRP with a 1.5-2.9% maximum drawdown, against -11% to -22% for holding.
Backend and web tests pass. Bot form, three languages and backtest checked in a
local browser on paper; the worker's stop and guard were not seen firing
there, and the Demo path of both is untested. After review: a partly filled
stop keeps selling, the strategy exit waits behind a queued stop, and the
Bitcoin guard is rechecked when an entry executes. Mainnet bots unchanged.

2026-12-03: Merged `main` (walk-forward, deep history) into the consensus branch. The consensus ADR is now 016. `simulate_coin` keeps `start`/`decide_at` and the guard arguments, and reads member signals from precomputed indicators. `consensus` with `walk_forward` is rejected by the API and the BFF; the dashboard hides the walk-forward fields for it. Compose tests: 261 passed; web: 147 passed.

2026-12-03: Review fix: the backtest Bitcoin guard now compares closes one hour apart by time (`guard_window`) instead of by bar count, so holes in a dated range do not stretch the window or the cooldown.

2026-12-03: Merged `main` again after PR #44 (Q2 review fixes); only `docs/api-contract.md` conflicted. Compose tests: 262 passed and one deadlock error from the local worker writing candles during the run; `test_trading.py` passes (67) with the worker stopped. Web: 148 passed.

2026-12-03: Mainnet consensus bots (ADR 017). New bot venue `live` (migration `0021`): consensus only, fixed 10 USDT entries sized at the top of the price band, 50 USDT across a user's live bots (`live_bot_capital`), checked inside `place_order`. A Bitcoin-guard half sale under the symbol's minimum notional sells the whole position. Sandbox bots stay refused on mainnet and live bots off it. Fake-exchange tests only; not deployed, no real-money order sent.

2026-12-03: Quant roadmap Q4 (ADR 018): optional `risk_pct` on coin backtests and bots. `backend/sizing.py: entry_budget` cuts an entry's budget by the 14-bar ATR at the signal bar and is called by both `simulate_coin` and the bot executor; a Compose test checks they buy the same quantity for the same bars. Migration `0022` adds `paper_bots.risk_pct`. Fixed sizing, consensus and SYNTH are unchanged. Form fields in three languages. Checks: Compose backend tests, web typecheck, Vitest and build.

2026-12-03: Quant roadmap Q5 (ADR 019): optional `portfolio` on coin backtests. `backend/portfolio.py: simulate_portfolio` trades several symbols with one strategy on one cash balance over their shared bars, with equal or inverse-volatility weights and an optional rebalance; the result reports per-symbol PnL and weight and a correlation matrix. One symbol reproduces `simulate_coin` exactly (test). Round trips are counted per symbol in `robustness.trade_returns`. Refused for SYNTH, consensus and walk-forward. Form fields and card in three languages. No bot or order path changed.

2026-12-03: Quant roadmap Q6 (ADR 020): bots take an optional `research_run_id`, checked against the walk-forward run's market, sizing and last-window parameters (`bots._check_research`), stored by migration `0023` and listed as `research` with a verdict from `walk_forward.verdict`. The Bots form picks a run and fills its parameters; every bot without a `good` verdict shows a warning. Nothing is blocked; consensus and mainnet bots cannot link research. No order path changed.

2026-12-04: The mainnet warning on the exchange panel (`exchange.warn.real`, three languages) no longer says bots cannot place real-money orders: it names the {max} USDT manual cap and the ADR 017 consensus-bot limits ({entry} USDT per entry, {total} USDT in total) from the shared constants. Checks: web typecheck and Vitest.

2026-12-04: Devin wrote the Vietnamese beginner guide `docs/user-guide/huong-dan-nguoi-moi.md` (owner request): every dashboard screen in on-screen order, trading terms, the four strategies, consensus tiers/stop/Bitcoin guard and the paper/exchange/live venues with the 10/50 USDT mainnet caps, plus 35 annotated screenshots in `docs/user-guide/assets/`. Screens taken on local Compose in paper mode; production was only viewed (login and page reads, no orders, bots, halts, settings or keys touched) and its exchange-panel shot is blurred. Found: the real-money panel warning still says bots cannot place orders, stale since ADR 017. Docs only; checked against `web/` and `backend/` source.

2026-12-04: `breakout` and `momentum` strategies. `backend/strategies.py` adds both to `signal`, `indicators` and `decide`, so coin and portfolio backtests, walk-forward and bots share one rule; `BreakoutParams`/`MomentumParams` validate them and migration `0024` widens `ck_paper_bots_strategy`. Web: `web/src/lib/trend-strategies.ts` holds the fields, limits and labels used by the Backtest form, the Bots form, walk-forward grids and both contracts (three languages). Not consensus members, so no mainnet bot can run them. Checks: Compose backend tests, web typecheck, Vitest and build.

2026-12-04: Telegram notifier. `backend/telegram.py: tick` is a worker cron (every minute): it sends bot `BUY`/`SELL`/`REJECTED` events and paper or exchange halts committed since `telegram_state.cursor`, and once per UTC day after 00:05 the previous day's PnL from the two opening equity snapshots, with filled paper orders and bot counts. A failed send keeps the cursor, so it is retried. Read-only over trading state; a no-op without `QT_TELEGRAM_BOT_TOKEN` and `QT_TELEGRAM_CHAT_ID` (both optional keys in `deploy/deploy-aws.sh` and Compose). Migration `0025`. Checks: Compose backend tests with a fake sender; no message sent to the real Telegram API.
Alerts use a 5-minute settle delay, read durable paper, user, and system halt events from the audit log, and suppress live PnL when a credential change follows the previous snapshot.
Repeated live user/global halt checks now create an audit row only on the state transition, preventing duplicate Telegram halt alerts.

2026-12-06: Live order safety: recheck halts after exchange submission and immediately cancel a newly resting order, stop paper matching during global halt, and dedupe manual live orders with a client request UUID. Password confirmation now gates live risk increases/resumes and live bot creation/start. Fake-exchange tests only; production was not touched. OpenAPI and API contract updated. The combined backend run had 135 passes; the corrected global-halt test passed separately (1), and `test_compose.py` passed after restoring the worker (7). Web Vitest passed (35), typecheck and build passed.

2026-12-06: Research-to-bot approval gate (ADR 020): exchange/live bots require a matching walk-forward run with a good verdict, four folds, ten out-of-sample fills, minimum fees/slippage and a 30-day freshness window at creation and start. Paper bots remain unblocked; consensus exchange/live bots return `research_required` because consensus has no walk-forward. The Bots panel shows approval state and translated rejection reasons. Binance backtests default slippage to 5 bps; stopped exchange/live bots can relink a fresh matching walk-forward run when their stored approval expires.

2026-12-06: Added GitHub Actions jobs for core pytest, Ruff, web checks, Compose backend tests, and Chromium exchange-panel e2e. Diagnosed worker/test deadlocks as concurrent candle writes during `test_trading.py` restoration while scheduled market sync/backfill were active; test-mode workers disable cron jobs but remain online for queued work. Compose coin, portfolio and walk-forward tests now await the real worker and isolate/restore their candle rows.

2026-12-06: CI verification follow-up. Root pytest passed (161); Ruff `E9`/`F` passed; web Vitest passed (184 across 30 files), typecheck and build passed. The complete Compose backend suite passed three consecutive runs (338 each, one Starlette deprecation warning per run) with the worker online and scheduled cron disabled. Chromium exchange-panel E2E passed against the local Compose web/API stack in paper mode (1 passed). The E2E uses the clean Compose state instead of an extra initial resume confirmation, keeping its five password-confirmation requests within the existing five-attempt limit. Workflow YAML awaits the requested PR CI run.

2026-12-06: PR #56 review follow-up at `2bdbb9a`. Raised `QT_LOGIN_LIMIT` to the allowed maximum (`GLOBAL_LIMIT=120`) in both disposable CI Compose environments only. Wrapped the three candle-replacement tests' seeding and login flow in `try/finally`; restoration is enabled only after the seed transaction commits, so a failed seed rolls back and later setup failures restore originals. Focused Compose tests: 66 passed; Ruff passed. Initial CI snapshot: core, lint and web passed; backend, E2E and Devin Review were pending. Post-push checks are deferred as requested.

2026-12-06: Implemented contiguous-candle behavior for backtests, research approval and bots. Non-SYNTH backtest runs with gaps now finish as `data_gap`; research rejects runs with positive `history.missing_bars` while accepting older results with absent/null history; bots trim the latest 500 candles to the contiguous suffix. Added EN/VI/ZH error messages, API/PRD documentation, and memory updates. Added seeded strategy parity coverage for all five strategies, default/non-default parameters, every index from 500 onward, and both position states; no mismatches found. Walk-forward efficiency remains null for nonpositive in-sample Sharpe, and weak UI copy no longer claims overfitting when there is no positive in-sample baseline. Verification: Ruff passed; Compose selection for `test_coin_backtest.py`, `test_portfolio.py`, `test_walk_forward.py`, and `test_trading.py` initially had 151 passed and one failure from a missing `market` import in the new portfolio test. After adding the import, `test_portfolio.py` passed (15 passed); the other selected files passed in the initial run. The bot gap regression passed in a final focused Compose run (1 passed) after adding cleanup for market-series state. Web Vitest passed (12 across 2 files), typecheck and build passed. Compose used the local backend env file; worker and API were healthy with worker cron disabled during tests.

2026-12-06: PR #57 review follow-up at `ef32095`: share the 26-bar consensus warmup with backtests; skip shorter contiguous bot windows after advancing `last_candle_open_ts` while preserving `state.stopped`; include linked run `result.history` in bot-list approval so gapped research shows `research_data_gap`. Added Compose regressions for stopped consensus state and bot-list approval. Ruff passed; `test_bots.py` plus `test_walk_forward.py` passed (52), and the two targeted `test_trading.py` regressions passed. An initial focused attempt exposed an incorrect expected verdict list and a fixture teardown deadlock after Compose recreated the worker with default cron; corrected the assertion and reran with worker cron disabled. PR CI monitoring was paused at 0 passed, 0 failed, 6 pending; no checks were watched after push.

2026-12-06: PR #57 follow-up at `6cec136`: restrict the consensus warmup skip to flat entry/stopped-clear decisions so open positions can still exit when a short post-gap window has a SELL signal from an available voter. Added an integration regression with an open position, 20 contiguous post-gap bars, and an RSI-only exit signal; the stopped-position regression remains covered. Ruff passed; Compose `test_bots.py` passed (7), and the two targeted post-gap consensus integration tests passed (2). The resumed CI snapshot was 2 passed, 0 failed, 4 pending before monitoring was paused again; no checks were watched after this push.

2026-12-06: Step 6a security hardening. Recompiled hash-locked Python dependencies with uv, gated FastAPI docs routes, added route-wide CSP/E2E assertions, required authenticated Redis in Compose and AWS deploy rendering, and split exchange/integration credentials away from the collector. Localized the no-source Knowledge answer, initial candle backfill state, Buy-only daily-loss warning, and paper-mode exchange copy. Bot-exit investigation: live bot SELLs bypass the fixed manual 20 USDT cap, but still use the user's per-order risk limit; a rejected SELL leaves the position unchanged and requires a future strategy SELL signal to retry. Backend/dev pip-audit found no known vulnerabilities; no root `requirements.txt` exists, so `requirements-dev.txt` was audited. Root pytest 161, Ruff, web typecheck/Vitest (189)/build, deploy tests, Compose `test_compose.py` (7), and local Playwright E2E (1) passed. A broad Compose backend run was interrupted after 258 passes at 590 seconds with no failures seen. OpenAPI was regenerated with Docker Python 3.12. Workflow YAML was not exercised by CI; npm audit was previously clean (0 production vulnerabilities) and web dependencies were unchanged. The local E2E initially targeted port 3000, but this Compose env publishes web on 13001; rerunning against 13001 passed. UI is visually unverified; production was untouched.

2026-12-06: PR #58 review follow-up from `851863e`. Added the API Compose
pass-through for `QT_API_DOCS`, documented it in README and `.env.example`,
and asserted the service environment in `test_compose.py`. Regenerated the
development lock with the requested universal hash command, restoring
`colorama` for Windows and upgrading PyYAML to 6.0.3; comparison with `main`
found no backend lock marker dependencies missing. Both locks passed
`pip-audit`; Linux Python 3.10 and 3.12 pip dry-runs and Windows Python 3.14
uv resolution passed. Root pytest passed (161), Ruff passed, and Compose
`test_compose.py` passed (9) with the worker online and cron disabled. The
resolved Compose config confirmed `QT_API_DOCS=1` reaches the API environment.
CI monitoring remains paused as requested; production was untouched.

2026-12-06: Live exchange bot SELLs now bypass `risk_order_notional` only
when `live.place_order` confirms the owned exchange/live bot's booked position
covers the SELL quantity in the same order transaction. Manual orders, BUYs,
oversized bot SELLs and every other risk gate are unchanged. Added mocked-
adapter coverage for a price-appreciated exit over the user's cap, manual SELL
and bot BUY rejection, oversized SELL rejection, and halt enforcement. Updated
the API reference and mainnet-bot ADR, and removed the resolved known issue.
Ruff passed; Compose `test_live.py` passed (60) with the worker online and
cron disabled, with one upstream OpenTelemetry deprecation warning. The worker
was restored to its default cron setting. Compose used existing local Redis
authentication transiently because `backend/.env` does not define
`QT_REDIS_PASSWORD`; no secret was written. Production was untouched.

2026-12-06 (Devin): Added opt-in Binance sandbox training with a dynamic
USDT universe, closed-candle TA, RSS/Vertex sentiment and half-size TA-only
fallback, IOC order reconciliation, a net-PnL lesson journal, learned weights,
and an authenticated Vietnamese dashboard. SSM read-only sandbox account
probes returned Spot Testnet 401 and Demo Trading 200 with the configured
shared sandbox key. No mainnet request, production change or order was made.
The owner will update Secrets Manager and deploy.
Verification: Compose backend pytest (369), focused training/API unit tests
(20), root pytest (161), web typecheck/Vitest (189)/production build, Ruff and
deploy script tests passed. UI was not visually verified; sandbox orders and
Vertex calls were tested with fakes, not run against production.

2026-12-06 (Devin): Addressed PR #60 review findings. Sandbox training now
blocks both entries and exits when the shared exchange halt is active and
can reconcile existing submissions. Remainders below the sell minimum lot
or notional close as dust and release the position slot without an order.
The Vietnamese dashboard labels dust exits.

2026-12-06 (Devin): Follow-up review fixes use the actual best bid for dust
checks and training SELL limits. Partial fills book without active symbol
filters, and a failing symbol reconciliation does not abort the training tick.

2026-12-06 (Devin): Added a root-owned mode-0600 host override to the AWS
environment renderer after the production instance role was denied
`PutSecretValue`. The override can set or remove recognized deployment keys
without changing IAM or the secret. Tests cover precedence, removal, shared
validation, file permissions, and preserving the last rendered env on error.
The production override and deployment are explicitly deferred until merge.

2026-12-07 (Devin): Replaced the training position list with sortable,
tick-rounded tables, a position-range indicator, remaining-size unrealized
PnL and 30-second refresh. The worker records timestamped sandbox marks,
submitted order terms and reconciled fills. The trading tabs scope paper
and sandbox rows to the chart symbol; the standalone Exchange sandbox
panel stays aggregate and the existing order book is unchanged. The
training entry universe now excludes configured pegged/tokenized assets
without disabling exits. Visually verified sortable tables at 390, 768 and
1440 px and chart-symbol switching with local fixtures. Compose backend
(380), root pytest (161), Vitest (193), typecheck, production build,
Playwright (1), Ruff and deploy-script tests passed. No production
deployment or exchange writes.

2026-12-07 (Devin): Addressed PR #62 review. Chart tabs scope mirror activity
to the current sandbox binding and filter paper order queries before limiting.
Training orders show actual reconciled quantity alongside requested quantity,
and sandbox wallet prices no longer fall back to public market quotes.

2026-12-07 (Devin): Expanded Binance-mainnet bot eligibility to strategies
with walk-forward research under ADR 017's existing fixed 10 USDT entry and
50 USDT total cap. Live bots reject `risk_pct`; consensus remains schema-
allowed but blocked by `research_required`. The research gate at create/start
is unchanged. Non-consensus positions without `state.entry_price` count as
full 10 USDT entries. Backend fake-exchange tests and focused web checks cover
the change; production was not changed.
Review follow-up: Exchange/live non-consensus exits retry across zero/partial/rejected fills; sub-minimum SELL dust is booked as zero for every strategy, while paper behavior is unchanged.

## 2026-12-08 — Devin

Enabled 1m candles for paper bots, added a migration for the persisted bot
interval constraint, and kept backtest intervals and the exchange/live
walk-forward research gate unchanged. Added tests for 1m paper-bot creation,
closed-candle evaluation after a gap, fresh intent execution, and the
`research_required` exchange refusal. Updated web validation/options, API
docs, OpenAPI, and project memory. No translations were needed because
intervals use their raw values in the UI.

Verified with isolated Compose backend tests (`test_bots.py` and
`test_trading.py`, 85 passed; worker online with cron disabled), Ruff, web
Vitest (7 passed), and typecheck. OpenAPI was exported in the Python 3.12 test
container; the local Python 3.10 environment cannot import `asyncio.timeout`.
The 1m stale threshold remains 120 seconds after candle close. The worker
ticks at second 5 with a 10-second request timeout; expected evaluation is
roughly 5–15 seconds after close when sync is prompt, while all requests
timing out across 12 concurrency batches could take about 120 seconds plus
the 5-second scheduling offset. No latency metrics were available to establish
routine stale skips, so the stale rule was not changed. Production was not
touched; the UI was not visually verified.

## 2026-12-08 — Devin

Implemented roadmap Alpha Phase A1 per ADR 022: candle-only OHLCV features,
forward-return study statistics, persistent owner-scoped study jobs and API,
and the Signal Research dashboard in English, Vietnamese and Chinese. Added
feature/statistical/request tests, Compose API/worker tests, and the web
contract test. Updated the API/database contracts and A1 roadmap status.
The focused backend suite passed (66 tests), web typecheck/build passed, all
198 web tests passed, and the 10-symbol × 10,000-bar × 8-feature × 4-horizon
benchmark completed in 8.791 seconds. OpenAPI was regenerated. The time-series
spread uses inclusive in-sample cutoff comparisons because ADR 022 does not
specify how ties are split; this is the remaining statistical ambiguity. The
UI was not visually verified. The implementation was committed in focused
backend, web and documentation changes. No production or collector systems
were touched.

## 2026-12-08 — Devin

Follow-up to PR #65: corrected near-zero sample-standard-deviation noise in
study t-statistics, made volatility exactly zero for constant-return windows,
and prevented zero-volume rolling windows from producing ratios from floating
residue. Cross-sectional spread now splits boundary ties fractionally and
order-independently; ADR 022 records the rule. The Signal Research form and
study list now occupy the 4/8-column first row, with the report below it at
full width and its table still horizontally scrollable. Resolved Ruff F401s by
explicitly re-exporting `JOB_TIMEOUT` and removing unused `StudyRequest`.

Verification: backend feature/study tests passed (55), targeted Ruff passed,
web typecheck passed, all 198 web tests passed, and the 10-symbol × 10,000-bar
× 8-feature × 4-horizon benchmark completed in 8.548 seconds. The first
isolated Compose test attempt used a BFF subnet overlapping an existing Docker
network; it was rerun successfully with a dedicated subnet/project, without
stopping or restarting another stack or dev server. The UI was not visually
verified. PR CI was not monitored after push, per the scope of this follow-up.

## 2026-12-08 — Devin

Implemented Alpha roadmap A2 per ADR 023: strict rotation requests, aligned
candle-only simulation with next-open fills and Decimal accounting, bounded
walk-forward search, worker/API reports, and a rotation research-link refusal
at bot admission. Added EN/VI/ZH request and report UI, contract validation,
schema/API tests, and the requested docs and OpenAPI updates. A Compose
API/worker regression caught null strategy fields being persisted and rejected
on worker revalidation; the initial storage workaround was later replaced by
value-based validation that accepts explicit nulls (see review follow-up).

Backend coverage passed across 86 tests and a targeted worker integration
retry; web typecheck/build passed and 204 tests passed across 35 files. The
10-symbol × 10,000-bar plain R=1 benchmark completed in 1.996 seconds. The
largest tested walk-forward workload used 10 symbols, 24 combinations, 83
folds and 50 train bars (996,000 budget units) and completed in 5.126 seconds.
The rotation card/UI was not visually verified. Rotation report number
encoding follows the existing decimal-string convention for `average_holdings`
and a symbol-to-count map for `held_rebalances`; ADR 023 specifies the values
but not their JSON encodings. No live, exchange, collector or production path
was touched.

## 2026-12-08 — Devin

A2 review follow-up: explicit `null` values are valid for `strategy`, `params`,
`portfolio` and `risk_pct` on rotation requests; non-null values remain
forbidden. Backend validation now checks values rather than field presence,
request serialization uses the existing `model_dump(mode="json")` behavior,
and the web contract mirrors this rule. Added backend round-trip and web
contract regressions and clarified the API contract docs.

The isolated Compose run passed 14 tests, including the rotation worker API
case; web typecheck passed and the focused rotation contract suite passed
(7 tests). No CI checks were run after the changes.

## 2026-12-08 — Devin

A2 review follow-up prevents selected coins from being bought back after
same-rebalance sells, assigns walk-forward decisions to the test window
containing the decision bar, and rejects unusable training feature history.
Rotation reporting now separates rebalance fills from scheduled decisions,
with an optional decision count for old saved results. The rotation run label
and absolute-filter labels are localized, walk-forward validation errors are
translated, and the feature selector spans the full field grid. Updated ADR
023, API docs and OpenAPI. The focused backend suite passed (16 tests), web
typecheck passed, the rotation contract suite passed (10 tests), OpenAPI
contains the optional nullable `decisions` field, and `git diff --check`
passed. The first backend run lacked SQLAlchemy in the local virtualenv; after
installing `backend/requirements.txt`, the focused suite passed. The PR #66 CI
loop remains paused; the UI has not been visually checked.
## 2026-12-08 — Devin

Implemented Alpha roadmap A3 per ADR 024: strict single-coin and rotation
composite schemas, causal cross-sectional/time-series scores, fold-frozen IC
weights and reports, single-coin and rotation worker paths, and bot research
link refusal. Added the shared 1–6 component editor, walk-forward grids and
reports, EN/VI/ZH translations, strict BFF contracts and tests, and updated
OpenAPI plus the A3 roadmap/API docs.

Verification passed: the focused backend suite had 92 passed and 1 skipped;
the isolated Compose API/worker test passed (1); web typecheck, 16 focused
contract tests and production build passed. The 10-symbol × 10,000-bar ×
6-component rotation benchmark at R=1 completed in 4.039 seconds. The largest
single-coin grid used 20 values, 10 folds and 900 train bars (180,000 budget
units) and completed in 6.294 seconds. Compose used its own project and subnet
with a local test-only Redis password; that stack was removed afterward. The
UI was not visually verified. No orders, exchange credentials or production
access were used.

## 2026-12-08 — Devin

A3 review follow-up: range-limited walk-forward scoring no longer retains
full-history candidate scores, and both time-series and cross-sectional IC
calculation reuse precomputed forward-return targets; rotation also reuses
signed component values across folds; time-series IC estimation caches target
ranks across components. ICs at or below 1e-12 count as zero. Composite web
requests reject explicit null starting capital, fee and allocation values, and
the component editor gives feature selectors a full row. The single-coin
composite walk-forward budget is now 125,000 units.

Verification passed: `test_composite.py`, `test_rotation.py` and
`test_alpha_study.py` passed (66 tests). The 10,000-bar, six-component
single-coin benchmark now uses 2 candidates, 995 folds and 99,500 budget units
and completed in 4.235 seconds; the previous 5-candidate, 248,750-unit run
took 16.179 seconds. Ordinary SMA walk-forward at its largest 250,000-unit
grid (5 candidates, 995 folds) took 11.714 seconds. The profiled 5-candidate
composite run took 28.430 seconds under cProfile; cumulative hotspots were
`simulate_coin` (17.965 seconds), `canonical_csv_bytes` (6.900), `compute_metrics`
(4.907), time-series IC estimation (3.910) and z-score calculation (3.811).
The 10-symbol rotation benchmark took 8.179 seconds. Web typecheck and the
focused composite contract suite (7 tests) passed. Backtest jobs time out
after 20 seconds; ARQ worker timeout is 25 seconds. No CI was run because the
PR #68 loop is paused. The UI was not visually verified.
 - Composite and rotation walk-forward Sharpe fields now use four-place half-even formatting; 84 focused tests passed (1 skipped).

## 2026-12-08 — Devin

Updated the offline backtester's standalone HTML report to disclose slippage
and its zero-slippage optimism caveat, fee rounding, next-open fills, no forced
liquidation, and any unrealized final position. Added regression coverage for
default and configured slippage and an open final position, plus the PRD and
working-memory updates. `summary.json`, CSV output and golden files were not
changed. Verification: `python -m pytest tests -q` passed (163 tests),
`ruff check quanttrading tests` passed with Ruff 0.8.6, and `make demo` rendered
`/home/ubuntu/pilot_check/out/report.html`; `git diff --check` passed.

## 2026-12-08 — Devin

A4 logistic model implemented per ADR 025. The focused backend suite passed:
102 passed, 1 skipped. Its 10,000-bar, six-feature, 99,500-unit logistic
walk-forward benchmark completed in 5.356 seconds. Web typecheck, the focused
logistic/i18n contract suites (16 tests), and the production build passed.
The backtest job timeout is 20 seconds (`runs.JOB_TIMEOUT`); the UI was not
visually verified. The unit-test import required a local test-only
`QT_REDIS_URL=redis://localhost:6379/0`; no Compose containers were touched.

A4 review follow-up routed `WalkForwardReport` Sharpe fields through the
four-place half-even formatter while retaining six-place logistic diagnostics.
`backend/tests/test_logistic.py` passed: 28 tests.
A4 review follow-up: vectorized composite rolling z-scores and removed the unused logistic strategy z-score field; logistic z-score windows now come only from the walk-forward grid.

## 2026-12-08 — Alpha roadmap A5 non-price data

Implemented the accepted ADR 026: persisted and repaired taker-buy volume,
backfilled USD-M funding prints with resumable pagination and one-time gap
retries, and exposed causal `taker_buy_ratio` / `funding_rate` features in
requested A1–A4 research paths. Plain backtests, SYNTH and bots remain
unchanged. Regenerated OpenAPI, updated API/database/roadmap docs and localized
feature selectors, and added non-price regression and worker integration tests.
Open interest remains out of scope.

## 2026-12-08 — Devin

Added the Vietnamese thesis-oriented project documentation set, linked it from
the root README and beginner guide, and corrected stale live-bot guidance:
five walk-forward-supported strategies can use exchange/live only with
matching approved research; consensus is refused. Updated `.memory/` alongside
the docs. Review fixes translate the Mermaid labels, place Firecrawl/Vertex AI
outside the EC2 host, clarify REST/cron defaults and stream bot processing, and
show paper bots outside the research gate. Verification: a local
link/anchor and Mermaid check passed relative paths and GitHub-style anchors in
14 Markdown files and parsed all five Mermaid blocks with `@mermaid-js/mermaid-cli`; `rg -n 'TODO|XXX'
docs/tai-lieu-du-an` found no markers. An initial checker pass found ASCII
transliterated anchors; these were changed to the Unicode GitHub slugs before
the successful run. The documented SMA/BTCUSDT result is cited from
`docs/roadmap-alpha.md`; its raw dataset/report is not checked in for
independent reproduction. No application tests, build or CI were run for this
documentation-only change.

## 2026-12-08 — Alpha roadmap A6a composite paper bots

Implemented ADR 027's paper-only A3 composite bots: matching succeeded
single-coin walk-forward runs freeze their components, last-fold weights,
z-score window and thresholds; bot decisions reuse the A3 score path over up to
1,500 contiguous bars, with funding attached only when selected. Added
migration 0031, web request/UI/i18n support, OpenAPI and API/database/roadmap
updates. A6b decay monitoring remains next; rotation/logistic bots remain out
of scope. Target backend suites passed (73 passed, 81 skipped); Compose-gated
database parity/migration tests were skipped because `QT_TEST_API_URL` is
unset. Ruff, web typecheck, 38 Vitest tests and production build passed. UI is
visually unverified.

## 2026-12-08 — A6a stored weight precision and gated tests

Clarified ADR 027 that frozen weights retain the four-decimal precision of the
stored report, including the possibility of a threshold-near difference from
full-precision backtests. Rebuilt only `qtq2`; its migration service applied
0031 and API/worker/web returned healthy. The gated run passed 92 tests,
including one-bar-at-a-time parity; the migration downgrade/upgrade test first
exposed an async-engine loop-reuse issue, fixed by keeping its DB operations on
one event loop, and then passed on its targeted rerun. Overall 93 unique
targeted tests passed with zero skips. `quanttrading-*` containers were left
untouched.
## 2026-12-08 — A6a composite bot restart and backtest strategy review fixes

Composite bot restarts now accept a new research link only when its frozen
signal spec matches the bot's stored spec; changed weights or z-score windows
are refused without changing the link. Backtest requests are limited to the
six backtest strategies, while composite remains valid for bot responses.
Added restart and request-validation regression tests and regenerated OpenAPI.

## 2026-12-09 — ADR 028 Research Lab, manifests and deflated-Sharpe gate

Codex added the offline holdout and cost grid, stored worker manifests in the
existing result JSONB, and applied the proposed 0.5 probability threshold
after the existing research checks. Lam's threshold confirmation is pending.
Core passed 163 tests and Ruff 0.8.6 passed. The disposable Compose run passed
580 tests and failed three bot response assertions. The bot response query
omits robustness, while the create/start gate receives the full saved result.
Editing the response query requires approval under the task's restriction on
`backend/bots.py`. The temporary Compose stack, volumes and `.env` were removed.

## 2026-12-13 — Alpha roadmap A6b decay monitor

Implemented ADR 032's read-only paper-bot monitor with pure calculations,
owner-scoped API/BFF routes, and an on-demand EN/VI/ZH bot-card display.
Rotation bots return `unsupported`; missing linked research returns
`no_research`. Parity compares strategy intents at candle opens and excludes
`stop_loss`/`btc_guard` risk exits, which are counted separately. Updated
OpenAPI, API/roadmap docs and working memory.

The qtq2 tests service passed 110 tests with zero skips; the Compose-gated
cases ran without restarting API/worker/web. The local backend run initially
reported 95 passed, 14 skipped and one overlap-correction test failure; the
test's expected z was corrected to use raw IC values and the focused rerun
passed. Ruff passed. Web typecheck, 23 related Vitest tests and production
build passed; after correcting Unix-second timestamp formatting, the
paper-bots suite passed 9 tests and typecheck/build passed again. The final
monitor card was visually checked at 1440px
(`/home/ubuntu/screenshots/ss_8d8fd798.png`).

## 2026-12-13 — A6b newest-bar parity review fix

Limited shadow parity to the penultimate live candle because the newest closed
bar's next-open fill has not occurred; one-bar live windows now report no
parity. Added regression coverage for a matching SMA BUY intent on the newest
bar and clarified ADR 032. Local `test_monitor.py` passed (14 passed, one
Compose skip); the qtq2 tests service passed all 15 tests. Ruff and
`git diff --check` passed. The qtq2 API, worker and web container IDs and start
times were unchanged.

## 2026-12-13 — A6b review: intent details and mid-candle start

Parity now counts strategy intents on live candle opens regardless of status
or detail, excluding only `stop_loss` and `btc_guard`. Live start now uses the
existing bot interval-floor helper so a candle in progress at creation is
included in both the pure calculation and database loader. Tests cover an
exchange-filled intent, a rejected intent with a reason detail, and a
mid-candle BUY matched by the shadow path. Local `test_monitor.py` passed
(16 passed, one Compose skip); the qtq2 tests service passed all 17 tests.
Ruff passed.

The first qtq2 run exposed a missing explicit nullable `research_run_id` in a
multi-row bot fixture; the fixture was corrected and the rerun passed. Only
the qtq2 tests image was rebuilt and run with `--no-deps`, using the running
qtq2 database/Redis runtime values and matching its BFF network. API/worker/web
container IDs and start times were unchanged; `quanttrading-*` was untouched.
PR #84 CI monitoring was paused at the lead's request after its initial
snapshot of 2 passed, 0 failed, 4 pending and 1 skipped.

## 2026-12-13 — Q9 paper execution-cost calibration

Implemented ADR 033 on independent branch
`devin/1797174895-q9-execution-cost-calibration`, based on `origin/main` at
`98620ab`. Added an owner-scoped execution-cost summary over linked spot bot
MARKET fills, using the same-symbol/interval next-open candle as the backtest
reference; missing references are counted. The non-SYNTH backtest form shows
localized measured/insufficient-sample hints and applies suggestions only on
explicit user action. Updated OpenAPI, API/roadmap documentation, `.memory/`,
and this session log.

Local `backend/tests/test_execution_costs.py` passed 7 tests with 2
Compose-gated skips. The qtq2 tests service passed all 9 tests with no skips.
`.venv/bin/ruff check backend`, web typecheck, the focused i18n suite (12
tests), and the production build passed. Only the tests image was rebuilt and
run with `--no-deps`; qtq2 API, worker, web, Redis, and Postgres container IDs
were unchanged. `quanttrading-*` was untouched. The form was not visually
checked, and no CI was run.

## 2026-12-13 — Alpha A6c rotation decay monitor

Extended ADR 032's read-only decay monitor to rotation bots, including the
paper hedge. The monitor now uses the shared research gate, aligns every
configured symbol, attaches funding through the worker path, and shadows
`simulate_rotation` with `start = anchor = len(warmup)`. Parity matches
per-timestamp `(action, symbol, leg)` multisets, labels spot/hedge fills,
excludes rebalance fills and the newest live bar, and reports optional hedge
action counts. Added pure tests, a Compose-gated bot/shadow hedge lifecycle
parity test, and owner-scoped API coverage; updated OpenAPI, EN/VI/ZH, docs,
and working memory. Local `test_monitor.py` passed 20 tests with 3
Compose-gated skips; the qtq2 tests service passed all 23 tests. Ruff,
typecheck, focused Vitest (23 tests), production build and `git diff --check`
passed. The first full Compose rerun exposed a misindented retry loop in the
test harness (1 failed, 22 passed); after correcting the indentation, the full
file passed. Visual inspection reached the bot cards, but the running qtq2 API
does not expose the monitor route, so the monitor-result layout could not be
verified there.

## 2026-12-13 — A6c monitor review fixes

Fixed three rotation-monitor findings in separate commits: each symbol's
warm-up now ends before that symbol's first live row; the replay anchor keeps
the bot's `first_live_open + k * rebalance_bars * interval` phase when a
1,500-bar window or gap moves the live start; and the shadow passes the bot's
tuned parameters through `params_at`. ADR 032 documents cadence alignment and
the approximate parity after gaps. Regressions cover a missing first clock
candle in the loader, an off-cycle capped window with cadence-aligned intents,
and forwarding `risk_aversion: 15`.

Local `backend/tests/test_monitor.py` passed 22 tests with four Compose-gated
skips. The qtq2 tests service passed all 26 tests with no skips; only the tests
image was rebuilt and run with `--no-deps`. `.venv/bin/ruff check backend` and
`git diff --check` passed. The first local run exposed an integer-vs-datetime
timestamp comparison in the new cadence test; the fixture now compares epoch
seconds. An initial separate Compose invocation did not inherit the runtime
settings; the inline rerun used the existing qtq2 database/Redis/JWT settings
and matching `172.31.0.0/28` BFF network and passed. qtq2 API, worker, and web
containers remained running; `quanttrading-*` was untouched. PR #85 CI remains
paused; no CI failure had been diagnosed before the pause.

## 2026-12-13 — A6c leading alignment-gap review fix

Fixed the accepted PR #85 review finding in the rotation-only path: the monitor
compares the first raw clock-symbol candle at or after `first_live_open` with
the aligned `live_start` and flags a gap if alignment moved the start later.
The regression removes ETH's first live candle, checks the resulting gap and
later aligned start, and verifies parity counts use later aligned candles.
Single-coin behavior is unchanged.

Local `backend/tests/test_monitor.py` passed 23 tests with four Compose-gated
skips; the qtq2 tests service passed all 27 tests. Ruff and `git diff --check`
passed. Only the qtq2 tests image was rebuilt and run with `--no-deps`. The
qtq2 API, worker and web IDs were unchanged; `quanttrading-*` was untouched.
PR #85 CI remains paused at the `9f05608` snapshot: four passed, zero failed,
two pending and one skipped.

## 2026-12-13 — A6c cap-aware alignment-gap review fix

Adjusted rotation's leading-gap check to use the newest
`MONITOR_MAX_LIVE_BARS` raw clock candles at or after `first_live_open`, matching
the cap applied to aligned live candidates. This avoids flagging a gap merely
because older raw candles fell outside the capped live window. A pure test
monkeypatches the cap with complete aligned history and confirms `gap` stays
false; the missing-non-clock-candle regression remains passing.

Local `backend/tests/test_monitor.py` passed 24 tests with four Compose-gated
skips; the qtq2 tests service passed all 28 tests. Ruff and `git diff --check`
passed. Only the qtq2 tests image was rebuilt and run with `--no-deps`; qtq2
API, worker and web IDs were unchanged, and `quanttrading-*` was untouched.
PR #85 CI was paused at the `0f05050` snapshot: two passed, zero failed, four
pending and one skipped. No CI checks were run after the push.

## 2026-12-13 — Daily A6b Telegram report

On stacked branch `devin/1797173926-telegram-a6b-report` from A6c `77ba8a0`,
extracted `monitor_for_bot(connection, bot)` while retaining the API's
owner-scoped fetch and 404 behavior. The daily Telegram report now lists
running, researched supported bots, repeats a decay warning while decay
persists, and sends monitor-only reports without equity snapshots. Each bot is
evaluated in a nested transaction so one failure does not hide other results.
Updated ADR 032, API contract, roadmap and project memory; added isolated
report tests. No order, bot-control, transition-state, or migration path was
added. CI is intentionally not checked after the push.

## 2026-12-14 — Telegram monitor line shows a dash for missing live Sharpe

After deploying A6c, the Telegram report and Q9 (`dca81a8`), production showed
`Sharpe None` for bots that have a z-score but no live Sharpe yet (zero-variance
live returns). The daily report now prints `Sharpe —` in that case; the
no-equity monitor-report test asserts the dash.

## 2026-12-14 — Cap paper hedge sizing at bot capital

Paper bots share one USDT account, so sizing every BTC hedge from the whole
balance let a small bot consume capital budgeted to other bots. `HEDGE_OPEN`
now uses `min(shared free+locked paper USDT, bot order_notional_usdt)` as its
equity basis before applying `hedge_pct`. J1 4h's 2,000 USDT budget therefore
opens a 500 USDT hedge at 25%, rather than roughly 2,500 from the shared
account. J1 1d's 10,000 USDT budget remains approximately account-sized at
roughly 2,500. The backtest's own-equity hedge sizing is unchanged. Updated
ADR 031 and the API contract; added tests for the bot-budget and shared-account
caps.

## 2026-12-20 — Quant evolution execution plan and audit consolidation

The repository review showed that round-3 research documents and the final
Quant upgrade plan existed only on unmerged branches, while the roadmap and
project brief still described mainnet order support as absent. Added
`docs/quant-evolution-execution-plan.md` to sequence the owner-approved work:
audit consolidation, Q7-A factor-alpha foundations, rotation freeze/evaluate
separation, runtime rotation fidelity, forward-validation governance and later
operator visibility. Imported the branch-only upgrade-plan and round-3
documents without changing research data or code, and corrected stale live
roadmap/project-brief status. This documentation work does not open a holdout,
change a research gate, create/start a bot, alter order execution or deploy.
Verification is limited to document presence/link-oriented checks and
`git diff --check` before PR creation.


## 2026-12-20 — Q7-A research snapshot foundation

Implemented ADR 034 and `backend.research_data` as the deterministic data layer
for the upcoming factor panel. The module canonicalizes Spot klines and funding
prints, validates complete contiguous clocks and OHLCV/taker integrity, fails
closed on gaps or conflicting duplicates, reports missing optional data without
coercing it to zero, computes schema-v2 payload fingerprints, atomically writes
and verifies snapshot artifacts, retries bounded public-data failures and parses
official funding archives. `backend.funding.attach_funding` now delegates to the
shared pure no-look-ahead bucketing helper while preserving its output shape.
Added focused tests for stable/tampered fingerprints, gaps, duplicates, missing
coverage, funding boundaries, artifact round-trips, archive parsing, pagination
and 429 handling. This does not run or register factor trials, open holdout
data, change research gates, create/start bots, place orders or deploy.
Verification: `pytest backend/tests/test_research_data.py backend/tests/test_non_price.py -q`
(23 passed, 3 Compose-gated skips) and Ruff on changed backend files passed.


## 2026-12-20 — Q7-A factor-panel inference

Implemented ADR 035 in `backend.alpha_study`. `study_factor_panel` now provides
an offline multi-segment factor measurement entry point independent of the API
schema: signed directional cross-sectional IC, raw IC diagnostics, ICIR,
coverage and symbol-count statistics, spread, hole-preserving Newey–West/HAC
t/p values, BH q-values and Holm adjusted p-values. Added
`select_discovery_factors` for the pre-registered family-winner, deterministic
ranking and top-3/minimum-2 selection rule. The implementation does not execute
the registered batch, choose real factors, open H1, alter `study()` API
behavior or change any gate. Verification: `pytest backend/tests/test_factor_panel.py
backend/tests/test_alpha_study.py -q` passed (38 tests) and Ruff passed on the
changed files.


## 2026-12-20 — Q7-A pre-registration and ledger infrastructure

Implemented ADR 036 with `backend.research_governance`, `backend.q7a_batch` and
`scripts/research_quant_upgrade.py`. The governance layer defines the exact
Q7-A universe, hypotheses, windows, thresholds, costs and N=73–84 trial order;
writes hash-verified canonical artifacts; maintains a sequence/hash-chained
append-only ledger; permits same-config infrastructure retries while rejecting
conflicting trial-ID reuse; and wires snapshot preparation, registration and
discovery measurement into separate CLI stages. Discovery refuses missing
reservations or a snapshot/preregistration fingerprint mismatch. H1 remains
locked and no real batch was reserved or measured as part of this infrastructure
change. Verification: focused governance/batch tests passed (9 tests), Ruff
passed, and the CLI help/import path compiles.


## 2026-12-20 — Q7-A rotation freeze/holdout separation

Implemented ADR 037. `backend.research_lab` now separates multi-symbol rotation
freezing from bounded holdout evaluation: the freeze artifact is deterministic,
records policy/comparator/input fingerprints and the fold clock/rebalance phase,
and the evaluator fails closed on artifact or prefix hash mismatch before running
exactly one frozen tuple once. `scripts/research_quant_upgrade.py` adds `freeze`
and authorization-gated `evaluate` stages; candidate rotation consumes the
pre-registered N=83–84 batch only once, while the R2b-60 comparator is frozen
separately on the same fold clock without consuming candidate trials. Manifests
now have typed fingerprint-v2/policy/freeze provenance fields that admission
verification can require exactly. H1 remains locked; no real rotation batch was
run, no bot/order action occurred and nothing deployed. Verification: focused
freeze/manifest/research-lab/rotation tests passed (64 passed, 12 Compose-gated
skips) and Ruff passed on changed files.
## 2026-12-20 — Q7-A review hardening

Addressed Devin Review findings in the unmerged rotation-freeze layer after the
lower Q7-A layers had already merged. Factor panels now accept canonical
snapshot `start_ms`/`end_ms` without eager fallback `KeyError`, report exclusive
segment end boundaries, and treat floating-point rounding noise in constant IC
grids as zero variance instead of false significance. Canonical snapshot rows
now expose UTC `open_ts` alongside `open_ms`, allowing rotation freeze and
holdout evaluation to use the existing rotation engine clock. Snapshot source
metadata no longer embeds a volatile fetch timestamp; preparation refuses to
replace a pinned snapshot with a different hash, registration reuses the
existing artifact for the same snapshot and refuses wrong snapshot windows or a
different pinned snapshot, and candidate freeze verifies factor-discovery
snapshot/registration provenance. Holdout evaluation now requires the requested
UTC start/end to be actual available boundaries, so a short H1 snapshot cannot
pass as a complete evaluation. Verification: 42 focused Q7-A/factor/rotation
tests passed, Ruff passed, and `git diff --check` passed.

## 2026-12-20 — Q7-A funding completeness masking

Refined funding evidence handling after review. Discovery measurement no longer
aborts every registered trial when a funding print is missing. Instead, it
identifies interior, leading and trailing funding intervals beyond Binance UM's
maximum eight-hour cadence plus a one-minute timestamp tolerance, then marks
only bar buckets intersecting those intervals as unavailable. Rolling funding
features that span those bars become missing evidence, while unaffected funding
windows and all non-funding hypotheses remain measurable. The shared funding
bucker also now uses explicit bar open/close boundaries: prints inside the
first bar are included, while older prints before that bar are not pulled into
it. Verification: all non-Compose backend tests passed (163), focused snapshot
and Q7-A tests passed, Ruff passed and `git diff --check` passed. No holdout,
live bot/order action or deployment occurred.
Added a fail-closed funding coverage check to discovery measurement. When a
registered hypothesis uses `funding_rate`, each snapshot symbol must have funding
prints spanning the snapshot window with no gap beyond Binance UM's maximum
eight-hour cadence plus a one-minute timestamp tolerance. This catches missing
interior prints as well as leading/trailing coverage gaps instead of letting the
rolling funding feature treat partial evidence as complete. Non-funding panels
can still use snapshots without optional funding data. Verification: 53 focused
snapshot, alpha, governance and Q7-A tests passed, Ruff passed and
`git diff --check` passed. No holdout, live bot/order action or deployment
occurred.

## 2026-12-20 — Rotation runtime delta and risk fidelity

Implemented ADR 038 on the runtime layer. Rotation decisions now compare actual
position notional with target notional derived from the fixed total budget and
emit increase/trim/entry/exit intents rather than only membership BUY/SELL.
Intents persist target notional and runtime policy version under migration
0035; execution recalculates order quantity from actual holdings and free
balances at submit time so partial fills and restart recovery do not reuse stale
decision quantities. Runtime rotation selection now invokes the shared
mean-variance allocator with previous weights and records allocation
diagnostics. Configured VaR/CVaR/stress gates are evaluated at rebalance and
before BUY submission; missing/stale inputs, invalid snapshots, binding limits
or fallback make the book reduce-only, and mid-period reductions do not move
the rebalance clock. Typed manifest provenance is verified on creation/relink
and exposed with targets/risk diagnostics/policy metadata in bot state. Live
rotation remains refused; composite factor rotation remains out of runtime
scope. No holdout was opened, no live bot/order action occurred and nothing
deployed. The decay monitor now separates compounding research performance
from fixed-budget runtime spot parity, replays positions from observed fills,
and counts `rotation_risk` reductions as risk exits rather than alpha parity
mismatches. Verification: all non-Compose tests passed (163), Compose-network
rotation-bot and monitor tests passed, Ruff/diff-check passed, web typecheck
passed, web tests passed (253), the production web build passed, and migration
0035 applied in a local Compose database.


## 2026-12-20 — Rotation runtime review hardening

Addressed the unmerged ADR 038 review round. Mid-period reduce-only checks now
pass drifted current position weights to the shared risk overlay instead of the
last stored target weights. Policy-capped equal-weight rotation targets are
clipped to the registered 45% per-symbol and 90% total caps before runtime
intents are formed. Paper and testnet BUY execution now clips top-up budgets by
actual free quote balance so an affordable partial top-up is submitted rather
than rejecting the full target gap; paper sizing also reserves the taker fee.
Exchange settlement preserves the originating `rotation` or `rotation_risk`
intent detail, and the monitor shadow can use exact exchange filled quantities
in addition to paper order fills. Verification: all non-Compose backend tests
passed (163), focused rotation/monitor tests passed, Ruff passed and
`git diff --check` passed. Compose-only tests remain environment-gated locally;
no holdout, live bot/order action or deployment occurred.

## 2026-12-20 — Rotation execution feasibility hardening

Addressed the second ADR 038 review round. Testnet rotation BUY top-ups are now
sized against the rounded protective IOC price band rather than the unprotected
candle price, so free quote that can fund a partial top-up is not rejected by
rounding down the exchange's protective limit price. Rotation bot admission rejects policy-capped budgets whose maximum
possible per-symbol order is below the shared 5 USDT minimum instead of
creating a bot that can never enter. Mid-period risk evaluation now combines
drifted current exposure for retained targets with zero targets from the last
rebalance, so a partially filled exit continues reducing exposure when the risk
forecast is invalid. The free-balance regression explicitly disables the
unrelated 50% single-position paper cap. Verification: all non-Compose backend
tests passed, focused rotation validation/weight tests passed, Ruff passed and
`git diff --check` passed. Compose-only exchange/rotation coverage is left to
CI; no holdout, live bot/order action or deployment occurred.
## 2026-12-20 — Forward-validation protocol for J1/R2b

Implemented ADR 039 and `docs/forward-validation-protocol.md`. The protocol
registers the exact production identities, creation timestamps, linked legacy
research runs, manifest hashes and operational configuration fingerprints for
the J1 1d, J1 4h and R2b 1d paper bots. It classifies pre-ADR-038 observations
as exploratory, requires any ADR 038 deployment or later policy/config change
to split the evidence window, and defines separate attribution for alpha versus
comparator, market beta, execution noise, Spot fees, hedge funding, risk exits
and insufficient samples. It registers 30 contiguous UTC days and 8 decision
opportunities for operational screening, 12 decision opportunities for
alpha-support evaluation, 10 filled order legs for cost/execution analysis and
a 120-day maximum horizon. Stop/start/relink/deployments/manual shared-balance
interference are interventions; only Lam may scale, change venue, override an
abort or treat the evidence as sufficient for the next gate. The older WF
single-coin comparison remains on its existing final 2026-12-22 schedule and is
exploratory thereafter unless independently passing the current gate. No bot,
order, holdout, gate or deployment action occurred; production was read only to
record identities. Verification: documentation-only change; the three registered operational
fingerprints were independently recomputed from the production API and matched,
and `git diff --check` passed.


## 2026-12-20 — Operator visibility and documentation cleanup

Implemented the remaining Workstream F documentation layer. `docs/roadmap-quant.md`
now separates implemented ADR 034–039 contracts from research approval and
points readers to the execution plan as the current upgrade source of truth.
`docs/roadmap-alpha.md`, `docs/api-contract.md` and
`docs/architecture/api-spec.md` were corrected for composite/rotation bot
admission, typed manifest provenance, fixed-budget runtime spot parity,
`rotation_risk` exits and reduce-only/delta-aware rotation semantics. The
Vietnamese project chapters and beginner guide now explain in Vietnamese that
runtime allocation/risk diagnostics are `operational_observation`, that
rotation uses a fixed total budget rather than compounding research equity,
that composite is paper-only, rotation live/mainnet remains refused, and that
forward evidence must satisfy ADR 039 instead of being read from short-term
profit. The two legacy ADR 017 files now carry explicit stable-filename
numbering notes; neither was renamed or renumbered. No visual rotation
diagnostics UI was added because the API response contract has not yet been
deployed and stabilized. No code, schema, bot, order, holdout, gate or
deployment behavior changed. Verification: documentation-only change, relative
Markdown link check passed with no missing links, and `git diff --check`
passed.

## 2026-12-20 — Branch audit hygiene

After PRs #91–#99 merged, audited 113 remote heads against `main`. Deleted 104
branches whose tips were confirmed ancestors of `main`, excluding backup
branches during the first pass. Also deleted `plan/quant-upgrade`,
`research/round3-perfect-bot` and `design/short-hedge` after verifying their
relevant document payloads are byte-identical in `main`, making those branches
intentionally superseded rather than lost work. Remaining remote heads are
`main` and five `backup/oregon-2026-12-12/*` branches: two unaudited detached
research runs, the unmerged F14/F15 and F16/F17 factor backups that remain
outside Q7-A unless separately registered, and the merged portfolio-optimizer
backup retained with the backup set pending explicit owner retirement. No
research trial, holdout, bot, order or deployment action occurred.


## 2026-12-20 — Account-level paper hedge margin cap

Implemented ADR 040 on branch `devin/1797768308-account-hedge-cap`. Paper risk
settings now carry `max_hedge_margin_pct` with migration
`0036_paper_hedge_account_cap`, defaulting to 25% of account equity and bounded
in `(0,100]`. Hedge execution aggregates open margin across the owner's rotation
bots after shared balance and risk-row locks, fails closed when hedge state is
unknown/malformed, and rejects new oversized opens as `account_hedge_cap` rather
than resizing them. Existing legacy hedges are grandfathered. Risk updates
require the cap explicitly and audit cap changes as `paper.risk.hedge_cap` with
before/after values and an evidence-window split marker. Risk status now exposes
aggregate `hedge_margin_usdt`/`hedge_margin_pct`; the BFF and localized Trade
risk panel edit the cap and display current usage. OpenAPI, API/database/roadmap
and forward-validation docs were updated. This PR does not merge, deploy, alter
running bots, open holdout data or authorize live/mainnet hedges. Verification:
migration upgrade/downgrade/upgrade round-trip passed on local Compose Postgres;
19 Compose hedge-execution tests passed; the two targeted Compose paper-risk API
tests passed; schema/helper smoke checks passed; Ruff and `git diff --check`
passed; web typecheck, production build and 253 web tests passed.

## 2026-12-20 — Hedge-cap review race hardening

Devin Review on PR #101 found two concurrency/UI edge cases in the initial
account-cap implementation. The Trade risk form now tracks dirty state per
field so editing one limit cannot keep an unrelated fallback hedge cap. Hedge
execution refreshes balances after the shared risk-row serialization point to
count a first spot buy that commits during the initial scan, using a read-only
statement snapshot rather than locking newly inserted asset rows because that
would invert asset lock order and deadlock against a following spot order.
Added a deterministic database regression that reproduces the first-buy race
and the competing BTC/USDT lock waiter. The regression waits for PostgreSQL to
report the first hedge scan in lock wait before letting the first buy commit,
asserts that scan missed BTC, fails with PostgreSQL deadlock when the refresh
uses `FOR UPDATE`, and passes twenty consecutive Compose runs with the
read-only refresh. No merge,
deploy, running-bot mutation, holdout access or live/order authorization
occurred.

## 2026-12-20 — Q7-A batch snapshot and registration

Ran `scripts/research_quant_upgrade.py prepare-snapshot` and `register` on
public Binance data (spot klines via data-api.binance.vision, funding via the
data.binance.vision archive). Preflight is valid; every symbol has 2,169 bars
and full taker coverage; funding ends 2026-12-01 because the December archive
is not published, which only affects windows after discovery. The ledger
reserves trials N=73–84 (F01–F10, Q7-A rebalance 3/7). Artifacts are committed
before any measurement. No factor was measured, no holdout opened, no bot or
production state touched.

Devin Review flagged that discovery would still score F07/F08 despite plan
decision 2. Added `trailing_funding_gap_symbols`: a trailing archive gap now
drops funding for the whole batch and records `funding_evidence=missing`, so the
funding family enters BH/Holm as undefined (p=1). Interior gaps keep per-bucket
masking. Lam signed off the batch; the fix is committed before measurement.

Ran `measure-discovery` on the committed code (`e43933f`). Result
`insufficient_factors`: only F05/F06 (low volatility) cleared every discovery
threshold; momentum, MA gap and taker-buy did not; funding was missing evidence.
Appended `blocked` ledger events for Q7-A rebalance 3/7 because the registered
selection rule requires two families. No rotation freeze, holdout, bot or
production change.

Lam approved a follow-up batch. Registered Q7-L (`scripts/research_q7a_lowvol.py`,
`q7l-preregistration.json`): single-component composite rotation on the Q7-A
volatility family winner F05 (volatility 20, low), same universe, top-2,
BTC SMA 200, policy caps, train 800/test 100, rebalance grid 3/7 reserved as
N=85-86, gate verdict good + DSR>=0.6 at N=86 + >=4 folds + >=10 fills + >=7
profitable folds + OOS Sharpe >= R2b-60 comparator; cost scan 0.002/15 bps is
reported only. Registration committed before the rotation run. H1 stays locked.

Ran Q7-L (`run`, 12 s). Result `fail`: DSR passed (0.63 >= 0.6) but verdict
`weak` with 5/13 profitable folds and OOS Sharpe 0.67 below the R2b-60
comparator's 0.94. Drawdown was 22.4% versus the comparator's 52.8%. Trials
N=85-86 completed in the ledger. No bot, holdout or production change.

Devin Review: the Q7-L `cost_scan` re-ran fold selection, so one fold switched
from rebalance 3 to 7 and the scan mixed cost and selection effects. Added the
report-only `cost-scan` subcommand (`q7l-cost-scan.json`, no ledger event)
holding each grid tuple fixed across folds: rebalance 3 Sharpe 0.54 -> 0.38,
rebalance 7 0.27 -> 0.16 at 0.002/15 bps. Fold state carries across folds, so
the mixed per-fold tuple sequence cannot be replayed in isolation. The
registered `q7l-results.json` is unchanged; the gate result is still `fail`.

## 2026-12-21 — Q7-B funding re-measurement (registered before measurement)

Lam merged PR #102 and asked to re-measure funding now. Registered Q7-B
(`scripts/research_q7b_funding.py`, `q7b-preregistration.json`): the series is
cut at 2026-12-01 00:00 UTC (last published funding print + 8 h) and the full
ten-hypothesis Q7-A panel is re-run with unchanged thresholds, BH family and
selection rule, so F07/F08 receive real p-values (N=87-88). If two families
pass, the selected composite rotation (grid 3/7, N=89-90) is gated like Q7-L at
N=90 against R2b-60; otherwise the rotation trials are recorded `blocked`.

Q7-B measured: `insufficient_factors`. F07 (funding 20, low) IC 0.050, ICIR
0.141, q 0.043 misses only the ICIR 0.15 threshold, as does F10 (0.138). F08
fails. F01-F06/F09-F10 reproduce the Q7-A values. Rotation trials N=89-90
recorded `blocked`; no rotation run, bot, holdout or production change.

## 2026-12-21 — Q8-A wider universe (registered before measurement)

Lam chose both new directions (A: ~30 symbols, B: open interest/basis) as
separate registered batches. Q8-A universe rule (`scripts/research_q8.py`,
fixed before any return was measured): current Binance Spot USDT pairs, no
stablecoin/fiat/leveraged/wrapped bases, full 2020-Q4 daily bars and a UM
funding archive from 2021-01, ranked by 2020-Q4 close x volume; top 30 with
gap-free bars kept (none skipped). Snapshot `[2021-01-01, 2026-12-01)`, 30 x
2160 bars, full taker and funding coverage. Same ten hypotheses, thresholds,
discovery window and costs as Q7-A; breadth 24 (8/10 scaled), rotation top-k 6
(2/10 scaled) with policy caps, comparator R2b-60 on the same 30 symbols.
Trials N=91-102 reserved in the shared ledger. Rotation uses the offline
`ResearchRotationRequest` (up to 30 symbols); paper bots keep the 10-symbol
`RotationRequest`. Known limit: survivorship (only symbols still listed).

Q8-A measured (`measure-a`, `run-a`). Discovery `pass` on 30 symbols: F05 (low
vol 20) IC 0.107/ICIR 0.383 and F04 (MA gap 60, low) IC 0.062/ICIR 0.234 were
the family winners (F03/F06 also eligible); momentum F01/F02 had negative IC;
funding F07/F08 and taker F09/F10 failed. The registered F05+F04 composite
rotation (N=101-102) failed the gate: OOS Sharpe 0.08, return -13.8%, max
drawdown 55.9%, 4/13 profitable folds, DSR 0.20 at N=102, verdict `weak`. The
R2b-60 comparator on the same universe scored Sharpe 0.50, +55.9%, 7/13 folds.
Discovery-period (2021-2022) cross-sectional IC did not carry into 2023-2026.
No bot, holdout or production change.

## 2026-12-21 — Q8-B open interest and basis registration

- Added offline-only features `open_interest_change` and `basis` (`backend/features.py`) and research-only `ResearchCompositeComponent`/`ResearchCompositeScore`; API, paper bots and `StudyFeatureName` are unchanged.
- `scripts/research_q8.py prepare-positioning` fetched daily OI (`data.binance.vision` UM metrics, last positive record of each UTC day) and premium-index 1d closes (monthly files, daily files for 4 days missing from them) for the 30 Q8-A symbols, 2021-12-01 to 2026-12-01. Coverage: premium complete; OI missing one December-2023 day for XLM, ZEC, THETA, XTZ, SNX.
- Registered Q8-B before any measurement: hypotheses G01–G04 plus F04/F05, discovery [2022-02-01, 2023-08-01), N=103–110 reserved, gate unchanged at N=110. Review fixes on Q8-A: series validated before trials start; universe selection never overwrites its artifact.
- No bot, holdout, production or order change.

## 2026-12-21 — Q8-B measured: discovery pass, rotation fail

- Discovery (N=103–108): G01 OI change 20 (IC 0.060, ICIR 0.303, q 0.00004) and G02 (0.063/0.289) pass; basis G03/G04 fail on ICIR (0.111/0.129); F05 0.292 and F04 0.190 pass. Selected G01+F05+F04.
- Rotation (N=109–110): first run crashed in `CompositeReport` (research component re-validated against `STUDY_FEATURE_PERIODS`) before any metric; fixed by validating periods against `RESEARCH_FEATURE_PERIODS`, recorded `aborted` in the ledger and re-ran the same frozen config.
- Result `d08dc60e…6a91`: Sharpe 0.25, return +7.1%, MDD 53.5%, 5/12 profitable folds, DSR 0.24, 1,846 fills; R2b-60 on the same universe Sharpe 0.50, +50.0%, 733 fills. Gate fails on verdict, DSR, folds and comparator.
- No bot, holdout, production or order change.

## 2026-12-21 — Q8-B review fixes

- `open_interest_change` now requires every OI day in its window, as the registered data-quality rule states; it had used only the endpoints. Discovery rows are identical; the rotation trials were ledger-`aborted` (result `d08dc60e` superseded) and re-run with the same frozen config: Sharpe 0.25, +7.3%, 5/12 folds, DSR 0.25, 1,849 fills (`790cf9c0…438b`), still a fail.
- `backend/factor_catalog.json` pins the new `backend/features.py` digest; momentum/volatility fixtures pass unchanged.
- `prepare-positioning` refuses to overwrite a registered `positioning.json`.



## 2026-12-21 — Q7-A funding verdict date (Devin Review on PR #102)

- Bug: `measure_factor_discovery` turned the trailing funding archive gap into missing evidence on 2026-12-20, before the plan §7.5(2) freeze date 2026-12-31. A regression test with the clock at 2026-12-20 reproduced it (no error, `missing` recorded).
- Fix: `FUNDING_VERDICT_DATE` and `funding_verdict_pending`; discovery raises `FundingEvidencePending` before that date and `research_quant_upgrade.py measure-discovery` exits before appending `started`.
- Impact: recomputing Q7-A with the clock at 2026-12-31 gives the identical panel and selection, since no daily funding archive exists and the December monthly archive publishes in January. No Q7/Q8 number, ledger event or trial count changes. Q7-B (N=87-90) remains the registered funding re-measurement.
- Informational findings rejected as registered behaviour: per-fold rebalance-clock reset (§7.5(3)) in the fixed-tuple cost scan, and the gate scoring the per-fold selection procedure while the freeze records one tuple for H1 (§7.5(4)).

## 2026-12-21 — Collector and worker alerts (ADR 041)

- Root cause of production `collector.connected=false`: API, worker and collector share one PostgreSQL URL and Redis database 0; `groups=[]` and zero entries mean no collector ran against that Redis, so the flag was true. Misleading were the `live` series rows (status never expires) and REST-fresh candles. A killed collector also left `connected=1` because the API ignored the `:alive` heartbeat.
- Stream health: `connected` needs the heartbeat key; new `alive`, `heartbeat_age_seconds`, `series.stale`. Collector writes `heartbeat_ms`.
- `backend/ops_health.py`, table `ops_alerts` (0037), worker cron `cron:ops_health`, collector sweep, `GET /api/v1/ops/alerts`, SSE `ops.alert`, dashboard Operations alerts panel (en/vi/zh).
- No production, bot, order or holdout change; external alert channel left for Lam.

- 2026-12-21 (review round on PR #107): overdue bot decisions are timed from the first unprocessed bar (a stalled 1m bot alerted never before); the collector clears a predecessor's `connected` flag at start so a renewed heartbeat with no socket reads disconnected; `/ops/alerts` shows bot alerts only to the bot's owner.

## 2026-12-22 — Per-fold turnover and costs, per-bot paper costs

- `walk_forward.segment_costs`; `_segment` takes the window's fill list and reports fees, turnover (and % of window start equity), modelled slippage, funding and total cost %. Generic, logistic, composite and rotation walk-forward pass their window fills; rotation records each hedge funding print at the equity point it lands in, so per-fold funding sums to `hedge_funding_pnl`.
- `ExecutionCosts.bots` (`GET /api/v1/paper/execution-costs`): per owned bot, spot fills from bot intents plus hedge open/close fees and notional and hedge funding from `paper_account_movements`, within the lookback.
- Web fold table: turnover %, fees, slippage, funding, cost % (en/vi/zh). OpenAPI regenerated.
- No strategy logic, gate, trial count, bot, order or production change. Local-only failures in `test_rotation_grid`/`test_rotation_evidence` (`fallback:solver_exception`) reproduce on `main` in this VM.
- Review round on PR #108: hedge-close turnover is `qty × exit_price` (the journal `notional` is the opening one); per-bot costs only for bots that still exist (a deleted bot keeps journal rows but loses its spot intents). Rotation in-sample costs stay null: training runs use the non-detailed simulation without a fill list.

## 2026-12-22 — Deploy plan for ops alerts (docs only)

- `docs/deploy-ops-alerts.md`: scope (migrations `0037`/`0038` additive, code rollback without downgrade), pre-deploy checklist (backup, alembic current, read-only bot/order snapshot, live-off check without printing values), deploy commands with explicit `COMPOSE_PROFILES=` (deploy-aws.sh defaults to `stream`), post-deploy expectations (exactly one `collector.heartbeat` telemetry warning without stream), stream collector in parallel with REST/cron, and Telegram wiring proposal. Found: ops alerts are not forwarded to Telegram today; repo has no GCP deploy script. No deploy, no production access.

## 2026-12-22 — Per-bot paper capital (ADR 042)

- Migration `0038_paper_bot_capital`: nullable-then-backfilled `paper_bots.capital_usdt` = `order_notional_usdt`, check `> 0`; round-trip test confirms orders and bot state are byte-identical after downgrade/upgrade.
- `backend/bot_capital.py` + `GET /api/v1/paper/bots/capital`: per-bot cash from linked spot fills and hedge journal deltas, holdings/open hedge at the latest stored 1m close (same mark as account equity), return on own capital; flags overspend, open hedges without a journal row and unmarked holdings; reports account P&L not explained by bots.
- Tests: `backend/tests/test_bot_capital.py` (independent loss/gain, overspend, hedge margin/fee/funding, journal gap, migration round trip, owner scope, auth). No production, order, or live change.
- Review round on PR #109: report no longer seeds a paper account (`_read_balances`); unattributed P&L excludes open-hedge marks (account equity holds hedges at margin); BFF `GET /api/paper/bots/capital` added. Marks stay on `trading._latest_candle`, identical to account equity.

## 2026-12-22 — Q10-A research proposal (not measured)

- `research/q10-2026-12/q10a-proposal.json` + README: market-neutral long/short on UM perps with the frozen Q8-B composite (G01, F05, F04), long top 5 / short bottom 5, costs 0.1% + 5 bps + actual funding per leg, rebalance grid {7, 14, 28}, trials N=111–113, R2b-60 comparator and DSR/fold gates unchanged, stopping rules and preconditions. Ledger untouched (N=110), no data fetched, no run, H1 locked.

## 2026-12-22 — Ops alerts forwarded to Telegram

- Lam approved Telegram forwarding of ops alerts. Migration `0039_ops_alert_changed_at` (backfill `COALESCE(resolved_at, last_seen_at)`), `ops_health.record` sets `changed_at` on each transition, `telegram.alerts()` reads changes in the cursor window. Tests: formatting (telemetry vs data loss, reopen count, recovery), tick delivers each change once and skips changes outside the window or still settling; `changed_at` unchanged by a refresh. No new secret; production not yet deployed (no shell access to the GCP host).

## 2026-12-22 — Q10-A long/short perpetual simulator

- Lam approved Q10-A ("làm tất cả 4 quyết định"). Precondition 2 of the proposal: `backend/long_short.py` (`Market`, `Book`, `targets`, `simulate`, `walk_forward`, `composite_scores`, `capacity`) and `backend/tests/test_long_short.py` (short P&L, per-leg funding, missing funding, rebalance to neutral, no look-ahead, fee/slippage, liquidation, min symbols, walk-forward per-fold costs, composite direction). No snapshot, registration or measurement yet; N=110, H1 locked.

## 2026-12-22 — Q10-A registration and measurement

- Merged PR #112 (Telegram ops alerts) and PR #113 (simulator) under Lam's "làm tất cả 4 quyết định".
- Built the UM perp snapshot (`perp-snapshot.json`, sha `51225f4c…`, 30 symbols, no missing day), committed the registration and N=111-113 reservations before measuring.
- First `measure` crashed in the gate check (string DSR) before any figure was written or printed; recorded `aborted`, fixed `gate_checks`/`_plain` with tests, pinned the script change in `q10a-amendment-1.json`, re-ran the identical config.
- Result **fail**: OOS Sharpe 0.339 < R2b-60 0.496, DSR 0.066 < 0.6, 7/12 profitable folds, MDD 42.5%, 12 liquidations. Ledger N=113, H1 locked, no production change (GCP shell access still missing).

## 2026-12-23 — Stream reconnect/backlog remediation

- Production evidence (read-only): hundreds of WebSocket reconnects, Redis stream above 30k entries, relay lag around eight hours, roughly one thousand unpublished outbox rows, and no ops alert. API/web/database remained healthy; bots stayed on REST/cron.
- Root causes in code: hot relay republished already-published rows after 120 s even when they were merely pending behind consumer lag, amplifying Redis backlog; monitor processed one event per transaction; open bars could write PostgreSQL inside the WebSocket read path; any single received message reset reconnect backoff, allowing one-second flapping; ops health did not evaluate stream lag/backlog.
- Fix: batch first-publish relay in open-time order with migration `0040_stream_unpublished_index`; separate stale republication into a 15-minute recovery sweep; pause relay at the configured stream-entry ceiling; batch monitor validation/processed markers while preserving malformed-event dead-letter fallback; batch open-bar persistence outside the socket read loop; reset reconnect backoff only after `QT_COLLECTOR_RECONNECT_STABLE_SECONDS` (default 60 s); add `stream.consumer_lag` and `stream.outbox_backlog` alerts, telemetry/warning while bots use REST and process/critical when `QT_BOTS_SOURCE=stream`; Telegram and the operations dashboard format both new alert keys explicitly, with a safe fallback for future unknown keys.
- Tests cover flapping backoff progression/reset, open-bar deferred persistence, 120-event batch drain without loss, poison-event dead letters, stale republish separation, relay entry-ceiling backpressure, Redis-lag observation wiring and alert thresholds. Lam later authorized merging the open PRs; even after merge there is no deploy, collector restart, stream bot source, live trading, bot/order/config or production mutation.

## 2026-12-23 — Rotation monitor read scaling and deploy note correction

- Production J1/R2b rotation monitor endpoints timed out through the 15-second BFF proxy. The rotation monitor reread up to 1,000 warmup bars per rotation symbol on every request and attached funding rows to all ten symbols even though rotation funding consumption uses only the hedge symbol.
- `backend/monitor.py` now derives warmup depth from the model: tuned/fixed feature period, composite component periods, regime SMA, inverse-volatility ATR, mean-variance allocation and risk-gate lookbacks, capped by the existing 1,000-bar guard. The current 20/200 rotation configuration needs 201 bars instead of 1,000; hedge funding attachment is limited to the hedge symbol.
- Tests pin tuned-period overrides, inverse-volatility/ATR depth, mean-variance/risk lookbacks, and the realistic hedge lifecycle spy. Full rebuilt Compose backend suite: **1026 passed, 1 skipped**; Ruff passed on changed backend files.
- `docs/deploy-ops-alerts.md` now expects migration head `0039_ops_alert_changed_at` and the actual Redis group names `candle-monitor`/`paper-bots` instead of stale implementation names.
- Production was not changed. The stream collector backlog/reconnect storm and missing backlog alerts remain separate production findings requiring host verification and a dedicated design; this PR does not alter collector, bots, orders, migrations or runtime semantics.


## 2026-12-23 — Stream entry-ceiling exactness

- Independent review of the merged stream remediation found a residual backpressure defect: `_publish_batch` only checked whether the stream was already at `max_entries`, then published a full batch, so it could exceed the configured ceiling by up to `limit - 1` entries.
- The relay now calculates remaining capacity before locking outbox rows and clips the batch to that capacity. Rows that do not fit stay unpublished in PostgreSQL, preserving candles for later delivery without deleting or mutating data.
- Regression coverage seeds two unpublished candles with one slot of Redis capacity and asserts exactly one publish while one outbox row remains unpublished. No production, collector, bot-source or live-trading change.

## 2026-12-23 — Live startup/config hardening

- Independent live-safety review found the worker validated `QT_EXCHANGE_MODE` at startup but the API lifespan did not, despite deploy/API documentation saying unacknowledged live mode is refused at startup. The API now fails closed before service initialization when `QT_EXCHANGE_MODE=live` lacks exact `QT_LIVE_TRADING=real-money`.
- The live roadmap incorrectly named `QT_LIVE_TRADING_ENABLED=1`; it now documents the actual exact acknowledgement `QT_LIVE_TRADING=real-money`. No credential, order, bot-source, deployment or live-trading behavior was enabled.
- Regression coverage enters the API lifespan with unacknowledged live mode and asserts the exact startup refusal. No production mutation.

## 2026-12-23 — Worker container health check

- Peter verified on GCP that the worker container was `unhealthy` while API/web/database were healthy. Review found two healthcheck weaknesses: `python -m arq --check backend.arq_settings.WorkerSettings` imports the full trading/backtest worker settings merely to read Redis (about 1.5 seconds even on a warm local VM against the 3-second Docker timeout), and ARQ's built-in sentinel is written inside the main polling loop with only a one-second expiry margin.
- The worker now runs an independent heartbeat task after startup initialization, writing `qt:worker:arq-health` every five seconds with a 15-second TTL. Compose uses the lightweight `python -m backend.worker_healthcheck` command, which reads that key through `QT_REDIS_URL` without importing trading/backtest dependencies. Redis failure still lets the key expire; missed cron/worker progress remains an ops-alert concern rather than container liveness.
- Regression coverage asserts the heartbeat write happens before the first sleep and that a running Compose worker exposes the sentinel. No production, trading, deployment or collector change.

## 2026-12-23 — Collector lightweight container healthcheck

- The collector healthcheck ran `python -m backend.collector --check`, which imported the full market/database collector stack merely to test one Redis heartbeat key. This repeats the worker healthcheck flaw in a smaller form and can consume much of the 5-second Docker timeout on a loaded host.
- `backend.worker_healthcheck` now exposes a reusable lightweight `check_key`; `backend.collector_healthcheck` uses it for `qt:collector:binance:spot:alive`, and Compose invokes that module directly. A regression pins the key to `streams.stats_key()` and the Compose command.
- Targeted tests passed and local import cost fell from about 0.80 seconds (`backend.collector`) to 0.19 seconds (`backend.collector_healthcheck`) on this VM. No collector restart, production change or bot-source change.

## 2026-12-23 — Dependency vulnerability audit enforcement

- Manual backend/web production dependency audits were clean, but CI had no recurring dependency-vulnerability gate, so a new advisory could merge after the manual audit went stale.
- CI now audits the hashed backend production requirements with pinned `pip-audit==2.10.1` and audits the web production lockfile with `npm audit --omit=dev`. Backend pip-audit currently reports no known vulnerabilities; the minimal-lockfile npm audit path was verified without `node_modules` and reports zero production vulnerabilities.
- This is CI-only: no runtime, production, collector, bot-source or trading behavior changes.

## 2026-12-23 — Worker missing-heartbeat visibility

- Independent ops review found a remaining blind spot after the worker healthcheck fix: `worker.heartbeat` alerted only when a heartbeat existed and expired, so a worker that never wrote to this Redis (or a Redis data reset before the next cron beat) produced no alert at all.
- When worker cron is enabled, a missing heartbeat now opens a process warning; expired heartbeats remain critical. The warning is suppressed with `QT_DISABLE_WORKER_CRON=1` because test/local environments intentionally run without cron. Dashboard and Telegram text distinguish never-seen heartbeats.
- Targeted validation: backend ops/telegram tests `7 passed, 21 skipped`; ops-alerts panel tests `2 passed`. No runtime trading, collector, deployment or bot-source behavior changes.

## 2026-12-23 — Deployment provenance endpoint

- Audit follow-up: external checks could not prove the exact git revision or migration actually serving production. `GET /api/v1/ops/deployment` now reports build-time revision/branch/dirty/deploy timestamp and the live `alembic_version`, with a BFF route at `/api/ops/deployment`; `backend/openapi.json` was regenerated for the new schema.
- `deploy/export-revision.sh` exports non-secret provenance for Compose build args; `deploy-aws.sh` sources it on real deploys. The values are baked into the backend image and intentionally not written to `prod.env`, so stale persistent files cannot falsely prove a later manual build. Manual deploy documentation now sources the same helper.
- Deploy runbook migration expectations were corrected to `0040_stream_unpublished_index`; post-deploy verification now compares the endpoint revision with the approved commit and treats `revision=null` as missing provenance rather than evidence.
- Validation: deployment env parsing unit test, Ruff, web typecheck, Compose config, shell syntax and `deploy/test-deploy-aws.sh` all passed locally; full Compose endpoint coverage runs in CI. No production, collector, bot-source or trading change.

## 2026-12-23 — Audit-log ops endpoint

- Verification follow-up: intervention and control audit rows were only visible through direct database access, so external production checks could not confirm them after deployment. `GET /api/v1/ops/audit-log` now returns newest-first rows with bounded `limit`, stable `before_id` pagination and exact `action` filtering; `/api/ops/audit-log` proxies the same validated query through the BFF.
- Audit detail is recursively redacted for keys containing `password`, `secret`, `token` or `api_key` as defense in depth. `key_hint` remains visible because it is intentionally non-secret.
- `backend/openapi.json`, the API contract and BFF/API architecture docs were regenerated or updated. Validation includes focused Compose backend coverage, BFF route tests, Ruff and web typecheck. No production, collector, bot-source or trading behavior change.

## 2026-12-23 — Backup heartbeat and dump completeness evidence

- Audit follow-up: encrypted daily backups had no success heartbeat or alert path, and gzip integrity alone could not distinguish a complete `pg_dump` from a truncated SQL stream. A zero-byte object was rejected, but a partial non-empty dump could still be uploaded as false recovery evidence.
- `deploy/backup-postgres.sh` now rejects dumps missing pg_dump's completion marker before upload and writes `qt:backup:heartbeat` only after the encrypted S3 upload succeeds. The key has no TTL: age is evidence, absence is unproven backup.
- When `QT_BACKUP_S3_BUCKET` is configured for the backend/worker environment, ops health opens a warning if no backup success has ever been proven and a critical `backup.heartbeat` alert after the newest success exceeds 36 hours. Dashboard and Telegram format missing/expired backup states explicitly; deployments without backup configuration stay quiet.
- `deploy/test-backup-postgres.sh` stubs Compose/AWS and proves encrypted upload arguments, Redis heartbeat write/reply validation, and rejection before upload for an incomplete dump. Core CI now runs the deployment and backup shell regression tests. No production backup, deploy, collector, bot-source or trading behavior was changed.

## 2026-12-23 — Audit-detail redaction hardening

- Independent security review found the audit-log endpoint's defense-in-depth redactor normalized only hyphens and underscores. If a future audit writer accidentally stored a sensitive field with another separator spelling (`api.key`, `session cookie`) or a common unlisted key type, the ops endpoint could expose it despite the documented redaction intent.
- Key matching now removes non-alphanumeric separators before substring matching and additionally covers passphrases, access/private keys, sessions, cookies and credentials. `key_hint` stays visible by design because audit writes store only the non-secret last-four hint.
- Regression coverage exercises separator variants, nested credential keys and the intentional `key_hint`/ordinary-field exceptions. API contract and repository memory/log were updated in the same branch. No endpoint scope, audit-write behavior, migration, production, collector, bot-source or trading change.

## 2026-12-23 — Stream alert consumer-group fidelity

- Independent collector review found that ops health escalated stream backlog severity when `QT_BOTS_SOURCE=stream`, but still measured only the side-effect-free `candle-monitor` group. A lagging `paper-bots` group could therefore leave stream-dependent bots without decisions while the decisive alert stayed absent.
- Stream observation now measures both consumer groups, treats a missing group as never having consumed existing entries, chooses `paper-bots` as the alert-driving group when bots use stream mode, and includes per-group lag/pending detail. Dashboard and Telegram stream-lag text names the consumer group.
- Compose regression coverage creates divergent group progress and proves monitor backlog does not trigger the decision-critical alert once `paper-bots` is caught up, while destroying the bots group makes the full backlog visible again. No production, collector start, bot-source or trading behavior change.

## 2026-12-23 — Stream unknown consumer-lag hardening

- Independent collector review found Redis can report `XINFO GROUPS` `lag=NULL` when the group's entries-read cursor cannot be compared with the stream (verified locally after `XGROUP SETID` to a future ID). Normalizing that value with `or 0` made an unknown consumer backlog look completely caught up.
- Stream group metrics now treat unknown lag as all existing entries potentially undelivered, expose `lag_unknown` in consumer detail, and preserve the existing missing-group behavior. Regression coverage includes pure metric normalization and a Compose Redis `XGROUP SETID` scenario.
- No production deployment, collector start, bot-source switch or trading behavior change.

## 2026-12-23 — Ops alert escalation visibility

- Independent ops review found that `ops_alerts.changed_at` moved only when an alert opened, reopened or resolved. If a collector heartbeat began as telemetry/warning and candles then went stale, the same open row became data/critical through a silent refresh, so change consumers had no state-change signal for the escalation. (A separate SSE snapshot gap found later is documented in a later entry.)
- Alert recording now treats a kind/severity change on an open row as a material change: it updates `changed_at` and logs a `changed` transition while preserving the original `opened_at` and reopen count. Detail-only refreshes still only update `last_seen_at` and remain non-transitions.
- Compose lifecycle regression coverage proves escalation is emitted once, repeated identical failures do not repeat it, and the existing resolve/reopen behavior is unchanged. No schema, production, collector, bot-source or trading behavior change.

## 2026-12-23 — Backup logical restore rehearsal

- Backup audit follow-up: upload integrity and heartbeat evidence did not prove that the plain SQL logical dump could actually be restored as a TimescaleDB hypertable database. `deploy/test-backup-restore.sh` now mirrors the production dump flags/gzip checks, creates a uniquely named scratch database, brackets the load with `timescaledb_pre_restore()`/`timescaledb_post_restore()`, and validates migration revision, hypertable catalog count and a uniquely named sentinel candle row.
- The script refuses the production env-file path, cleans up only its own scratch database and sentinel row, and leaves pg_dump warnings visible instead of hiding them. Backend CI runs the rehearsal after the backend test suite while the disposable Compose database is available.
- Local validation restored the dump successfully at migration `0040_stream_unpublished_index` with the sentinel candle present and `timescaledb.restoring=off`; cleanup left no scratch database or sentinel rows. This validates the logical format/procedure only. It does not prove a production S3 object, a replacement host, or a real disaster-recovery restore. No production, collector, bot-source or trading behavior change.

## 2026-12-23 — Ops alert SSE change marker

- Follow-up review found that the escalation fix updated `ops_alerts.changed_at`, but the SSE snapshot still compared only `opened_at`/`resolved_at`. A telemetry-to-critical escalation on an already open alert could therefore reach Telegram while the dashboard event stream stayed silent.
- SSE alert snapshots now compare open count plus `max(changed_at)`, which covers opens, reopens, resolutions and material kind/severity changes. `docs/architecture/database.md` was corrected to document the expanded meaning of `changed_at`.
- Compose regression coverage inserts an open telemetry alert, escalates it without reopening or resolving, and proves the event snapshot changes into exactly one `ops.alert` diff. No schema, production, collector, bot-source or trading behavior change.

## 2026-12-23 — Exact stream recovery evidence

- Follow-up collector review found that the 15-minute recovery sweep still republished solely because a row was old and unprocessed. In stream mode a slow but valid multi-group backlog could therefore still be amplified, while the monitor-only filter could hide loss that affected only `paper-bots`.
- Migration `0041_candle_outbox_stream_id` adds nullable `stream_message_id`. Exchange batch relay and synthetic relay now store the Redis Stream id assigned to each publication. The recovery sweep considers every active consumer group, skips rows already processed/quarantined for a group, and republishes only when the recorded entry is missing or the group cursor has passed it without a pending delivery.
- Regression coverage proves stored ids track first publication and republication, unread and pending deliveries do not duplicate, deleted entries recover, monitor-only filtering cannot hide bots-group loss, and a passed/non-pending group cursor does recover. Rows published before the migration have no exact id and use only empty-stream/unknown-lag evidence, so partial loss of those legacy rows may still need operator recovery. No production, collector start, bot-source or trading behavior change.

## 2026-12-23 — Stream retention group safety

- Follow-up retention review found that trimming constrained itself only by consumer groups currently present in Redis. In stream mode, if `paper-bots` was missing while `candle-monitor` existed, retention could trim entries before the decision group ever read them; recreating that group at `0-0` could not recover the trimmed entries.
- `trim_stream` now accepts the collector's active expected groups and refuses to trim at all while one is missing. Existing-group pending and last-delivered cursors still bound trimming exactly as before.
- Compose regression coverage proves a missing active group preserves otherwise trimmable entries, while the same entries trim normally once every expected group exists. No schema, production, collector start, bot-source or trading behavior change.

## 2026-12-23 — Stream dead-letter alerting

- Follow-up stream review found that poison events could reach `candle_dead_letters` and be shown on the stream-health panel without opening an ops alert or reaching Telegram. In stream mode a `paper-bots` dead letter is a permanently skipped decision event, so this was a material observability gap.
- Ops health now counts dead letters per consumer group and alerts only for active groups. Monitor dead letters are telemetry warnings; `paper-bots` dead letters are process-critical when `QT_BOTS_SOURCE=stream`. The alert remains open while the rows remain, making remediation explicit instead of silently treating history as recovered.
- Regression coverage proves owner-visible evaluation semantics, Compose observation of monitor/bots rows, inactive bots-group noise suppression, dashboard wording in three locales and Telegram wording. No schema, production, collector start, bot-source or trading behavior change.

## 2026-12-23 — Stream dead-letter detail visibility

- Follow-up remediation review found that stream health and the new dead-letter alert exposed only aggregate counts. An operator still could not tell which consumer group, Redis message, candle event or error had been permanently skipped without querying the database directly.
- Stream health now returns the newest 20 dead-letter rows with group, message id, nullable event id, error code, delivery count and recording time; the dashboard renders them beneath the aggregate count. The endpoint remains read-only and offers no requeue/delete action.
- Regression coverage proves poison-event detail appears through `stream_health`, the panel formats the row for operators, the OpenAPI contract is regenerated, and translations exist in all three locales. No schema, production, collector start, bot-source or trading behavior change.

## 2026-12-23 — Fresh pre-trade exposure marks

- Independent live-gate review found that `_holdings` valued tracked assets with any latest positive close, however old, and silently treated assets without a candle as zero. A buy could therefore pass position, total-exposure and daily-loss checks with understated risk; worse, an order-path baseline could persist that incomplete valuation for the rest of the UTC day.
- Positive tracked holdings and open market-buy remnants now require a positive 1m close no older than five minutes before a buy. Missing/stale marks return `price_unavailable`, incomplete valuations do not write `live_equity_snapshots`, zero balances need no mark, and sells still stop after the balance check so reducing Spot inventory remains possible.
- Compose regression coverage proves a stale ETH mark blocks a BTC buy without reaching the exchange or writing a baseline, while a BTC sell still executes. ADR 012 and repository memory were amended. No endpoint schema, production deployment, exchange-mode enablement, collector start or bot-source change.

## 2026-12-23 — Reconciliation fill-sync failure accounting

- Independent reconciliation review found that `_sync_fills` adapter failures did increment the failure counter, but the same sweep later called `_adapter_ok` after unknown-order bookkeeping and reset it immediately. Repeated trade-read failures could therefore never reach the five-failure automatic exchange halt, while `reconciled_at` still looked fresh.
- Fill-sync failure now marks the whole account pass incomplete: the counter is not reset, `reconciled_at` is not updated, and repeated failures can trip the existing automatic halt. Successful passes still reset the counter and timestamp as before.
- Compose regression coverage deletes a synced fill row, makes trade reads unavailable, and proves the counter progresses 1–5 until `exchange_halt` while the reconciliation timestamp stays absent. ADR 012 and repository memory were amended. No endpoint schema, production deployment, exchange-mode enablement, collector start or bot-source change.

## 2026-12-23 — Multi-account reconciliation freshness

- Independent review of the fill-sync fix found the remaining freshness defect: each account wrote the global `reconciled_at` itself, so a healthy shared account could mark the mirror fresh after another user's key failed fill synchronization. An undecryptable stored key was also skipped entirely even though that account could not be reconciled.
- `_reconcile_account` now reports `(breaks, complete)`; `live.reconcile` writes `reconciled_at` once only when every known account completed. Per-account failure counters continue to reset independently after their own successful pass.
- Compose regression coverage uses a stored user key plus the shared account, breaks only the user key's trade reads, proves `reconciled_at` stays empty while that user's failure count increments, then proves recovery syncs fills, resets the user counter and refreshes the timestamp. ADR 012 and repository memory were amended. No endpoint schema, deployment, collector start, bot-source or trading-mode change.

## 2026-12-23 — Rotation risk close-history freshness

- Independent ADR 038 review found that `_rotation_returns_matrix` only required symbols to align with each other. If the whole market-data set was equally stale, the trailing matrix still looked valid, so a rotation BUY could pass the pre-submit VaR/CVaR gate on old closes even though the ADR requires stale close history to be reduce-only.
- The matrix now has a required endpoint. Rebalance and mid-period checks use the decision candle, pre-submit BUY checks compute the newest candle that should be closed at execution time, and the monitor runtime shadow passes the shadow timestamp. Uniformly stale history becomes `missing_close_history`; trims/exits remain possible while BUY increases are blocked.
- Regression coverage proves fresh aligned history is accepted, a newer required endpoint rejects the same history, and a pre-submit BUY with otherwise complete but one-day-stale closes returns `risk_snapshot_invalid`. ADR 038 and repository memory were amended. No endpoint schema, deployment, collector start, bot-source or trading-mode change.

## 2026-12-23 — Bot intervention audit trail

- Independent ADR 039 review found that stop/start/relink mutations overwrote current bot state without adding intervention rows. The forward-validation protocol required those interventions to be explicit, but a later report could not reconstruct when evidence should be split or invalidated unless the operator remembered the mutation out of band.
- Successful create, start, stop, research relink and delete mutations now append owner-scoped `paper.bot.*` audit rows in the same transaction. Details carry before/after status, research-run links, action-derived operator reason, evidence-window guidance and before/after runtime-configuration fingerprints using the registered canonical payload keys. Fingerprint serialization preserves trailing decimal zeros as exposed by the API instead of normalizing them away.
- Regression coverage proves the create/stop/start/relink/stop/delete sequence, before/after research links, changing config fingerprint on relink, operator reason and deletion audit shape. ADR 039, API documentation and repository memory were amended. No schema, endpoint breaking change, production deployment, collector start, bot-source or trading-mode change.

## 2026-12-23 — Paper halt/resume intervention audit

- Follow-up ADR 039 review found that paper halt appended an empty audit row while resume erased the halted state with no audit row at all. Forward-validation reports could not reconstruct when a shared-account control intervention ended.
- Halt rows now carry before/after halt state, cancellation count, operator reason and split/invalidate guidance. Actual halt→resume transitions append `paper.resume`; repeated resume while already active is a no-op rather than a fabricated intervention. The audit field is `operator_reason`, so existing Telegram halt wording is unchanged.
- Regression coverage proves halt/resume audit order and details, cancellation count, no duplicate row on repeated resume, and unchanged Telegram halt alerting. ADR 039, API documentation and repository memory were amended. No schema, production deployment, collector start, bot-source or trading-mode change.

## 2026-12-23 — Paper risk-limit intervention audit

- Follow-up ADR 039 review found that only hedge-cap changes wrote intervention rows, while max order notional, max position and daily-loss limit changes could alter forward evidence behavior without an audit record.
- Effective changes to any paper risk limit now append one `paper.risk.update` row in the same transaction, with only changed before/after decimal fields, operator reason and evidence-window split guidance. Re-submitting unchanged values creates no intervention row.
- Regression coverage proves hedge-cap and non-cap audit payloads plus the unchanged-update no-op. ADR 039, API documentation and repository memory were amended. No schema, production deployment, collector start, bot-source or trading-mode change.

## 2026-12-23 — Audit redaction Unicode hardening

- Independent security review found that separator-insensitive audit redaction still trusted Unicode key spellings. A key such as Cyrillic-homoglyph `пassword` would not match `password`, while fullwidth compatibility spellings needed canonical normalization before matching.
- Detail keys now normalize through NFKC plus casefolding before punctuation-insensitive matching, and any key that remains non-ASCII is redacted as structurally uninspectable. The ops audit endpoint description, API contract and OpenAPI snapshot document the fail-closed behavior; normal audit writes and read pagination/filter semantics are unchanged.
- Validation: targeted redaction regression passed, OpenAPI snapshot comparison passed, root offline pytest passed (`163 passed`), and Ruff passed. Full Compose backend/e2e suites were not run locally; CI covers them. No schema, production deployment, collector start, bot-source or trading behavior change.

## 2026-12-23 — Devin

Implemented manual paper-order intervention auditing under ADR 039 on
`devin/1798017263-manual-paper-order-audit`. Successful manual order creation now writes one
transaction-local `paper.order.create` row, while operator cancellation writes `paper.order.cancel`
including when the target order was bot-generated. Details carry order/bot identity, order shape,
operator reason, before/after status and evidence-window split-or-invalidate guidance. Rejected
orders do not fabricate interventions; bot-created order creation remains represented by bot
intents/events, and halt cancellations remain represented by the halt intervention. Updated ADR 039,
API contracts and memory in the same change. No schema migration, production deployment, collector,
live-trading or bot-source change.

Verification: Ruff passed for the changed backend files; root pytest passed 163 tests; Compose
`backend/tests/test_trading.py` passed 83 tests in 128.50s with one existing FastAPI telemetry
deprecation warning. Full-backend Compose suite and GitHub CI were not yet run locally before PR
creation.

## 2026-12-23 — Devin

Implemented backend deployment intervention auditing under ADR 039 on
`devin/1798018383-deployment-intervention-audit`. When deploy-time `QT_DEPLOY_*` provenance is
present, API startup now writes a deduplicated transaction-local `deployment.backend` audit row for
the observed revision/branch/dirty/deploy-time/live-migration combination, serialized with a
PostgreSQL advisory transaction lock. Restarts of the same combination are no-ops; missing or
unparsable provenance remains null in the read-only deployment endpoint and does not fabricate an
intervention. Updated ADR 039, API contracts and memory in the same change. No schema migration,
production deployment, collector, live-trading or bot-source change.

Verification: Ruff passed for `backend/main.py` and `backend/tests/test_compose.py`; root pytest
passed 163 tests; Compose `backend/tests/test_compose.py` passed 19 tests in 9.30s with one
existing FastAPI telemetry deprecation warning. The full-backend Compose suite was not run locally
before PR creation; GitHub CI remained the full-suite gate.


## 2026-12-23 — Audit redaction contract consistency

- Follow-up review found `docs/api-contract.md` still described only punctuation-insensitive sensitive-key redaction after the Unicode hardening merged, while the architecture API summary and OpenAPI description already mentioned fail-closed non-ASCII keys.
- The detailed contract now documents NFKC/casefold normalization plus punctuation-insensitive matching and fail-closed redaction for keys that remain non-ASCII. Runtime behavior is unchanged.
- Validation: documentation diff check passed; root offline pytest passed (`163 passed`); Ruff passed. No production deployment, collector start, bot-source or trading behavior change.

## 2026-12-23 — Devin

Implemented live risk-update audit precision on `devin/1798019504-live-risk-audit-noop`.
`PUT /api/v1/live/risk` now compares the locked current settings row before writing, mutates only
fields whose effective values changed, and appends one transaction-local `risk.update` audit row
with changed before/after values. Resubmitting numerically unchanged settings is a no-op rather
than a fabricated operator-control intervention. Password confirmation semantics and all
live-trading gates are unchanged; no schema migration, production deployment, collector,
live-trading or bot-source change.

Verification: Ruff passed for the repository; root pytest passed 163 tests; Compose
`backend/tests/test_live.py` passed 80 tests in 255.78s with one existing FastAPI telemetry
deprecation warning. The focused final regression also passed after the last edit: Compose
`test_live_risk_update_audits_only_effective_changes` passed 1 test. Full-backend Compose suite
and GitHub CI were not run locally before PR creation.

## 2026-12-23 — Devin

Implemented paper execution-cost configuration evidence on
`devin/1798020691-execution-cost-config-evidence`. `GET /api/v1/paper/execution-costs` now exposes
the backend process's non-secret configured maker/taker fee rates, fixed slippage basis points and
depth participation beside measured cost summaries, so forward evidence can be compared with the
intended research cost protocol instead of relying on undocumented deployment environment.
Execution behavior is unchanged; no schema migration, production deployment, collector,
live-trading or bot-source change.

Verification: Ruff passed for the repository; root pytest passed 163 tests; Compose
`backend/tests/test_execution_costs.py` passed 10 tests with one existing FastAPI telemetry
deprecation warning; web typecheck passed; web tests passed 264 tests. The OpenAPI snapshot was
regenerated and its contract test passed. Full-backend Compose suite was not run locally before
PR creation; GitHub CI remains the full-suite gate.

## 2026-12-23 — Devin

Implemented session JWT type validation on `devin/1798035000-auth-jti-type-validation`.
Independent auth review found a syntactically valid token with null, numeric or structured `jti`
could escape authentication as a server error while constructing the session UUID. Authentication
now rejects non-string `jti` values before UUID parsing, so malformed tokens fail closed as
invalid credentials. Valid persisted sessions, expiry, revocation, production deployment,
collector, live-trading and bot-source behavior are unchanged.

Verification: focused backend unit regression passed 4 tests; root offline pytest passed 163
tests; Ruff passed for the changed files. Full-backend Compose suite was not run locally before
PR creation; GitHub CI remains the full-suite gate.

## 2026-12-23 — Devin

Implemented fail-closed paper risk valuation on `devin/1798032600-paper-stale-mark-gate`.
Increase-exposure paper risk checks now require every positive non-USDT holding to have a
positive 1-minute close no older than five minutes. A missing or stale mark refuses a new BUY
with `price_unavailable` before an incomplete day-start equity baseline can be written, and the
limit matcher pauses BUY fills for that account while leaving SELL inventory reduction available.
Read-only account equity formatting still skips unpriced holdings; production deployment,
collector, live-trading and bot-source behavior are unchanged.

Verification: Ruff passed for the repository; Compose `backend/tests/test_trading.py` passed
86 tests; full-backend Compose suite passed 1059 tests with 1 skipped and three existing
deprecation warnings. Documentation and repository memory were updated in the same change.

## 2026-12-23 — Devin

Implemented repeated paper halt precision on `devin/1798024846-paper-repeat-halt-noop`.
Repeating `POST /paper/risk/halt` while the account is already halted now preserves the original
`halted_at` timestamp and does not append another `paper.halt` intervention when the repeat has
no residual active-order cancellation effect. Any residual cancellation it does perform remains
audit evidence. Repeated halts also avoid touching bots that are already stopped. Runtime order
behavior, production deployment, collector, live-trading and bot-source behavior are unchanged.

Verification: Ruff passed for the changed backend files; root offline pytest passed 163 tests;
the focused Compose regression passed 1 test. A full Compose `backend/tests/test_trading.py` run
passed 85 of 86 tests; `test_risk_equity_flags_a_stale_holding_mark` collided with a pre-existing
DOGEUSDT candle row in the reused local Compose database before its fixture cleanup could run.
That failure is explained by reused local state and does not exercise the changed halt path;
GitHub CI remains the clean full-suite gate. Documentation, ADR 039 and repository memory were
updated in the same change.

## 2026-12-23 — Devin

Implemented bot restart intervention audit on `devin/1798024763-bot-restart-intervention-audit`.
Starting an already running bot already re-baselined the decision cursor and cancelled pending
intents, but because neither status nor research link changed it wrote no ADR 039 intervention
row. That restart now writes `paper.bot.start`; bot intervention rows include before/after candle
baselines, create audit rows use the exact inserted baseline, and relink-induced re-baselines remain
represented by the relink row. Runtime order behavior, production deployment, collector,
live-trading and bot-source behavior are unchanged.

Verification: Ruff passed for the repository; root offline pytest passed 163 tests; the focused
Compose regression passed. A full-backend Compose run reached 1060 passed and 1 skipped; three ops
Compose tests hit the shared login rate limit in that run and then passed when rerun together.
Documentation, ADR 039 and repository memory were updated in the same change.

## 2026-12-23 — Devin

Implemented strict stored-hash hex validation on `devin/1798027529-auth-hash-strict-hex`.
Python `bytes.fromhex` accepts ASCII whitespace, so a whitespace-padded malformed stored hash of
the right text length could still reach scrypt before necessarily failing comparison. Verification
now requires exact hex digits before decoding, keeping malformed persistence fail-closed without
wasting password-verification work. Canonical hashes, valid logins, production deployment,
collector, live-trading and bot-source behavior are unchanged.

Verification: Compose `backend/tests/test_unit.py` passed 26 tests; Ruff and root offline pytest
were run before PR creation as the quick gates. The full-backend Compose suite is left to GitHub CI.
Repository memory was updated in the same change.


## 2026-12-23 — Devin

Implemented live exchange-cancel audit/count precision on `devin/1798031233-live-cancel-precision`.
Cancellation of a locally open mirrored order can race the exchange: the cancel call may receive
`UNKNOWN_ORDER` and the follow-up read may show that the order was already filled/cancelled or was
never submitted. Those outcomes are settlements of pre-existing state, not successful operator
cancellations. `_cancel_at_exchange` now distinguishes confirmed cancellation, prior settlement and
unknown outcome. Only confirmed cancellation writes `order.cancel` and increments halt
`cancelled_orders`; prior settlement is neither a cancellation nor a failed cancel. Missing
credentials, an indeterminate outcome, or a follow-up read that still shows an exchange-active or
unrecognized order state count as failed rather than pretending the sweep settled the order. Direct
cancel responses and fail-closed unknown behavior are otherwise unchanged. Runtime order placement,
production deployment, collector, live-trading and bot-source behavior are unchanged.

Verification: Ruff passed for the changed backend files; root offline pytest passed 163 tests. The
Compose-backed regression could not run locally because the QuantTrading TimescaleDB/Compose stack is
not running on this VM; GitHub CI remains the full-suite gate. Documentation and repository memory
were updated in the same change.

## 2026-12-23 — Devin

Implemented fail-closed handling for acknowledged orders missing at the exchange on
`devin/1798032746-cancel-missing-failclosed`. Independent review of the cancel-precision change found
a locally acknowledged `new`/`partially_filled` order whose follow-up read returned no exchange record
could still be mislabeled `not_submitted`; only a `pending_submit` order may settle that way after the
grace period. An acknowledged mirror missing at the exchange now remains active/unresolved, direct
cancel returns `503 exchange_unavailable`, and halt sweeps count it as failed rather than settled.
Runtime order placement, production deployment, collector, live-trading and bot-source behavior are
unchanged.

Verification: Ruff passed for the changed backend files; root offline pytest passed 163 tests; the
three targeted Compose regressions passed, and the full Compose `backend/tests/test_live.py` suite
passed 86 tests before rebasing the same patch onto current main. Documentation and repository memory
were updated in the same change.

## 2026-12-23 — Devin

Implemented paper-halt bot-stop audit detail on `devin/1798034221-halt-bot-audit-detail`.
Paper risk halt already stops running bots, but the intervention row did not identify them and an
already-halted repeat that stopped a residual running bot could avoid audit entirely. `paper.halt`
rows now carry the count and ids of stopped bots; repeated halts remain audit evidence when they
stop such a bot and no-ops when they have no residual effect. Runtime order behavior, production
deployment, collector, live-trading and bot-source behavior are unchanged.

Verification: Ruff passed for the changed backend files; root offline pytest passed 163 tests; the
focused Compose regressions passed 2 tests, and full Compose `test_trading.py` plus
`test_rotation_bots.py` passed 127 tests. Documentation, ADR 039 and repository memory were updated
in the same change.

## 2026-12-23 — Devin

Implemented paper risk-update no-op precision on `devin/1798035394-paper-risk-update-noop`.
Resubmitting unchanged paper risk limits already avoided a `paper.risk.update` intervention, but it
still rewrote the settings row `updated_at`, falsely implying a control mutation. Unchanged
submissions now leave the locked row untouched; effective updates still mutate and audit only the
changed fields. Runtime risk gates, production deployment, collector, live-trading and bot-source
behavior are unchanged.

Verification: Ruff passed for the changed backend files; root offline pytest passed 163 tests; the
focused Compose regression passed, and full Compose `backend/tests/test_trading.py` passed 90
tests. Documentation, ADR 039 and repository memory were updated in the same change.

## 2026-12-23 — Devin

Implemented live resume/open-reconciliation-break race serialization on
`devin/1798034309-resume-break-race`. User and global resume previously checked unresolved
breaks before locking their halt state. A reconciliation transaction could therefore commit
after that check but before resume won the lock; if the halt was already set, the conditional
halt update did not even acquire the row lock, so final state could be resumed with an open
break. Resume now performs the open-break gate only after winning the shared control lock (plus
the user-settings lock for user resume), and `_record_break` holds those locks through commit even
when the halt update is already a no-op. Runtime order placement, production deployment,
collector, live-trading and bot-source behavior are unchanged.

Verification: Ruff passed for the changed backend files; root offline pytest passed 163 tests.
The two lock-order regressions were exercised against a scratch PostgreSQL database with the
minimal live tables, and both user/global races blocked with `409 open_reconciliation_breaks`
while preserving the halt. The full Compose backend suite could not run locally because the
QuantTrading TimescaleDB/Compose stack is not running on this VM; GitHub CI remains the
full-suite gate. Repository memory was updated in the same change.

## 2026-12-23 — Devin

Implemented exchange credential and live-risk intervention-audit detail on local branch
`devin/1798036863-live-intervention-audit`; it was validated locally but intentionally not pushed or
opened as a PR because Lam ended the shift before PR creation. Credential update/delete rows now carry
non-secret before/after configured state, sandbox, key hint, account-change and adapter-invalidation
detail plus ADR 039 evidence-window guidance. Effective live-risk updates now carry the same
evidence-window guidance. Runtime credential checks, order behavior, production deployment, collector,
live-trading and bot-source behavior are unchanged; no production deploy, live trading, collector or
bot-source transition was performed.

Verification: Ruff passed for the changed backend files; root offline pytest passed 163 tests; full
Compose `backend/tests/test_credentials.py` passed 19 tests; full Compose `backend/tests/test_live.py`
passed 88 tests, including the effective-live-risk audit regression and the new non-secret credential
audit regression. Documentation, ADR 039 and repository memory were updated in the same local change.
## 2026-12-23 — Devin

Implemented paper global-halt race serialization on `devin/1798040239-paper-global-halt-race`.
Paper order placement checked `trading_controls.global_halt` without locking the singleton control
row, and paper LIMIT/STOP_LIMIT matching used the same unlocked read before filling resting orders.
A global halt transaction could commit after either check but before the paper transaction committed,
so a new order or fill could slip in after the kill switch. Both paths now read the gate with a row
lock, which serializes them either before or after the halt commit; placement takes that control
lock before balance/order locks, matching the matcher and avoiding a lock-order cycle between them.
Live trading, production deployment, collector and bot-source behavior are unchanged.

Verification: Ruff passed for the changed backend/test files; root offline pytest passed 163 tests.
The controlled-race helpers, including the earlier resume/open-break regressions hardened in this
change, now detect ungranted transactionid locks instead of matching statement text in
`pg_stat_activity`; the statement text can lag or omit the statement actually waiting. Both controlled
paper race regressions were exercised against a fresh scratch PostgreSQL database created
from the backend SQLAlchemy metadata: placement and matching waited for the uncommitted halt, then
failed/refused work after its commit (`409 global_halt` for placement, zero matches and an unchanged
open order for matching). A negative control with the lock removed still completed placement with an
open order before the halt commit. The full Compose backend suite could not run locally because the
QuantTrading TimescaleDB/Compose stack is not running on this VM; GitHub CI remains the full-suite
gate. API contract documentation and repository memory were updated in the same change.

## 2026-12-23 — Devin

Made the live resume/reconciliation-break lock-order regression tests deterministic on branch
`devin/1798041830-deterministic-resume-tests`. After the transactionid-based hardening, the tests
still detected the resumer's blocked lock by polling `pg_locks` for an ungranted transactionid wait
inside a fixed window; under CI load the wait was not always observed in time, so the tests flaked
red on unrelated pull requests and on the main push build, and the xid comparison depended on
transaction-epoch representation. The tests now wrap `_controls` and signal when the resumer
attempts the controls row lock after the break transaction already holds it (the break's own lock
acquisitions are excluded because they complete before the test arms the hook with no await point in
between), then allow the commit. Ordering is enforced by construction rather than observed within a
timing window. Runtime order placement, production deployment, collector, live-trading and
bot-source behavior are unchanged; the change is test-only.

Verification: Ruff passed for the changed test file; the module parses cleanly. The full Compose
backend suite could not run locally because the QuantTrading TimescaleDB/Compose stack is not running
on this VM; GitHub CI remains the full-suite gate. Repository memory was updated in the same change.
