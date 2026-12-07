# Sandbox training

The administrator dashboard at `/training` is read-only. Training is off by
default. On an authorized sandbox deployment set `QT_TRAINING_ENABLED=1` and
`QT_EXCHANGE_MODE=testnet`. Choose `QT_BINANCE_SANDBOX=demo` for Binance Demo
Trading keys or `testnet` for Spot Testnet keys. Training uses the shared
`QT_BINANCE_TESTNET_API_KEY` and `QT_BINANCE_TESTNET_API_SECRET` only; it never
loads a per-user or mainnet key. Use the dedicated sandbox account for training
and avoid placing manual orders there. Leave training disabled during account
or environment changes and while resolving sandbox reset discrepancies.

The AWS deploy script renders training variables from Secrets Manager and
supports [host-local overrides](../deploy-aws.md#4-deploy-with-deploydeploy-awssh).
In addition to the flag, optional `QT_TRAINING_` variables
are `MAX_SYMBOLS` (40), `MIN_QUOTE_VOLUME` (100000 USDT in 24 hours),
`MAX_MIN_NOTIONAL` (25 USDT), `RISK_PCT` (1% of marked sandbox equity per entry),
`MAX_POSITIONS` (8), `STOP_ATR` (2), `TAKE_ATR` (3), and `MAX_HOURS` (48).
`QT_TRAINING_EXCLUDE_BASES` accepts comma-separated additional base asset
codes. Known stablecoins, fiat, tokenized metals and tokenized equities/ETFs
are excluded from new entries by default; existing positions still follow
the same exit rules regardless of the entry filter.
A disabled or halted executor does not submit even exits. It has no resting
protective orders: price gaps, insufficient balances, sandbox resets or outages
can prevent timely exits. The minute worker uses protective limit IOC orders,
records client IDs before sending, and reconciles a missing result before
allowing another order on the same position. Its state is account/sandbox
scoped; both the global halt and the shared-key exchange halt apply. Price and
candle data come from the selected sandbox, not the public mainnet collector.

The dashboard refreshes every 30 seconds. Open positions show the last
sandbox mark and unrealized PnL on remaining size against the proportional
entry cost (excluding future exit fees). Marks older than three minutes
are not used. The PnL total includes only marked positions. The worker
records pending order terms and individual reconciled fills; old records
without this detail are not backfilled or presented as estimated fills.
The trade screen's activity tabs show sandbox and training rows for the
selected chart symbol, while the existing exchange panel remains aggregate.
The tabs keep training positions distinct from exchange wallet balances:
positions can be a subset of the wallet, and unknown wallet cost basis is
not shown as zero. Both rows use the same fresh, selected-sandbox mark;
if the worker has no fresh snapshot the wallet mark is unavailable.

Entries rank closed 1h TA signals using bounded pair/setup weights estimated
from the most recent 500 closed trades. Every group starts near neutral and
extreme individual returns are clipped for the weight, not for journal PnL.
Every 15 minutes, the worker fetches allowlisted cryptocurrency RSS headlines
and asks Gemini via Vertex for market and relevant coin sentiment, with recent
lessons for context. Strongly negative news blocks new entries; stale or
unavailable news falls back to half-size TA-only. The model cannot place orders,
choose size or change risk settings. Stops and time exits do not call Gemini.

The journal books settled exchange fills, records actual fees by asset and
uses fill-minute USDT rates for costs in third assets. A Gemini note can replace
the deterministic Vietnamese fallback asynchronously. Demo outcomes are
training data, not evidence of future profitability.

Residuals below the sandbox minimum lot or notional at the best bid free
their training slot. Sell IOC orders use that bid as the limit price. Dust
is journaled at zero realized proceeds for the residual; the exchange balance
is not moved. A missing bid or a temporarily locked balance is not dust.
Partial fills settle independently of symbol filters; dust is evaluated
after settlement when the pair has active filters and a bid.
