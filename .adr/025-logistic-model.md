# ADR 025: Logistic model signal (alpha roadmap A4)

## Status

Accepted.

## Context

A3 (ADR 024) combines A1 features linearly with weights from per-feature ICs.
A4 asks whether a fitted model does better: an L2-regularised logistic
regression on the same z-scored features, predicting the sign of the forward
return, trained only inside purged and embargoed walk-forward train windows.
A3 on the same features is its benchmark. Single coin, long only, spot only.

## Decision

### Request (`logistic: LogisticStrategy` on `POST /backtests`)

| Field | Rule |
| --- | --- |
| `features` | 1–6 entries `{feature, period}`: an A1 feature and a period in its A1 range; pairs distinct. No direction: the model learns the sign. |
| `horizon` | 1–100, default 5. Label horizon h. |
| `zscore_bars` | 10–500, default 100. Rolling z-score window L, ADR 024's time-series z (sample std, all L values defined, zero deviation gives 0). |
| `l2` | Decimal string, 0.0001 … 100, at most 4 decimal places, default `"0.1"`. Penalty λ. |
| `entry` | Decimal string, 0.50 … 0.99 (2 places), default `"0.55"`. |
| `exit` | Decimal string, 0.01 … 0.99 (2 places), default `"0.50"`; `exit ≤ entry`. |

- `walk_forward` is required: a model needs a train window.
- `strategy`, `params`, `portfolio`, `rotation`, `risk_pct` and `composite`
  must be absent. SYNTH is not supported.
- `walk_forward.grid` keys may only be `zscore_bars` (values 10–500).
  λ is fixed per request; trying several λ means several runs.
- Train length: `longest = max(periods) + max(zscore_bars grid) − 1`;
  `train_bars ≥ 2 × longest + 2 × horizon + 2`.
- Budget: `candidates × folds × train_bars ≤ 125,000`, as for the A3 single
  coin.

### Inputs and labels

- `x(t)` = the z-scores `z_1(t) … z_p(t)` of the features (ADR 024), defined
  when every one is.
- Forward return `r(t) = open(t + 1 + h) / open(t + 1) − 1` (A1's convention);
  label `y(t) = 1` if `r(t) > 0`, else 0.

### Purge and embargo

For a fold with train window `[a, b)`, the training samples are the bars
`a ≤ t ≤ b − 2h − 2` with `x(t)` and `y(t)` defined.

- **Purge:** a label reads opens up to `t + 1 + h`; `t ≤ b − h − 2` keeps them
  inside the window.
- **Embargo:** a further h bars are dropped before the window's end, so the
  last label ends h bars before the test window starts:
  `t + 1 + h ≤ b − h − 1`.
- The model therefore depends only on bars `< b − h` (features at bars ≤
  `b − 2h − 2`, opens up to `b − h − 1`). Changing any bar `≥ b − h` does not
  change the fold's model.

### Fit

Minimise, over intercept β₀ and coefficients β = (β₁ … β_p),

```
J(β₀, β) = (1/n) Σ_t [ −y log σ(η) − (1 − y) log(1 − σ(η)) ] + (λ/2) ‖β‖²,
η = β₀ + β · x(t)
```

The intercept is not penalised. Newton's method from zero, at most 50
iterations, stopping when every |Δ| < 1e-10. λ > 0 makes J strictly convex, so
the minimiser is unique, also when the classes are separable.

A fold has **no model** when it has fewer than `2 × (p + 1)` samples or only
one class among them. A fold without a model behaves like an A3 fold with no
positive IC: it opens nothing and closes an open position at its first
decision in its test window (fold membership by fill bar, ADR 014).

Each grid candidate is fitted once per fold. The candidate's in-sample
simulation trades the fold's own train window with that fitted model, and the
candidate is chosen by `walk_forward.walk_forward`'s objective and tie rule.
That in-sample result is optimistic by construction (the model saw those
labels); the efficiency ratio shows how much.

### Trading rule

`prob(t) = σ(β₀ + β · x(t))`, using the fold's model. At the close of bar t:
when flat and `prob(t) > entry`, BUY; when long and `prob(t) < exit` or prob
is undefined, SELL; otherwise hold. Fills are `simulate_coin`'s through
`decide_at`, as in ADR 024.

### Output (`BacktestResult.logistic: LogisticReport`)

- `features`, `horizon`, `l2`.
- `folds`: one entry per walk-forward fold:
  `{test_start, train_samples, positive_rate, intercept, coefficients,
  test_samples, test_accuracy, test_log_loss}`. `positive_rate` is the share
  of `y = 1` among the train samples (null with no samples). `intercept` and
  `coefficients` (one per feature, in request order) are null when the fold
  has no model.
- Test diagnostics use the test bars t whose fill-bar fold is this fold, the
  fold has a model, prob(t) is defined and y(t) is defined (labels may read
  opens past the test window; they are reporting only and never reach a
  decision). `test_accuracy` is the share with `(prob > 0.5) = y`;
  `test_log_loss` is the mean log-loss, with prob clipped to
  [1e-12, 1 − 1e-12]. Both are null without samples.
- Pooled over every fold's test samples: `test_samples`, `test_accuracy`,
  `test_log_loss`, and `baseline_log_loss`: the mean log-loss of predicting
  each fold's `positive_rate` for its test samples (clipped the same way).
  The model has out-of-sample skill on these labels only when
  `test_log_loss < baseline_log_loss`.
- Decimal strings at 6 places, `ROUND_HALF_EVEN`.

Q3 robustness counts the grid candidates as trials. Logistic runs cannot be
linked to bots (`research_mismatch`); A6 decides how they reach paper bots.

## Consequences

- The fit uses NumPy (float64), already pinned through pgvector and now a
  direct dependency. Results are deterministic for a given build; there is
  no random state.
- A model fitted on z-scores with an intercept can learn a long-only bias
  (`positive_rate`), so an all-long result can come from drift alone; the
  baseline log-loss is reported for that reason.
- Compare with an A3 composite on the same features and `ic_horizon = h` to
  judge whether the model adds anything beyond IC weights.
