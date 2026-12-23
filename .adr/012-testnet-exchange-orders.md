# ADR 012: Binance Spot testnet orders behind risk guardrails

## Status

Accepted for the Spot **testnet** only. Mainnet (`live`) orders are covered
by [ADR 013](013-mainnet-manual-orders.md). Implements the
testnet part of Phase 4 of the [live roadmap](../docs/roadmap-live.md).

## Decision

- `QT_EXCHANGE_MODE` is `paper` (default), `testnet` or `live`. `live` makes
  the API and worker fail at startup, and `backend/exchange.py` refuses any
  `binance.com`/`binance.us` host, so this build cannot reach mainnet.
- `BinanceSpotAdapter` signs REST requests with HMAC-SHA256, a server-time
  offset and `recvWindow`. A refusal from the exchange is `ExchangeError`;
  a timeout, 5xx, 418 or 429 is `ExchangeUnavailable`, meaning the outcome
  is unknown. Order creation is never retried.
- Exchange orders live in `live_orders`/`live_fills`, separate from the paper
  tables. The exchange is the source of truth and these tables mirror it.
- Each order row is committed as `pending_submit` with a client order ID
  (`qt-<uuid>`) before the request is sent. After an unknown outcome,
  reconciliation looks the order up by that ID; an order still absent 60
  seconds later (well past `recvWindow`) is closed as `not_submitted`.
- `live.pretrade_violation` is the one gate before an order is recorded:
  global halt, `live_enabled`, user halt, symbol allowlist, stream gap, open
  order count, price band (`QT_MAX_PRICE_DEVIATION_PCT`), order notional,
  balance, daily loss, position notional, total exposure, then the symbol's
  `LOT_SIZE`/`PRICE_FILTER`/`NOTIONAL` filters. A MARKET request is sent as
  LIMIT IOC at the edge of the price band and valued at that price, so its
  cost cannot pass the limits it was checked against. Sells are checked only up to
  the balance check so a position can always be reduced.
- Risk limits are per user in `live_risk_settings`, off by default; turning
  `live_enabled` on needs the account password again (5 attempts per 15
  minutes).
- Kill switches: `POST /live/risk/halt` (user) and `POST /ops/trading-halt`
  (global; also refuses new paper orders). Both set the flag first and then
  cancel open exchange orders. Any new reconciliation break sets the global
  halt. Five consecutive adapter failures set `exchange_halt`, which refuses
  exchange orders only, so an exchange outage does not stop paper trading. Resume is refused while a break
  is unresolved.
- `worker.reconcile_exchange` runs every minute: it refreshes active orders,
  stores trades, and records breaks for an order missing at the exchange, a
  finished order whose trades do not add up, and an exchange order this
  system did not place. It also fixes each enabled user's day-start equity
  and cancels anything still resting while a halt is active.
- Order and cancel requests are limited per user in Redis
  (`QT_ORDER_RATE_LIMIT`, default 30 per minute) and fail closed. Every
  mutation writes `audit_log`.

## Differences from the roadmap

- Credentials started as two environment variables for one account. Users can
  now also store their own sandbox key in `exchange_credentials`, encrypted
  with AES-256-GCM. The master key is `QT_CREDENTIALS_KEY` from the deploy
  secret, not KMS envelope encryption; the environment key stays as the
  account for users without a stored key. A user changes account only with no
  open exchange orders, and a stored key that cannot be decrypted never falls
  back to the shared account.
- The user-data WebSocket (`backend/user_stream.py`, added later) only speeds
  the mirror up; the one-minute reconciliation still repairs anything it
  misses and is the only source of breaks and halts.
- Balances are read from the exchange when needed, not mirrored, so there is
  no balance-drift break.
- Bots still place paper orders only.
- No dashboard UI and no BFF routes for these endpoints yet.
- The max-drawdown breaker and exchange-wide (non-user) rate budget are not
  implemented.

## Verification limits

The development VM gets HTTP 451 from `testnet.binance.vision`, so all tests
use an in-memory fake that checks signatures. Nothing has been run against
the real testnet.

## Amendment (2026-12-02): Binance Demo Trading

Binance has two Spot test-fund environments with separate API keys: the Spot
Test Network (`testnet.binance.vision`) and Demo Trading
(`demo-api.binance.com`). `QT_BINANCE_SANDBOX` (`testnet` by default, or
`demo`) selects the base URL from a fixed map; no URL is read from the
environment. The adapter allows that one `binance.com` host and refuses every
other `binance.com` or `binance.us` host. `QT_EXCHANGE_MODE` and the key
variables are unchanged. From the production host a signed account read
succeeded on the demo host; orders there have not been exercised.

The order mirror and the daily equity baseline belong to one exchange
account. `trading_controls.sandbox` (migration `0015`) records which one.
After `QT_BINANCE_SANDBOX` changes, reconciliation adopts the new sandbox
only when no mirrored order is still open. Until then reconciliation is
skipped, and placing or cancelling an exchange order gets
`409 sandbox_switch_pending`; cancel the open orders under the old setting
first. Day-start equity baselines are keyed by sandbox, so each account
keeps its own.

## Amendment (2026-12-23): fresh marks for exposure valuation

The pre-trade gate values positive tracked holdings and open market-buy remnants only at a
positive close whose 1m candle is no older than five minutes. If any such asset has no usable
mark, a new buy is refused with `price_unavailable` because position, total-exposure and
daily-loss checks would otherwise be understated. The incomplete valuation is also not written
as the day's equity baseline. Sells remain checked only up to the balance check, so reducing
Spot inventory stays possible while unrelated market data is incomplete. Zero balances do not
require a mark.

## Amendment (2026-12-23): fill-sync failure accounting

A failure to read trades during fill synchronization is an adapter failure for the whole
reconciliation pass. It increments the same consecutive-failure counter as order-state reads,
is not reset merely because the earlier open-order read succeeded, and does not update
`reconciled_at`; only a pass whose fill synchronization completes can mark that account fresh.
`reconciled_at` is updated once after every known exchange account in the pass reconciles
completely, so one healthy account cannot make the mirror look fresh while another account—or
an undecryptable stored key—cannot be reconciled.
