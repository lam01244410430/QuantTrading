# ADR 006: paper strategy bots: server-side, paper-only, risk-gated

- **Status:** Accepted
- **Date:** 2026-12-02

## Decision

Strategy bots run on the server using closed public Binance Spot candles.
Creation and restart baseline the newest closed candle, preventing historical
trades. Orders call the shared manual paper-order path, including its risk
checks, fees and virtual balances. Each bot is processed in its own
transaction; rejected orders become events and do not stop the bot.

Bots are stopped during an account halt and are not restarted by resume.
Backtests remain SYNTH-only. No exchange credentials, private endpoints,
live orders, or testnet orders are added.
