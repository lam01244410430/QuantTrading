# ADR 042: Per-bot paper capital accounting

Status: accepted (2026-12-22)

## Context

All paper bots of an admin trade one shared paper account. Account equity mixes every bot, so one
bot's gain can hide another's loss, and the A6b monitor estimates per-bot results from fills only.

## Decision

- `paper_bots.capital_usdt` (migration `0038`) is each bot's own paper capital. Existing bots are
  backfilled with `order_notional_usdt`, which is already the runtime budget (ADR 038) and the hedge
  sizing base (PR #90); new bots set it from the same value.
- `GET /api/v1/paper/bots/capital` derives each bot's ledger read-only from its linked spot fills and
  its `paper_account_movements` hedge rows, marked at the latest stored 1m candle, the same mark account equity uses. Return is P&L over
  the bot's own capital.
- Nothing is netted away: overspending (`capital_exceeded`), an open hedge without its journal row
  (`hedge_journal_gap`, e.g. hedges opened before migration `0034`), unmarked holdings, and the
  account P&L no bot explains (`unattributed_pnl_usdt`) are reported explicitly.
- The shared balance, pre-trade checks, hedge cap and running orders are unchanged. Enforcing the
  capital as a hard per-bot limit is a separate decision.

## Consequences

Per-bot performance is measurable without reallocating the account. The migration only adds and
backfills a column; downgrade drops it.
