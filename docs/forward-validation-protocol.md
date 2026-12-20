# Forward-validation protocol for J1 and R2b paper rotation

Date: 2026-12-20
Status: registered protocol; no live-trading authorization

## 1. Purpose

This protocol defines how the existing J1 and R2b **paper** rotation bots may be
used as forward evidence. It prevents a small profitable paper window from being
read as validation of alpha. It does not create, start, scale, or authorize any
live bot or real-money order.

The registered evidence question is narrow:

> Can a frozen rotation configuration be operated forward with auditable
> decisions, costs, risk actions, and execution parity long enough to support a
> later owner decision about further validation?

A positive answer is supporting evidence only. It is not proof of profitability,
not a holdout result, and not permission to scale capital or venue.

## 2. Registered bot identities

Operational fingerprints below are SHA-256 hashes of the canonical JSON payload
`{strategy, symbol, interval, params, rotation_spec, order_notional_usdt,
venue}` exactly as returned by the production paper-bot API on 2026-12-20.
They identify operator/runtime configuration. Manifest hashes identify the
linked historical research run. Neither is a typed Q7 freeze artifact: the
linked legacy manifests have no `data_fingerprint_v2`, policy version, freeze
hash, or frozen-parameter hash.

| Bot | Identity and start | Linked research | Runtime configuration fingerprint | Role / comparator |
| --- | --- | --- | --- | --- |
| `J1 hedge paper` | `4f2d1c1e-8833-4854-a4d9-513af0c27de7`; created `2026-12-10T19:14:27.419438Z`; BTCUSDT 1d; paper; 10,000.00 USDT budget | run `f585fa54-5c61-4b2d-85fe-7ba1de113f77`; legacy verdict `good`, approved under the old gate; manifest config `bf55797e496c467b47a0414232ad6667937767a0488dde30b9dbc5870dd0d7f7`; data `da5d282abee802a869e1335daf554f214df908069deb1ae0e4ca14b396848b1d` | `f5dce1ad2d88e4c25a83af023514a5bd5e8c6c39739a27d71ae4b6e1d8bf46f6` | Candidate arm. Primary comparator: `R2b rotation paper` on the same 1d universe/clock with hedge disabled. Secondary context: BTC buy-and-hold and the linked walk-forward shadow. |
| `J1 hedge paper 4h` | `542c191b-c9ca-4602-a87a-3d84e061f975`; created `2026-12-14T05:11:07.161754Z`; BTCUSDT 4h; paper; 2,000 USDT budget | run `421355f4-de8f-4429-be5f-a13c14298f3d`; legacy verdict `good`, approved under the old gate; manifest config `38f4ed5cab9ad9e07349b834c5c7d754eac66f1d8b343362f9892063dfa05d89`; data `fa975a9205480883666bdc7ccf46047318e44021239a57055b5311cbacff450c` | `7d8d9e20197271bd0a51cb04820c717c3e168e25f406e0226e99a43733eaafca` | Timeframe/operational robustness arm. Comparator: its linked 4h walk-forward shadow; the 1d J1 bot is context, not a same-clock control. |
| `R2b rotation paper` | `cc3025eb-941e-4031-b29c-952735af9a65`; created `2026-12-10T06:45:48.211738Z`; BTCUSDT 1d; paper; 10,000.00 USDT budget | run `57713969-1db0-4b80-a3c9-81f33820f3ef`; legacy verdict `weak`, not approved (`research_not_approved`); manifest config `d47747e36a0b0c4f37b1fe46b9586dda43e8b8154ff4ad1bc480eb9480fc84ce`; data `da5d282abee802a869e1335daf554f214df908069deb1ae0e4ca14b396848b1d` | `0966ca596806a3b1261c0ffe7b8841f158093e56a0b9d10cc9d88c6977e3f4fb` | Control arm for J1 1d. It is not a scaling candidate unless its linked research independently passes the current registered gate. Comparator context: cash, BTC buy-and-hold, and the linked walk-forward shadow. |

The bots remain unchanged while this protocol is registered. Reading their API
state, events, monitor output, orders, candles, and journal rows is allowed;
mutating them for the sake of producing evidence is not.

## 3. Runtime-policy discontinuity

The bots were created before ADR 038 (`rotation-runtime-delta-v2`). Evidence
collected under the earlier membership-only runtime is exploratory operational
history and cannot validate the delta-aware runtime.

