# ADR 034: Research snapshots and fingerprint v2

## Status

Implemented for the Q7-A data foundation. It does not register factors, evaluate
holdout data or change any existing research gate.

## Context

The Quant upgrade plan requires the ten factor trials to run on one immutable,
preflighted snapshot. Earlier offline scripts fetched usable public data, but
validation was distributed across scripts and hashes did not fully identify the
exact OHLCV/funding payload, source metadata and missing optional fields. In
particular, absent funding or taker-buy data must remain missing evidence rather
than silently becoming zero.

## Decision

- Research snapshots use schema version 2 and canonical JSON serialization.
  The fingerprint is SHA-256 over the payload before its `sha256` field is
  added. It covers the market, timeframe, half-open UTC window, ordered symbol
  list, source metadata, coverage report, canonical klines and canonical funding
  prints.
- Spot klines are validated as a complete contiguous clock for every requested
  symbol. Bars must be interval-aligned, inside the half-open window,
  positive-price, internally consistent (`low <= open/close <= high`) and
  non-negative-volume. Taker-buy volume must be within total volume when
  present.
- Exact duplicate rows collapse after canonicalization. Conflicting duplicate
  keys fail closed. Missing edge or interior bars fail closed with the symbol
  and timestamp range in the error.
- Funding prints are canonicalized separately and retain negative rates. Prints
  outside the snapshot window or conflicting duplicate prints fail closed.
  Missing funding prints and missing taker-buy volume are represented as null
  or explicit coverage counts; they are never coerced to zero.
- `backend.research_data.attach_funding_rows` is the pure no-look-ahead funding
  bucketing implementation. `backend.funding.attach_funding` now delegates to it
  after reading stored prints, preserving the existing worker/runtime output
  shape.
- Snapshot artifacts are written atomically as canonical JSON and verified on
  read by both schema invariants and the embedded fingerprint.

## Consequences

- A Q7-A preparation artifact can bind all downstream factor statistics to one
  fingerprint instead of a loose directory of independently fetched files.
- Funding archive ingestion remains the primary funding source, with public API
  pagination available as secondary input. HTTP 429 responses use bounded
  Retry-After/backoff retries; transport errors use a bounded retry budget.
- Existing runtime research behavior is unchanged apart from sharing the same
  pure funding bucketing implementation. No database migration, API schema,
  trading order or bot behavior is introduced by this decision.
