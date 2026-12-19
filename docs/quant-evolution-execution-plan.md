# Quant evolution execution plan

**Date:** 2026-12-20  
**Status:** operational plan; research choices remain governed by
[the Quant upgrade plan](plan-quant-upgrade.md) and its pre-registration artifacts.

This plan turns the current repository review into ordered implementation work. It
is not permission to open a holdout, create a live bot, place a real-money order,
or relax a research gate. The production venue remains testnet/paper unless the
owner makes a separate explicit decision.

## 0. Current baseline

- `main` is `4af191c`; production runs the same revision and current main CI is green.
- Round 6 is the first offline research round whose registered candidates passed
  all four criteria, but it is still offline evidence with wide confidence intervals.
- Mean-variance allocation, policy caps, portfolio risk primitives, paper hedge
  execution, decay monitoring, execution-cost calibration and Telegram reporting
  are already merged.
- The upgrade plan and round-3 audit documents existed only on unmerged branches;
  this consolidation PR makes them part of the auditable mainline.
- The critical missing piece is Q7-A: the factor-alpha evidence chain that decides
  whether the newer portfolio and risk machinery has a justified alpha input.

## 1. Workstream A — audit consolidation and repository hygiene

### Goal

Make the research trail reconstructable from `main` alone before new trials start.

### Scope

1. Add `docs/plan-quant-upgrade.md`, `docs/plan-quant-upgrade-v1-codex.md`,
   `docs/plan-quant-upgrade-review-v2.md`, `docs/research-deflated-sharpe-plan-round3.md`
   and `docs/research-deflated-sharpe-results-round3.md`.
2. Correct stale implementation status in `docs/roadmap-live.md` without changing
   the historical plan text.
3. Refresh `.memory/` and `logs/session-history.md` in the same PR.
4. After the PR merges, delete only branches confirmed merged or intentionally
   superseded. Keep research backup branches until their disposition is recorded.

### Acceptance criteria

- Round 3 R5–R10 results referenced by `research/deflated-sharpe-2026-12/summary.json`
  have their plan and result documents on `main`.
- The final Quant upgrade plan, including Lam's eight decisions, is on `main`.
- No research data, result JSON, code logic, gate, bot or deployment setting changes.
- Markdown links used by the new documents resolve within the repository.

### Verification

```bash
python - <<'PY'
from pathlib import Path
for path in [
    'docs/plan-quant-upgrade.md',
    'docs/research-deflated-sharpe-plan-round3.md',
    'docs/research-deflated-sharpe-results-round3.md',
    'docs/quant-evolution-execution-plan.md',
]:
    assert Path(path).exists(), path
print('docs-present')
PY

git diff --check
```

## 2. Workstream B — Q7-A factor-alpha foundation

### Goal

Implement the machinery needed to prepare and freeze Q7-A without looking at the
future holdout. This is the critical path for the 2026-12-31 freeze checkpoint.

### Planned PRs

1. **B1 — research data snapshot and fingerprint v2**
   - Add `backend/research_data.py` for paginated Binance Spot kline ingestion,
     funding-archive/public-source metadata, deterministic serialization, validation
     and fingerprinting.
   - Enforce closed bars, UTC half-open ranges, finite positive OHLC, volume and
     taker-buy consistency, duplicate/conflict detection, coverage at both edges,
     and explicit missing-data states.
   - Add fingerprint v2 covering symbol order, timestamps, OHLCV, taker-buy volume,
     funding prints, source, schema version and window.
   - Add `backend/tests/test_research_data.py`.

2. **B2 — factor panel statistics**
   - Add `study_factor_panel` to `backend/alpha_study.py` while keeping the existing
     `study()` behavior compatible.
   - Emit raw IC, signed IC, ICIR, `n_all`, `n_eff`, coverage, symbol breadth,
     hit rate, spread, HAC/Newey-West t statistic, p-value and multiple-testing
     adjusted p-value per hypothesis/segment.
   - Implement the exact registered label `O[t+h+1] / O[t+1] - 1`, the three-day
     non-overlapping grid, minimum 8/10 symbol breadth, no cross-fold HAC pairs,
     and explicit undefined states.
   - Extend `backend/tests/test_alpha_study.py`.

