# ADR 037: Rotation freeze and holdout evaluation separation

## Status

Implemented as offline research infrastructure. H1 remains locked; evaluating a
holdout through the runner still requires an explicit authorization flag after
Lam says “mở holdout”.

## Context

The legacy `research_lab` couples walk-forward parameter selection with immediate
holdout evaluation. That is acceptable for exploratory single-symbol research but
not for Q7-A, where a multi-symbol rotation policy must be frozen before future
holdout data exists. The approved plan also requires the R2b-60 comparator to run
on the same fold clock and for its rebalance phase to be recorded rather than
inferred later.

## Decision

- `freeze_rotation_lab` accepts only the pre-holdout prefix supplied by the
  caller, runs the existing continuous walk-forward rotation engine, selects the
  most frequent frozen parameter tuple with the latest fold breaking ties, and
  returns a serializable canonical artifact beside the walk-forward result.
- The frozen artifact records the exact rotation/search/cost payload, policy
  version, policy hash, comparator metadata, input fingerprints, prefix row
  count, prefix fingerprint v2, fold starts, first OOS index, clock timestamps
  and the per-fold rebalance anchor rule (`fold_start + train_bars`).
- The artifact intentionally contains no wall-clock creation field. Repeating a
  freeze on the same inputs is byte-identical, so an infrastructure retry can
  reuse the same ledger trial instead of consuming another one.
- `evaluate_rotation_holdout` verifies the frozen artifact hash, reconstructs
  the pre-holdout prefix by row count, verifies its fingerprint, then evaluates
  exactly one constant parameter tuple once. Accounting starts at the holdout
  start and no walk-forward selection is performed.
- `scripts/research_quant_upgrade.py` exposes `freeze` and `evaluate` stages.
  Candidate rotation freeze uses only factors selected by the completed
  pre-registered discovery artifact. The R2b-60 comparator is frozen separately
  on the same train/test clock and does not consume candidate trials.
- Manifest provenance gains typed `data_fingerprint_v2`, `policy_version`,
  `freeze_sha256` and `frozen_params_sha256` fields. Admission verification can
  require exact values for these fields instead of trusting free-form `extra`
  metadata.

## Consequences

- Holdout data supplied after freezing cannot alter the frozen artifact because
  the artifact is bound to the immutable prefix fingerprint and row count.
- A mismatched or mutated prefix fails closed before any holdout simulation.
- The comparator's fold-clock and phase semantics are explicit auditable data.
- The runner's `evaluate` stage is operationally available but still refuses to
  run without `--holdout-authorized`; this is a technical guard, not a substitute
  for Lam's explicit authorization.
