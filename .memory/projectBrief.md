# Project brief

QuantTrading lets maintainers and users evaluate target-position strategies and experiment with virtual funds. Its capabilities are:

1. [Offline backtester](../docs/prd/backtester.md): run reproducible OHLC + signal simulations from a local CSV and inspect the generated reports.
2. [Synthetic paper replay](../docs/prd/synthetic-paper.md): exercise durable candle-event delivery, idempotent strategy processing and paper execution with fixture-derived data.
3. [Admin dashboard](../docs/prd/dashboard-auth.md): sign in and inspect SYNTH and historical Binance Spot coin backtests through a same-origin web interface.
4. [Market data and manual paper trading](../docs/prd/paper-trading.md): read Binance Spot public candles and submit virtual MARKET/LIMIT orders against real prices.
5. [Knowledge library and advisory RAG](../docs/prd/knowledge-rag.md): ingest public research pages with Firecrawl and answer from cited pgvector/Vertex retrieval.

The canonical offline engine remains SYNTH-only; dashboard coin backtests simulate public historical candles without exchange execution. Knowledge answers are read-only and cannot affect paper orders, bots, or risk controls. Binance Spot testnet orders are opt-in behind risk guardrails (ADR 012). Opt-in capped manual mainnet orders and capped walk-forward-approved mainnet bots exist behind ADR 013/017/020 controls, while production remains configuration-controlled; rotation/composite live trading, billing and public account registration are not implemented. The AWS hosting recipe is not a deployment.