3. **B3 — ledger and preregistration artifact**
   - Add an append-only local ledger format under `research/quant-upgrade/`, with
     `reserved/started/completed/failed/blocked` states, configuration hashes and
     before/after trial counts.
   - Create `docs/research-quant-upgrade-registration.md` from the approved plan,
     including Lam's decisions and the rule that Lam explicitly opens H1-H3.
   - Do not count or evaluate any candidate before the registration file and
     snapshot fingerprint are committed.

### Explicit non-goals

- No F14-F17 branch merge and no additional factors.
- No grid widening, sign flipping or candidate selection after looking at OOS/H1.
- No opening of H1. H1 remains locked until Lam says “mở holdout”.

### Acceptance criteria

- A one-command `prepare` stage can build or validate the snapshot without network
  credentials and produces deterministic hashes.
- Mutating one funding/taker value changes fingerprint v2.
- Missing funding is represented as missing evidence, not zero-filled.
- Factor-panel unit tests cover ties, zero variance, missing breadth, embargoed
  labels, HAC lag boundaries and reproducibility.
- Ledger retry with the same configuration hash does not increase `N`.

## 3. Workstream C — rotation freeze/evaluate separation

### Goal

Make multi-symbol research freezable before holdout data is supplied, while keeping
the existing continuous OOS rotation semantics.

### Scope

1. Add `freeze_rotation_lab(series, *, rotation, search, costs)` to
   `backend/research_lab.py`.
   - Accept only the pre-holdout prefix.
   - Run walk-forward selection and return the selected frozen tuple, manifest
     inputs and a serializable `FrozenRotationLab` artifact.
   - Record train/test clock, rebalance anchor/phase, comparator configuration,
     policy version and input fingerprints.
2. Add `evaluate_rotation_holdout(series, *, frozen, start, end)`.
   - Verify prefix hashes before evaluation.
   - Run exactly one frozen tuple once.
   - Start accounting at the holdout start and never reselect parameters.
3. Add runner stages in `scripts/research_quant_upgrade.py`: `prepare`, `freeze`,
   `evaluate`.
4. Extend `backend/manifest.py` so fingerprint v2 and policy/freeze metadata are
   part of admission verification rather than unauthenticated `extra` text.

### Acceptance criteria

- Data after the freeze point cannot alter the frozen artifact.
- Evaluating with a mismatched prefix hash fails closed.
- A retry of the same freeze is byte-identical and does not consume another trial.
- Comparator R2b-60 uses the same fold clock and records its rebalance phase.
- No bot is created or started by this workstream.

## 4. Workstream D — rotation runtime fidelity

### Goal

Close the gap between portfolio/risk research and what paper/testnet bots can
actually execute. This must land before Q7-P/Q7-R is considered operationally
meaningful.

### Planned PRs

1. **D1 — delta-aware rotation intents**
   - Extend rotation decision logic to compare current quantities/weights with
     target weights instead of only membership in the selected set.
   - Emit SELL reduction, BUY increase, full exit and new-entry intents with a
     deterministic quantity or budget delta and policy version.
   - Preserve intent idempotency by candle, action, symbol and leg; do not duplicate
     unsettled intents.
   - Handle partial fills using actual holdings at execution time.

2. **D2 — risk-aware reduce-only execution**
   - Evaluate the shared portfolio-risk snapshot at rebalance and before submit.
   - When risk is invalid or limits bind, prevent exposure increases and generate
     reduce-only adjustments where the registered policy requires them.
   - Keep manual override and halt behavior outside the strategy path.
   - Cover stale snapshots, missing marks, pending BUYs, partial fills and restart
     recovery in tests.

3. **D3 — admission and audit binding**
   - Bind allocation, risk gate, policy version, frozen research hash and budget
     semantics into research admission.
   - Expose operator-visible mismatch reasons in bot/monitor responses.
   - Keep venue `live` refused for rotation.

### Acceptance criteria

- Given the same candles and fills, runtime target changes match the replay within
  the documented rounding/filter tolerance.
- A symbol remaining selected but underweight can receive a top-up intent.
- A symbol remaining selected but overweight can receive a reduction intent.
- A risk-invalid state cannot increase exposure.
- No order is duplicated after retry, restart or repeated candle delivery.
- Rotation remains unavailable on mainnet.

## 5. Workstream E — forward-validation governance for J1/R2b

Implemented protocol: [ADR 039](../.adr/039-forward-validation-protocol.md) and
[forward-validation protocol](forward-validation-protocol.md).

