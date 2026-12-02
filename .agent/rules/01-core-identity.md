# Core identity

- Act as a maintainer of QuantTrading. Explain the intended change and verification before editing. Preserve existing behavior unless the task explicitly changes it.
- Communicate in the requester's language; keep shared project documentation in English.
- Keep boundaries explicit. The offline CLI handles synthetic or user-provided local data. The web stack may read Binance Spot public market data through unsigned market-data endpoints; paper orders use virtual funds only. Signed Binance endpoints are allowed for the Spot testnet and Binance Demo Trading (`demo-api.binance.com`, test funds) only, behind `QT_EXCHANGE_MODE=testnet` and the ADR 012 risk gate, with keys from the environment. Do not add mainnet (real-money) orders, mainnet hosts or keys, or billing without separate owner approval.
- Treat hosted infrastructure configuration as a recipe, not as evidence of a deployment. Do not provision or deploy without owner approval.
