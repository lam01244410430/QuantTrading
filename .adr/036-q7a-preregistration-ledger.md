# ADR 036: Q7-A pre-registration artifacts and append-only trial ledger

## Status

Implemented as governance infrastructure. The artifacts can be generated and
verified, but this decision itself does not reserve, start or complete any real
batch trial.

## Context

The Quant upgrade plan continues the cumulative trial count at N=72. F01–F10
consume N=73–82 and the two Q7-A rotation configurations consume N=83–84. The
plan requires registration before measurement, append-only accounting of
`reserved/started/completed/failed/blocked`, exact configuration hashes, and a
locked H1 artifact that only Lam may open by explicitly saying “mở holdout”.

## Decision

- `backend.research_governance` defines the canonical Q7-A batch: ordered ten
  symbols, snapshot window, discovery window, ten factor hypotheses, rotation
  grid `[3, 7]`, fixed cost model, thresholds and trial numbering.
- The pre-registration artifact is canonical JSON with an embedded SHA-256 over
  the payload before the hash field. It records code version, snapshot
  fingerprint, hypotheses, selection/confirmation rules, holdout lock and trial
  table. The artifact is written atomically.
- The ledger is JSON Lines, one canonical object per line. Every entry carries
  sequence number, UTC time, prior entry hash and its own payload hash. Readers
  validate sequence and the whole hash chain before any append; corrupt history
  fails closed.
- Reservation is idempotent only for the same trial ID and exact configuration
  hash, which permits infrastructure retries without consuming a new trial.
  Reusing an ID with a different configuration is an error, not a silent reset.
- `scripts/research_quant_upgrade.py` exposes the operational stages:
  `prepare-snapshot`, `register` and `measure-discovery`. Discovery measurement
  refuses to run when the snapshot fingerprint does not match the registered
  artifact or when factor trials were not reserved first.
- H1 remains locked. No command in this implementation opens holdout data or
  treats a holdout evaluation as authorized.

## Consequences

- A future batch can demonstrate ordering: snapshot/preflight first,
  pre-registration and ledger reservation second, measurement third.
- Trial count cannot be reset by editing the script alone because completed
  artifacts and ledger entries are hash-linked to exact configurations.
- The governance layer does not guarantee social proof by itself: artifact
  timestamps and ledger custody must still be reviewed by Lam/Peter as the plan
  requires. It does provide the technical tamper-evident format needed for that
  review.

## Amendment (2026-12-20): unpublished trailing funding archive

Plan decision 2 (§7.2) requires F07/F08 to be missing evidence with p=1, kept in
the BH/Holm family, when the latest monthly funding archive is unpublished.
`measure_factor_discovery` therefore drops funding from every bar when any
symbol's last print is more than one funding interval before the snapshot end,
and records `funding_evidence={"status": "missing", "reason":
"trailing_archive_gap", "symbols": [...]}`. Interior gaps keep the per-bucket
masking. The registered Q7-A snapshot ends funding on 2026-12-01, so this rule
applies to the batch.
