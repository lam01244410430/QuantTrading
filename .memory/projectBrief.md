# Project brief

QuantTrading lets maintainers and users evaluate simple target-position strategies without connecting to markets or risking capital. Its three current capabilities are:

1. [Offline backtester](../docs/prd/backtester.md): run reproducible OHLC + signal simulations from a local CSV and inspect the generated reports.
2. [Synthetic paper replay](../docs/prd/synthetic-paper.md): exercise durable candle-event delivery, idempotent strategy processing and paper execution with fixture-derived data.
3. [Admin dashboard](../docs/prd/dashboard-auth.md): sign in and inspect synthetic candles and queued backtest results through a same-origin web interface.

No broker or exchange connectivity, live orders, exchange keys, billing or public account registration is implemented. The AWS hosting recipe is not a deployment.
