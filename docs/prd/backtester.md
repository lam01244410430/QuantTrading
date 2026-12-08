# Offline backtester

**Goal:** Let a user run a repeatable simulation from one local OHLC + target-position signal CSV, with no network or service setup.

The authenticated dashboard also supports historical strategy simulations on
closed Binance Spot candles for the ten allowlisted `*USDT` pairs. These
paper-only runs use the server-side SMA-cross, RSI-reversion, MA-deviation or consensus signals, fill
at the next candle open, and report performance metrics. They do not submit
exchange orders. The canonical CLI and `quanttrading/` engine remain unchanged.

- Run `make demo` or `python -m quanttrading.backtest <local.csv> --out <dir> [--html]`. The CLI accepts at least two strictly increasing UTC bars for one symbol, using the exact header and number format in the [usage guide](../usage.md).
- A close signal of 1 targets long; 0 targets flat. Apply a changed target at the next bar's open. The final signal never executes. Buy only if cash covers price and fee; no shorting, leverage, slippage or partial fills. Mark remaining units at the final close instead of forcing a sell.
- Contract defaults: capital `10000.00`, position size `50`, fee rate `0.001`. Fees round half up to cents.
- Coin backtests use allocation percent (1–100, default 100); `position_size`
  is ignored. The worker loads at most 1000 closed Binance Spot candles and
  requires enough history for strategy warmup plus two bars. Metrics include
  return, buy-and-hold return, annualized Sharpe, max drawdown percent,
  round-trip win rate, round trips and exposure.
- Non-SYNTH runs whose loaded coverage contains missing intervals fail with
  `data_gap` instead of simulating across them. This includes date-range and
  aligned portfolio gaps. The default no-range single-coin load uses its
  newest contiguous stretch; SYNTH behavior is unchanged.
- On success, produce `fills.csv`, `equity.csv` and `summary.json`; `--html` adds
  a standalone report with an Assumptions section covering slippage, fee
  rounding, next-open fills and no forced liquidation (with an unrealized-
  position label when applicable). A rejected run produces diagnostics rather
  than partial simulation outputs (see [exit and I/O behavior](../usage.md#exit-statuses-and-errors)).

**Implementation and checks:** `quanttrading/`, `fixtures/fixture_v1_basic.csv`, and `tests/` (including deterministic expected outputs and offline scope). The dashboard worker reuses the engine, but the CLI does not depend on the dashboard.
