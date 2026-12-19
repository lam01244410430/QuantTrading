# ADR 035: Factor-panel ICIR and time-dependent inference

## Status

Implemented for the Q7-A research foundation. It defines measurement code only;
no discovery result has been produced and no factor has been selected.

## Context

The Quant upgrade plan requires ten pre-registered factor hypotheses to be
measured on the same cross-sectional clock. The existing `study()` endpoint is
useful for interactive research, but its request schema, split handling and
non-overlapping simplification do not represent the exact Q7-A panel protocol:
signed directional IC, ICIR on a three-day grid, Newey–West dependence,
Benjamini–Hochberg discovery correction and Holm confirmation correction across
the full hypothesis family.

## Decision

- Add `alpha_study.study_factor_panel(series, hypotheses, segments, *, horizon)`
  as an offline entry point independent of the API request schema. It accepts
  multiple half-open UTC/index segments so discovery, OOS and future holdout
  measurements can be produced by callers with different data-access rights.
- The forward label remains `O[t+h+1] / O[t+1] - 1`; the final `h+1` positions
  of every segment are excluded. A cross-sectional IC is measured only when at
  least the configured minimum number of symbols has finite feature/label pairs.
  Constant vectors are missing observations, not zero IC.
- Factor direction is fixed by the hypothesis. `low` hypotheses multiply IC by
  −1 before all directional statistics. Raw unsigned IC remains in the report as
  a diagnostic.
- The effective sample uses grid positions `start + horizon*k`. Missing grid
  observations remain holes. Newey–West autocovariances pair only observations
  exactly the requested number of grid steps apart; observations are never
  compressed across holes, segment boundaries, fold boundaries or embargoes.
- ICIR is `mean(signed IC) / sample_std(signed IC)` on that grid and is not
  annualized. HAC inference uses the registered Bartlett/Newey–West long-run
  variance. Non-positive or non-finite long-run variance, zero variance and
  insufficient samples leave statistics undefined.
- `holm_adjusted` implements the registered Holm correction with undefined
  p-values treated as worst-case 1. `benjamini_hochberg` remains the discovery
  correction. `select_discovery_factors` implements only the deterministic
  pre-registered family winner/ranking/cap rule; it does not alter signs,
  drop failed factors after confirmation or widen the grid.

## Consequences

- Q7-A can produce a complete ten-row table with raw/signed IC, ICIR, coverage,
  effective sample sizes, spread, HAC t/p, BH q-values and Holm-adjusted values
  from one snapshot fingerprint.
- Existing `study()` behavior and API schemas are unchanged.
- The implementation does not execute the registered batch, select real factors,
  open H1 or change any trading/research gate. Those actions require the ledger
  and preregistration artifact flow.
