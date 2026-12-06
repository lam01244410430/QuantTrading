# ADR 021: Separate sandbox training ledger and executor

## Status

Accepted for Binance Spot Testnet and Binance Demo Trading, disabled by default.

## Decision

Training is a separate sandbox-only ARQ workflow, not a new venue for a
`paper_bots` record. The existing manual exchange and strategy-bot paths
keep their allowlists, risk gates and walk-forward requirements. Training
discovers its instruments from the selected sandbox, uses only the shared
sandbox key, checks the global halt and mirror environment, and enforces its
own equity-based entry cap, concurrent position cap and exit rules. It
reuses the existing Binance adapter and TA functions; it does not use
public mainnet fills or a real-money adapter.

The training order ID is committed before one protective IOC submit.
Unresolved submissions are looked up by ID and are not retried. A separate
account/sandbox-scoped ledger settles actual fills and records closed-trip
lessons; it cannot create orders in the manual-order mirror. An operator
should not share the training wallet with manual sandbox orders.

Gemini is used for validated news classification and retrospective lesson
text. It does not size or execute orders. Half-size TA-only operation is
permitted on unavailable news; exits run without an LLM. Outcome-derived
weights are bounded and shrunk toward neutral for small samples.
