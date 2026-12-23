# ADR 038: Rotation runtime delta targets and reduce-only risk binding

Date: 2026-12-20

## Status

Accepted

## Context

ADR 023 and the step-2 portfolio research path can allocate a rotation book by
target weight, including mean-variance weights, portfolio caps and a shared
VaR/CVaR/stress gate. Before this change the paper/testnet runtime still treated
membership in the target set as the decision: a symbol not already held received
a full target-weight buy and a symbol leaving the target was sold, but an
existing position was never increased or trimmed toward its new target. The
runtime therefore could not faithfully replay partial rebalances, allocation
fallbacks or risk reductions.

## Decision

### Total-budget target semantics

For rotation bots, `order_notional_usdt` is the fixed rotation budget base. A
target weight `w` means a target Spot notional of `w * order_notional_usdt`.
This fixed capital base is deliberate operator semantics; it is not a live
equity curve and does not compound profits automatically.

Rotation decisions compare current holdings at the decision close with target
notional and emit delta intents:

- positive delta: BUY increase or new entry;
- negative delta: SELL trim or full exit;
- zero delta: no intent.

The existing intent identity `(bot, exchange, market, symbol, timeframe, candle,
action)` remains the idempotency boundary, so one candle can have only one leg
of each action for a symbol. Intents additionally persist `target_notional` and
`policy_version`. Order quantity is recalculated from actual holdings and free
balances at execution time, which makes partial fills and restart recovery
correct without trusting the quantity imagined at decision time.

### Mean-variance runtime allocation

Runtime rotation selection uses the same constrained allocator as research when
`allocation=mean_variance`: trailing contiguous close returns, previous weights,
the configured top-k/risk aversion and the shared per-symbol/total/turnover
caps. Allocator fallback keeps existing exposure capped instead of inventing a
new allocation. Missing allocator history is fail-closed for increases: current
positions may be held or reduced, but no new target increase is generated.
Policy breadth skips preserve current positions and leave an operator-visible
reason in bot state.

### Reduce-only risk overlay

When a risk gate is configured, the shared portfolio-risk snapshot is evaluated
at rebalance and again immediately before submitting a rotation BUY. Missing or
stale close history, missing marks for held symbols, an invalid snapshot, a
binding VaR/CVaR/stress limit, or allocator fallback make the book reduce-only:
BUY increases are blocked while trims and exits remain allowed. Pending rotation
BUY targets are included in the pre-submit projected portfolio so independently
acceptable orders cannot combine into an unassessed exposure increase.

Risk reductions may be created between scheduled rebalances when the overlay is
reduce-only. They use the audit detail `rotation_risk`, do not change the
rebalance clock, and are counted by the monitor as risk exits rather than alpha
decision mismatches. Manual override, halt and operator order behavior stay
outside the strategy decision path.

### Decision-parity monitoring

The decay monitor keeps two shadows separate. Research performance metrics still
come from the compounding walk-forward simulation. Spot decision parity instead
uses a fixed-budget runtime shadow: it replays the same delta/risk decision
logic against stored candles and advances positions from observed placed
rotation intents, using exact paper filled quantities when the order row is
available and the persisted target notional only as a direct-call fallback.
Hedge-action parity continues to use the research simulation
because the hedge is itself a research-policy construct. This prevents the
intentional fixed-budget trims from being misreported as execution drift.

### Research binding

Rotation bot creation and restart-time relinking verify typed manifest
provenance when present: data fingerprint v2, policy version, freeze hash and
frozen-parameter hash. Matching provenance and the runtime budget semantics are
stored in bot state together with target weights, effective post-risk targets,
target notionals, allocation/risk diagnostics and the runtime policy version, so
an operator can inspect API bot responses without reading database rows. These
runtime diagnostics are explicitly labelled `operational_observation`; they are
execution evidence, not a new research approval.

Venue `live` remains refused for rotation. This ADR changes paper and testnet
execution only; it does not authorize mainnet rotation or open holdout data.

## Consequences

- Runtime rotation can now increase, trim, exit and enter positions toward
  target notionals instead of only acting on set membership.
- Risk-invalid or binding states cannot increase exposure; stale or incomplete
  inputs fail closed.
- Operator diagnostics are visible in the bot API state, while intent rows carry
  target/policy provenance for audit.
- The fixed budget base can diverge from realized equity over time. Changing
  that semantics requires a separate explicitly registered policy.
- Monitor spot parity measures the runtime fixed-budget policy rather than
  confusing it with compounding research equity performance.
- Composite factor rotation remains outside this runtime layer and requires its
  own frozen component-weight admission design before it can be attached.

## Amendment (2026-12-23): freshness of risk close history

The risk overlay accepts a close-return matrix only when every configured
symbol has the required contiguous trailing window ending at the required bar.
At a rebalance or mid-period risk check that bar is the decision candle;
immediately before a BUY it is the newest candle that should be closed at the
execution time. Uniformly old but internally aligned history is therefore
`missing_close_history` and reduce-only, not a valid risk snapshot.
