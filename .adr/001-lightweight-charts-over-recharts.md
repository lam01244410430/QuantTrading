# 001 — TradingView Lightweight Charts over Recharts

**Status:** Accepted.

**Context:** The dashboard needs OHLC candles, BUY/SELL markers at execution time, and equity/Net PnL time series.

**Decision:** Use TradingView Lightweight Charts rather than Recharts. Its financial chart types and markers match the view without building a candlestick renderer on a general-purpose chart library.

**Consequences:** Convert contract decimal strings to numbers only for plotting and keep UTC Unix seconds and fill timestamps intact. Maintain the package notice in [THIRD_PARTY_NOTICES.md](../web/THIRD_PARTY_NOTICES.md). See [TradingCharts](../web/src/components/trading-charts.tsx).