If/when ADR 038 is deployed, the deployment candle is a registered intervention.
The forward window must be split at that point:

- pre-ADR-038 evidence: exploratory, useful for operations and debugging only;
- post-ADR-038 evidence: the registered runtime window once bot state carries
  `policy_version=rotation-runtime-delta-v2` and
  `budget_semantics=order_notional_total_budget`;
- no return series may stitch the two windows together without labelling the
  break and excluding the boundary candle from performance attribution.

The same rule applies to any later runtime policy-version change, parameter
relink, stop/start, or manual correction.

## 4. Evidence classes and attribution

Every report must separate these categories instead of quoting one PnL number:

| Category | Required measurement |
| --- | --- |
| Alpha / allocation effect | Net return, Sharpe, drawdown, target weights, stand-aside decisions, and excess result versus the same-clock R2b control or linked shadow. |
| Market beta | BTC buy-and-hold over the same closed-bar window, plus average gross long exposure. This is a diagnostic decomposition, not a causal proof. |
| Execution noise | Decision parity counts/differences, missed/extra intents, partial fills, rejects, expired intents, restart recovery, duplicate protection, and slippage versus the decision close or next available execution mark. |
| Spot fees | Exact paper fill fees from orders/fills, compared with the registered research assumption of 0.001 per fill and 5 bps slippage per side. |
| Hedge cost/funding | Hedge open/close quantities, futures fee rows, funding PnL, settlement PnL, and funding coverage gaps from hedge state and `paper_account_movements`. |
| Risk-control effect | `rotation_risk` reductions and any risk-gate blocks, reported as risk events. They count in realized cost/PnL but are not alpha entry/exit signals. |
| Sample insufficiency | Explicit counts of contiguous bars, valid decision opportunities, fills, gaps, and interventions. If below threshold, the conclusion is `insufficient_evidence`, never a pass/fail inference from profit sign. |

A future reader must be able to answer: profit came from market beta, comparator
selection, fees/funding, execution artifacts, risk exits, or too few observations.
If the report cannot separate those, it is incomplete.

## 5. Data sources

Use only immutable or owner-scoped operational records:

1. Closed candles; never complete or mutate an incomplete bar.
2. Paper bot API state/events and intent rows, including `target_notional`,
   `policy_version`, and `detail` (`rotation` versus `rotation_risk`).
3. Paper orders/fills for quantity, price, partial-fill and fee accounting.
4. `paper_account_movements` for cash settlement, hedge margin, hedge funding,
   hedge close PnL, and reconciliation.
5. `paper_rotation_decisions` for explicit stand-aside decisions. Pre-table
   empty decisions remain unknown and must not be backfilled as fact.
6. The read-only decay monitor. Research performance shadow and fixed-budget
   runtime parity shadow answer different questions and must not be conflated.
7. Audit log/intervention records for stop/start/relink, halts, manual orders,
   deployment events, credential changes, and operator corrections.

No synthetic fills, synthetic prices, or retrospective edits may be inserted to
complete the evidence.

## 6. Minimum evidence and maximum horizon

The forward window is measured in UTC closed bars from the registered runtime
start (the applicable post-ADR-038 restart, if the runtime transition happens).

| Requirement | Minimum |
| --- | --- |
| Contiguous operational observation | 30 UTC days: 30 closed 1d bars or 720 closed 4h bars |
| Distinct scheduled decision opportunities | 8 for operational-health screening |
| Alpha-support evaluation | 12 distinct scheduled decision opportunities |
| Executed order legs for cost/execution analysis | 10 filled spot or hedge legs in total across the evaluated book |
| Maximum evaluation horizon | 120 UTC days from the registered runtime start |

A decision opportunity counts only when the policy was due and the system had
enough closed aligned inputs to evaluate it, even if the decision was to stand
aside. A worker outage, missing candles, or skipped evaluation does not count as
a valid opportunity.

If the policy correctly stands aside, those flat evaluations still count as
decision opportunities, but they do not manufacture the 10 fills needed for
cost/execution analysis. Never trade merely to reach the fill count.

If the 120-day horizon ends before these minimums are met, close the evaluation
as `insufficient_evidence`. Do not extend it silently or keep observing until
the desired result appears.

Even after all minimums are met, scaling requires a separate owner decision and
a currently valid frozen research artifact. Forward paper evidence never scales
a bot by itself.

## 7. Comparator and performance method

