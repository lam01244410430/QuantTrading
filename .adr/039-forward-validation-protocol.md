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
