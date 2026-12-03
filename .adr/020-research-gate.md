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
- Bots list their research as `research`: the run id, out-of-sample Sharpe,
  efficiency, profitable windows and a verdict. `backend/walk_forward.py:
  verdict` is `good` when the out-of-sample Sharpe is positive, efficiency is
  at least 0.5 and more than half the windows are profitable; `bad` when the
  out-of-sample Sharpe is not positive; `weak` otherwise. The dashboard card
  uses the same rule.
- The gate warns, it does not block: a bot without research, or with a `weak`
  or `bad` verdict, still starts, and the Bots panel shows a warning on it.
  Paper and sandbox bots are for learning, including about bad parameters.
- Deleting the run sets the column to null; the bot then counts as having no
  research. Bot parameters cannot be edited, so the link cannot go stale.
- `consensus` has no walk-forward, so it refuses `research_run_id`. Mainnet
  bots are consensus only (ADR 017) and therefore always show the warning; the
  gate does not widen what may trade real money.

## Consequences

- The verdict is computed on read from the stored report, so a later change
  of the rule applies to existing bots.
- The run list is limited to the newest 100 runs; an older run cannot be
  picked in the form.
