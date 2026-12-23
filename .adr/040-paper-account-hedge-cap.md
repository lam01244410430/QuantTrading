# ADR 040: Paper account-level hedge margin cap

Date: 2026-12-20

## Status

Accepted

## Context

Paper rotation hedges share one paper account even when they belong to separate
bots. Before this change each hedge open was sized only from that bot's own
`order_notional_usdt` budget and shared free USDT. Two bots could therefore lock
concurrent hedge margin far above the hedge fraction intended for either bot.
The forward-validation deployment in December 2026 exposed exactly that
concentration: one current hedge had been opened before the per-bot capital cap,
so the two J1 hedge positions together locked more than 40% of paper account
equity. That concentration also makes cross-bot forward evidence harder to
interpret because one hedge can consume cash needed by the other arms.

A resize or forced close of existing positions would mutate the registered
forward-validation evidence window. It would also silently change frozen bot
policy. The control must therefore prevent additional concentration without
rewriting existing positions or pretending that they complied with a policy that
did not exist when they opened.

## Decision

### Account-level cap

Paper risk settings carry `max_hedge_margin_pct`, defaulting to 25 and bounded
above 0 and at most 100. For one paper account owner, a new hedge open is
rejected when:

```text
open hedge margin across all that owner's rotation bots
+ candidate hedge margin
> paper account equity * max_hedge_margin_pct / 100
```

Open hedge margin means the immutable margin/notional booked in each open paper
hedge state. Paper account equity uses the same free-plus-locked account equity
semantics as the existing paper risk controls: USDT at face value plus non-USDT
holdings marked at their latest stored close.

The gate runs inside hedge execution after the shared balance rows visible to
the initial scan are locked and while the owner's risk-settings row is locked.
Because every hedge execution locks the same shared balance rows first,
concurrent opens are serialized before the aggregate margin check. A first spot
buy can insert a new asset row after that scan starts, so once the shared risk
row is held the execution refreshes the balance snapshot with a plain read
rather than `FOR UPDATE`: locking a newly discovered asset after already
holding USDT would invert asset lock order and can deadlock. Spot-order fills
are applied only while the same risk row is held, so they cannot commit
underneath that post-lock snapshot; the read itself is one consistent statement
snapshot. Unknown or malformed open-hedge state makes the aggregate impossible
to assess and fails closed.

### Existing positions and rejection behavior

Existing hedges are grandfathered: this ADR neither resizes nor closes them.
The cap applies only when a new hedge open is about to be booked. A blocked
open is rejected as `account_hedge_cap`; the candidate is never scaled down to
fit. Scaling would create an execution size absent from the frozen rotation
configuration and would make research/runtime attribution ambiguous.

Hedge close, stop, reclaim, funding accrual and manual halt behavior are
unchanged. Once legacy margin is released, future opens must satisfy the cap.

### Operator visibility and intervention audit

`GET /api/v1/paper/risk` exposes the configured `max_hedge_margin_pct` plus the
current aggregate `hedge_margin_usdt` and `hedge_margin_pct`. Aggregate fields
are null when the state cannot be assessed safely. `PUT /api/v1/paper/risk`
requires the hedge cap explicitly so an older client cannot accidentally reset
it by omission. An effective change to any paper risk limit writes a
`paper.risk.update` audit row with before/after values for only the changed
fields and marks the evidence window as split under the forward-validation
intervention protocol.

This is an operational paper-account control only. It is not research approval,
does not validate the hedge alpha, and does not authorize live or mainnet hedge
execution.

## Consequences

- Multiple paper bots can no longer combine new hedge margin beyond the
  configured account-level cap.
- Existing over-cap legacy hedges remain untouched, but they consume cap headroom
  and can cause all new hedge opens to be rejected until they close.
- Operators can inspect aggregate hedge concentration in the paper risk status
  and Trade risk panel.
- Deploying or changing the cap is a forward-validation intervention and must be
  assessed against ADR 039 before treating evidence before and after the change
  as one continuous window.