For the 1d pair, evaluate J1 and R2b over identical timestamps, cost
assumptions, candle revisions, and decision-opportunity windows. Report:

- gross and net paper return;
- fees and funding separately;
- max drawdown and ulcer/drawdown duration where available;
- monitor live Sharpe and Sharpe z-score when the minimum-bar threshold is met;
- J1 minus R2b net result and drawdown difference;
- BTC buy-and-hold context and average gross long exposure;
- decision parity misses/extras and risk-exit counts.

For the 4h bot, compare against its linked 4h shadow only. Do not compare its
raw return directly with the 1d bots without normalizing clock, costs, exposure,
and opportunity count.

## 8. Decay, abort, stop, and scale authority

### Operational abort conditions

Mark the window operationally invalid and stop using it as evidence when any of
these occurs:

- duplicate effective intents or evidence that idempotency failed;
- an increase in exposure while the risk state is invalid/reduce-only;
- an unreconciled exchange/paper break, missing journal row, or negative cash
  inconsistency;
- decision parity remains broken after investigation, or intents cannot be
  attributed to a policy version;
- hedge funding/settlement cannot be reconstructed for a material hedge leg;
- a manual order or shared-balance intervention materially affects bot holdings
  and cannot be separated;
- the runtime/config hash changes without an intervention record.

Operational invalidation is about execution trust. It does not by itself prove
or disprove alpha.

### Alpha-decay review

Use the monitor only after its registered minimum bars are available. A review
is required when either:

- monitor status is `decay` at two consecutive weekly evaluations; or
- the monitor Sharpe z-score is below `-2` after the minimum-bar threshold.

A decay review may conclude continue, insufficient evidence, or stop. It must
not scale up.

### Who may stop or scale

- The automated worker may halt or block execution for safety invariants, but
  may not scale capital or venue.
- Devin may stop a paper bot only for operational safety, registered completion,
  or an owner-approved cleanup. The stop must be recorded as an intervention.
- Only Lam may approve scaling capital, changing venue, opening testnet/mainnet
  exposure, overriding an abort, or treating forward evidence as sufficient for
  the next gate.
- No one may open H1/H2/H3 holdout artifacts unless Lam explicitly says
  `mở holdout` for that artifact.

## 9. Interventions and gaps

Every stop, start, relink, config edit, deployment/runtime-policy change, manual
order affecting shared balances, halt/resume, database repair, or evidence-window
reset is an intervention. Record actor, UTC timestamp, reason, before/after hash
or state where applicable, and whether the evidence window is split or invalidated.
Deploying the account-level hedge cap or changing `max_hedge_margin_pct` is such
a runtime-risk intervention. Existing hedges are grandfathered; only new hedge
opens are constrained, so reports must state when cap headroom was already
consumed by pre-existing margin.

Incomplete bars are excluded. Gaps split the contiguous window; never fill them
with synthetic candles. After a gap, use the newest contiguous segment and state
what was excluded. Risk exits remain in realized PnL but are counted separately
from signal decisions. Manual interventions contaminate only the portion they
can be shown to affect; if that portion cannot be bounded, the whole window is
operationally invalid.

## 10. Older WF single-coin paper bots

The older `WF ...` single-coin comparison remains on its existing schedule
through the final 2026-12-22 run. That final run must complete the already
registered fixed-parameter backtest comparison, then close the comparison.

After closure, those bots are exploratory evidence only unless their linked
research independently passes the current registered gate. In particular, the
1m bots cannot support full PnL validation without a registered 1m backtest;
their comparison is signal-count only. Do not restart or repurpose them as part
of J1/R2b forward validation.

## 11. Report template

Each weekly or final report must use this structure:

```text
Window: start/end UTC, runtime policy version, config hash, interventions
Data quality: closed bars, gaps, missing funding/marks, excluded segments
Decision sample: scheduled opportunities, valid opportunities, stand-asides
Execution: intents, fills, partials, rejects, duplicates, parity misses/extras
Attribution: net return, beta context, comparator delta, fees, funding,
             slippage/execution noise, risk-exit contribution, residual
Risk: reduce-only episodes, blocks, stale/missing inputs, invariant failures
Conclusion: supportive_operational_evidence | insufficient_evidence |
            operationally_invalid | decay_review_required
Scaling: none authorized / separate owner decision required
```

The conclusion vocabulary is deliberate. `supportive_operational_evidence` is
not research approval and not live-readiness.
