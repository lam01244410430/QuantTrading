# ADR 039: Forward-validation protocol for J1 and R2b paper rotation

Date: 2026-12-20

## Status

Accepted

## Context

The J1 and R2b paper bots were started before the Q7 freeze/ledger and ADR 038
runtime delta contract existed. Their linked manifests are legacy manifests, not
typed freeze artifacts. Small positive paper PnL over a few bars would therefore
be easy to misread as alpha validation even though it could come from market
beta, fees/funding, execution noise, risk exits, runtime differences, or too few
observations.

## Decision

Adopt [docs/forward-validation-protocol.md](../docs/forward-validation-protocol.md)
as the registered forward-validation protocol for these bots.

The protocol:

- freezes the current bot identities, creation timestamps, legacy manifest
  hashes and operational configuration fingerprints;
- splits evidence at the ADR 038 runtime deployment or any later policy/config
  intervention;
- separates alpha/comparator evidence from market beta, execution noise, Spot
  fees, hedge funding, risk-control actions and sample insufficiency;
- requires at least 30 contiguous UTC days, 8 decision opportunities for
  operational-health screening, 12 decision opportunities for alpha-support
  evaluation, 10 filled order legs for cost/execution analysis, and closes at
  `insufficient_evidence` by the 120-day maximum horizon if those are unmet;
- makes stop/start/relink/runtime deployment/manual shared-balance interference
  explicit interventions;
- reserves scaling, venue changes and abort overrides for Lam; forward paper
  evidence never scales a bot by itself;
- keeps the older WF single-coin comparison on its existing final 2026-12-22
  schedule and classifies it as exploratory unless its linked research passes
  the current gate independently.

## Consequences

- Existing bots remain unchanged while the protocol is registered; no live bot
  or real-money order is authorized.
- Pre-ADR-038 observations are exploratory operational history, not validation
  of the delta-aware runtime.
- Weekly/final reports must use the registered attribution template and outcome
  vocabulary rather than quoting a single PnL number.
- Meeting the minimums creates supporting operational evidence only; it does
  not open holdout, approve research, or permit live/testnet scaling.

## Amendment (2026-12-23): bot mutation intervention audit

Successful bot create, start, stop, research relink and delete mutations append owner-scoped
`paper.bot.*` rows to the immutable audit log in the same database transaction. Each row carries
before/after status, candle baseline and research-run links plus before/after runtime-configuration
fingerprints using the canonical payload shape registered in §2. A start request against an already
running bot is a restart because it re-baselines the bot and cancels pending intents; it therefore
writes `paper.bot.start` even when status and configuration fingerprint are unchanged, while a
relink-induced re-baseline is represented by the relink row. A stop request against an already
stopped bot is a no-op unless it actually cancels residual pending intents or settles an open
hedge; only such effective repetitions write another `paper.bot.stop` row, with cancellation and
settlement detail. Pending intents cancelled by lifecycle control are marked `bot_stopped` for
stop and `bot_restarted` for start/restart/relink so downstream evidence does not misattribute a
restart to a stop. `created_at` is the intervention timestamp; the action-derived reason
explicitly marks the mutation as operator-requested. Forward-validation reports must use these
rows to split or invalidate evidence windows under this protocol. Rows are intervention evidence,
not permission to mutate registered bots for the sake of producing evidence.

## Amendment (2026-12-23): paper halt/resume intervention audit

Paper risk halt and halt→resume transitions append `paper.halt` / `paper.resume` audit rows in the
same transaction as the control mutation. The rows carry before/after halt state, action-derived
operator reason and split/invalidate guidance; halt rows also carry the number of active orders
cancelled by the halt plus the count and ids of running bots stopped by that halt. A resume
request while the account is already active is a no-op rather than a new evidence-window
intervention. A halt request while the account is already halted preserves the original halt
timestamp; when it finds no residual active orders and stops no residual running bot it is
likewise a no-op rather than a new intervention, while any residual cancellation or bot stop it
does perform remains audit evidence.
These rows support the intervention ledger only; they do not authorize halting or resuming
registered evidence bots merely to shape results.

## Amendment (2026-12-23): paper risk-limit intervention audit

Effective changes to any paper risk limit append one `paper.risk.update` audit row in the same
transaction. The detail contains only the changed fields with before/after decimal strings,
an action-derived operator reason and evidence-window split guidance. Submitting the current
values again is a no-op for the intervention ledger and leaves the settings row untouched. These
rows cover order-notional, position, daily-loss and hedge-margin limits; they do not authorize
changing registered evidence bots merely to shape results.

## Amendment (2026-12-23): manual paper-order intervention audit

Successful manual paper-order creation appends one `paper.order.create` audit row in the same
transaction, and operator cancellation of an owned open paper order appends one `paper.order.cancel`
row. Details carry the order id, nullable bot link, whether the target was bot-generated, symbol,
side, type, quantity/prices, before/after status, action-derived operator reason and evidence-window
split-or-invalidate guidance. Rejected orders write no intervention row. Bot-created orders do not
write creation rows because they are already tied to bot intents/events, but manually cancelling one
is an operator intervention and does write `paper.order.cancel`; cancellations caused by a paper halt
remain represented by the halt row rather than duplicated as separate operator cancellations.

## Amendment (2026-12-23): backend deployment intervention audit

When deploy-time `QT_DEPLOY_*` provenance is present, API startup appends one deduplicated
`deployment.backend` audit row in a transaction with a database advisory lock. The detail carries
revision, branch, dirty flag, deploy timestamp, live migration revision, observation reason and
evidence-window split-or-invalidate guidance. Restarting the same provenance/migration combination
is a no-op; missing or unparsable provenance remains visible as null in the read-only deployment
endpoint but does not fabricate an intervention row.

## Amendment (2026-12-23): exchange credential and live-risk intervention detail

Successful exchange credential updates and deletes append `credentials.update` / `credentials.delete`
audit rows with non-secret before/after configured state, sandbox and key hint, whether the exchange
account changed, adapter-binding invalidation, an action-derived operator reason and evidence-window
split-or-invalidate guidance. The secret key material itself is never written. Effective live risk
limit or enablement changes keep the existing `risk.update` row and now carry the same evidence-window
guidance; unchanged resubmissions remain no-ops. These rows complete the intervention ledger only and
do not authorize credential, trading-mode, collector or bot-source changes.

## Amendment (2026-12-23): manual live-order intervention detail

Successful manual exchange-order submissions keep the existing `order.submit` audit action but now mark
`initiator: "manual"` and carry an action-derived operator reason plus evidence-window split-or-invalidate
guidance. Bot-initiated submissions are marked `initiator: "bot"` without a duplicate manual intervention
reason because their lifecycle is represented by bot and intent evidence. Blocked or rejected attempts do
not mutate exchange exposure and do not receive evidence-window intervention guidance. These rows complete
the intervention ledger only; they do not authorize manual orders, live trading, collector or bot-source changes.