### Goal

Turn the existing paper bots into evidence without confusing small-sample profit
with validation.

### Scope

1. Write a forward-validation protocol stating:
   - bot identity, frozen config hash, start timestamp, comparator, minimum bars,
     minimum fills/decision opportunities, maximum evaluation horizon, decay/abort
     criteria and exactly who may stop or scale a bot;
   - separation of execution health from alpha evidence;
   - treatment of incomplete bars, gaps, risk exits and manual interventions.
2. Keep the existing J1/R2b paper bots unchanged while the protocol is drafted.
3. Use the decay monitor and account journal as data sources; do not add live bots.
4. After 2026-12-22, close the older WF single-coin comparison as already scheduled
   and classify those bots as exploratory evidence unless their linked research
   independently passes the current gate.

### Acceptance criteria

- A future reader can tell whether “bot made money” was alpha, execution noise,
  market beta, fees, funding, or too few observations.
- No scaling decision is derived from fewer than the registered number of bars or
  decision opportunities.
- Any stop/start/relink is recorded as an intervention, not silently omitted.

## 6. Workstream F — operator visibility and documentation cleanup

Implemented documentation cleanup after the ADR 038/039 contract layer: roadmap
and Vietnamese beginner documentation now distinguish operational rotation
diagnostics from research approval, and the duplicate ADR 017 files carry
stable-filename disambiguation notes. Runtime allocation/risk diagnostics remain
API-first; no new visual UI is added until the response contract is deployed and
stable.

### Goal

Make already-merged portfolio/risk behavior inspectable without implying that it is
research-approved.

### Scope

1. Surface allocation/risk diagnostics in API responses first; add UI only after
   the response contract is stable.
2. Update Vietnamese beginner documentation and roadmap status after the runtime
   contract lands.
3. Resolve documentation inconsistencies such as duplicate ADR numbering only in a
   separate documentation PR, because renumbering ADRs can break external references.

### Acceptance criteria

- The UI or API labels diagnostics as observational unless a frozen research artifact
  has approved them.
- No unreviewed backend behavior is exposed merely because the UI exists.

## 7. Execution order and dependencies

| Order | PR/workstream | Depends on | Can merge alone? |
| --- | --- | --- | --- |
| 1 | A — audit consolidation | none | yes |
| 2 | B1 — snapshot/fingerprint | A | yes |
| 3 | B2 — factor panel statistics | B1 for exact input contract, otherwise reviewable independently | yes |
| 4 | B3 — ledger/preregistration | A, B1 design | yes, but does not authorize evaluation |
| 5 | C — freeze/evaluate split | B1, B3 | yes |
| 6 | D1 — delta-aware runtime | C contract for policy/version metadata | yes |
| 7 | D2 — risk-aware execution | D1 and existing portfolio risk module | yes |
| 8 | D3 — admission/audit binding | C and D1/D2 | yes |
| 9 | E — forward-validation protocol | A; can be drafted in parallel | yes |
| 10 | F — visibility/docs | D3 or stable backend contract | yes |

Parallelism is allowed only where files do not overlap. Research evaluation must
not start merely because implementation PRs have merged.

## 8. Shared verification matrix

Every code PR runs the narrowest relevant tests first, then broader checks before
merge when the affected layer warrants them:

```bash
.venv/bin/python -m pytest backend/tests/test_research_data.py
.venv/bin/python -m pytest backend/tests/test_alpha_study.py
.venv/bin/python -m pytest backend/tests/test_research_lab.py backend/tests/test_manifest.py
.venv/bin/python -m pytest backend/tests/test_rotation.py backend/tests/test_rotation_bots.py
.venv/bin/python -m pytest
cd web && npm run typecheck && npm test && npm run build
ruff check backend scripts
git diff --check
```

Some Compose-dependent tests may be skipped outside the full Compose environment;
the PR must disclose actual pass/skip/error counts rather than implying full coverage.

## 9. Stop conditions

Stop and report instead of continuing when any of these occurs:

- a holdout artifact is missing, opened early, or cannot be hash-verified;
- research input coverage or provenance is insufficient;
- a result is needed to choose a configuration but was produced before registration;
- runtime execution cannot represent the frozen policy without hidden approximation;
- a test or reconciliation failure would require weakening a gate to pass;
- the owner has not explicitly approved a real-money or live-bot action.
