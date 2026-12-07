# ADR 020: Research-to-bot gate

## Status

Accepted.

## Decision

A bot may record the walk-forward run that chose its parameters
(`research_run_id` on `POST /paper/bots`, column `paper_bots.research_run_id`,
migration `0023`).

- The run must be the same user's succeeded walk-forward run of the same
  symbol, interval and strategy, with the same `risk_pct`, and the bot's
  parameters must equal the parameters chosen by the run's last window:
  those are the ones fitted on the newest data. Anything else is refused with
  `research_not_found` or `research_mismatch` (409).
- Bots list their research as `research`: the run id, verdict, approval state
  and reason, out-of-sample Sharpe, efficiency, profitable windows and fold
  count. Approval requires a `good` verdict, at least four folds and ten total
  out-of-sample fills, fee rate at least 0.001, slippage at least 5 bps, and
  both the run and its last test fold within 30 days. Rejections use
  `research_not_approved`, `research_too_few_folds`,
  `research_too_few_trades`, `research_no_costs` or `research_stale`.
- Exchange and live bots require a linked, matching, approved run both at
  creation and whenever started. Paper bots may omit research; a provided run
  must match, but its approval result does not block paper trading.
- Deleting the run sets the column to null; the bot then counts as having no
  research. Recency is rechecked at start, so an old link cannot keep a bot
  eligible indefinitely.
- `consensus` has no walk-forward, so it refuses `research_run_id`. Mainnet
  bots may use strategies with walk-forward support under amended ADR 017;
  consensus exchange/live bots remain refused with `research_required` until
  a compatible research workflow exists.

## Consequences

- Verdict and approval are computed on read from the stored report, so a later
  change of the rule applies to existing bots.
- The run list is limited to the newest 100 runs; an older run cannot be
  picked in the form.
