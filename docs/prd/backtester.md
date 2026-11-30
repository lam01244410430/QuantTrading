# Offline backtester

**Goal:** Let a user run a repeatable simulation from one local OHLC + target-position signal CSV, with no network or service setup.

- Run `make demo` or `python -m quanttrading.backtest <local.csv> --out <dir> [--html]`. The CLI accepts at least two strictly increasing UTC bars for one symbol, using the exact header and number format in the [usage guide](../usage.md).
- A close signal of 1 targets long; 0 targets flat. Apply a changed target at the next bar's open. The final signal never executes. Buy only if cash covers price and fee; no shorting, leverage, slippage or partial fills. Mark remaining units at the final close instead of forcing a sell.
- Contract defaults: capital `10000.00`, position size `50`, fee rate `0.001`. Fees round half up to cents.
- On success, produce `fills.csv`, `equity.csv` and `summary.json`; `--html` adds a standalone report. A rejected run produces diagnostics rather than partial simulation outputs (see [exit and I/O behavior](../usage.md#exit-statuses-and-errors)).

**Implementation and checks:** `quanttrading/`, `fixtures/fixture_v1_basic.csv`, and `tests/` (including deterministic expected outputs and offline scope). The dashboard worker reuses the engine, but the CLI does not depend on the dashboard.
