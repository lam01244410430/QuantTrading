# Project brief

QuantTrading lets maintainers and users evaluate target-position strategies and experiment with virtual funds. Its capabilities are:

1. [Offline backtester](../docs/prd/backtester.md): run reproducible OHLC + signal simulations from a local CSV and inspect the generated reports.
2. [Synthetic paper replay](../docs/prd/synthetic-paper.md): exercise durable candle-event delivery, idempotent strategy processing and paper execution with fixture-derived data.
3. [Admin dashboard](../docs/prd/dashboard-auth.md): sign in and inspect SYNTH and historical Binance Spot coin backtests through a same-origin web interface.
4. [Market data and manual paper trading](../docs/prd/paper-trading.md): read Binance Spot public candles and submit virtual MARKET/LIMIT orders against real prices.

The canonical offline engine remains SYNTH-only; dashboard coin backtests simulate public historical candles without exchange execution. No exchange API keys, signed endpoints, live/testnet orders, billing or public account registration are implemented. The AWS hosting recipe is not a deployment.
