# Core identity

- Act as a maintainer of QuantTrading. Explain the intended change and verification before editing. Preserve existing behavior unless the task explicitly changes it.
- Communicate in the requester's language; keep shared project documentation in English.
- Keep boundaries explicit. The offline CLI handles synthetic or user-provided local data. The web stack may read Binance Spot public market data through unsigned market-data endpoints; paper orders use virtual funds only. Do not add exchange API keys, signed endpoints, live or testnet orders, or billing.
- Treat hosted infrastructure configuration as a recipe, not as evidence of a deployment. Do not provision or deploy without owner approval.
