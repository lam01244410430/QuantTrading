# ADR 030: Short / hedge design for rotation bots in bad regimes

## Status

Proposed — design only, no code. Lam approved exploring this direction on
2026-12-10 16:29 CST. Full design (Vietnamese):
[`docs/design-short-hedge.md`](../docs/design-short-hedge.md).

## Context

Round 3 of the deflated-Sharpe research (trials 44 → 56, branch
`research/round3-perfect-bot`) produced no candidate passing verdict
"good" + deflated ≥ 0.6. R2b/R5 are stuck at 7/15 profitable folds, one
fold short of the 8 needed. The 8 losing folds split into 5 losing folds
and 3 flat folds (folds 1–3, bear 2022): BTC below SMA200 for 100/100
days in each test window, 0 fills, exactly 0.00% return. A long-only
strategy cannot profit in those folds by construction — no long-only
lever tried in round 3 (top_k, weighting, feature) reaches them. Winning
one of the three flat folds would already make R2b 8/15 and pass the
verdict.

A code survey at main `e7459e8` shows the system is spot long-only
throughout: `market.MARKET = "spot"` (`backend/market.py`); the only
trading client is `BinanceSpotAdapter` (`backend/exchange.py`), signed
Spot REST (`/api/v3/*`, LIMIT orders only); there is no futures client,
no margin client, no `/fapi/*` trading and no `/sapi/*` anywhere in
`backend/` or `quanttrading/` — the single `fapi` use is the public,
unauthenticated funding-rate data fetch (`market.fetch_funding`). The
rotation engine clamps SELLs at zero (`backend/rotation.py`), bot state
holds only non-negative quantities, and intents are BUY/SELL only
(`ck_paper_bot_intents_action`). In a bad regime the strategy today goes
100% to cash (`_select` returns no selection; `rotation_selection`
returns no weights when bearish).

Measured on the same Binance 1d data as R2b (Oregon cache,
`data_sha256` identical): in the three flat folds BTC fell −34.50%,
−29.51% and −15.49% close-to-close. A 50%-notional 1x BTC perpetual
short held through each window would gross +17.25%, +14.76% and +7.75%
of capital before fees/funding/slippage; even 25% notional flips all
three (gross +8.63%, +7.38%, +3.87%). Funding in those windows summed
to +1.16%, +1.37%, +0.71% per 100 days (300 prints each), so a short
receives roughly +0.58%, +0.68%, +0.36% of capital at 50% notional —
a small tailwind, not a cost — but funding must still be modelled from
real prints because it can turn negative in a squeeze. The main danger
is the reverse: fragile winning folds also spend days below SMA200
(fold 4, +3.49%, 39/100 days; fold 12, +15.32%, 35/100 days), so a hedge
that opens too eagerly could flip a winning fold to a loss.

## Decision

- **Hedge instrument: short BTCUSDT USDⓈ-M perpetual, 1x leverage,
  isolated margin, max 50% of capital.** One instrument only, matching
  the regime signal (BTC vs SMA200). No shorting of altcoins, no
  leverage above 1x, no spot-margin short (margin is unavailable on the
  spot testnet and there is no margin code).
- **Execution venue: Binance USDⓈ-M Futures Testnet
  (`https://testnet.binancefuture.com`) with its own separate API keys.**
  The current spot-testnet keys cannot be reused for futures. The newer
  unified Binance Demo (`demo.binance.com`) is a backup option to be
  verified, not the default. Mainnet/live futures are explicitly out of
  scope: no code path, no env, no ack.
- **Open:** BTC daily close below SMA200 for `hedge_confirm_bars`
  consecutive closes (proposed grid {1, 3}), with no long position open
  and no hedge already open. Slow in by design.
- **Close (whichever first):** hedge stop at mark price ≥ entry × 1.10
  (10% adverse move, enforced by a conditional order on the exchange);
  regime reclaim (BTC close back above SMA200, no confirmation — fast
  out); or bot stop / manual close.
- **Size:** `hedge_pct` of equity at open (proposed grid {25%, 50%}),
  notional fixed at open, no pyramiding, at most one hedge per bot, no
  re-open until a fresh confirmation after a close. The hedge never
  overlaps a long position in v1.
- **Backtest first, then paper, then testnet.** Backtest changes:
  optional `hedge` block on `RotationRequest` (hedge requires
  `regime_sma`; `hedge_pct` ≤ 0.5 hard-capped in schema); a separate
  short ledger in `rotation._simulate_core` (own fills, own funding
  accrual from real funding prints, own report fields); futures taker
  fee as its own parameter (verified against Binance's fee schedule at
  implementation — the spot 0.001 fee is not reused blindly); hedge
  parameters freezable per fold like `period` today. Execution changes:
  paper bot first (hedge intents `detail="hedge_open"/"hedge_close"`,
  `market="futures"`, separate `state.hedge`, never mixed into
  `state.positions`); then a separate `BinanceFuturesAdapter` (`/fapi/v1/*`),
  separate futures-testnet credentials (`QT_BINANCE_FUTURES_TESTNET_API_*`,
  Secrets Manager, per-user rows under a new sandbox value), a futures
  path in `live.place_order` (SELL opens, BUY with `reduceOnly` closes,
  one-way mode), and position reconciliation via `/fapi/v2/positionRisk`
  with halt on mismatch.
- **No change to the research gate.** Verdict formula, 0.6 deflated
  threshold and approval order are untouched. Round 4 pre-registers
  hedge candidates H1–H4 (hedge_pct {25%, 50%} × confirm {1, 3},
  `period` frozen at 60, stop fixed at 10%): +4 trials, N 56 → 60.
  Pass criteria as in round 3 (verdict good + deflated ≥ 0.6 at
  cumulative N + holdout no worse than R2b's −20.67%), plus a mandatory
  extra: no currently winning fold may flip to a loss (reported
  fold-by-fold vs R2b).

## Consequences

- A new, separately keyed futures adapter and credential scope: the
  system grows a second exchange surface (second balances, second
  positions, second reconciliation loop). Every log/event must label
  `market=spot|futures` so a futures order is never misread as a spot
  order. A futures bug cannot touch spot money because the adapters,
  keys and state are separate — but only if that separation is kept in
  code review.
- The backtest gains a funding model and a second fee parameter; the
  rotation report gains hedge fields; the walk-forward grid gains hedge
  keys (still capped at 24 combinations).
- The design's success criterion is narrow and falsifiable: flip ≥ 1
  flat fold without flipping any winning fold. If round 4 shows the
  hedge flips fold 4 (or 12) to a loss, the hedge as specified fails
  even if total Sharpe rises.
- The paper R2b bot running live is unchanged; a hedge bot is created
  only after a round-4 candidate passes all criteria.

## Open questions (for Lam — see §11 of the design doc)

- D1 hedge instrument: BTC perpetual (recommended) vs weakest-alt short (v2).
- D2 leverage fixed at 1x; D3 hedge size grid {25%, 50%}; D4 confirm
  grid {1, 3}; D5 freeze `period` at 60 in round 4 (4 trials) vs
  re-gridding period (8 trials); D6 stop at 10%.
- D7 testnet route: separate Futures Testnet + keys (recommended) vs
  unified Demo (needs verification).
- D8 scope: paper → futures testnet; live futures out of scope and
  needing a separate decision later.

## Alternatives considered and rejected

- Spot-margin short: no margin on the spot testnet, no margin code.
- Short the weakest altcoin: basis risk against a BTC-based regime
  signal, 10× operational surface.
- Stay in cash (status quo): fails the flat folds by construction.
- Faster regime SMA, long-only: still zero in folds where BTC stays
  below the faster SMA all window.
- Inverse tokens (BTCDOWN), options/puts: no data, no venue, no code.
- Long+short overlay in v1: longs have no edge in a bad regime by the
  filter's own logic; deferred to v2.
- Leverage above 1x: the goal needs only ~+4–9% per flat fold at 25%
  notional; leverage adds liquidation and squeeze risk for no required
  gain.

## References

- `docs/design-short-hedge.md` — full design with measured fold/funding
  tables, per-file code changes, risks and rejected alternatives.
- `docs/research-deflated-sharpe-results-round3.md` (branch
  `research/round3-perfect-bot`) — round 3 results, N=56, no candidate
  passes.
- ADR 023 (rotation), ADR 028 (Research Lab + deflated-Sharpe gate),
  ADR 029 (rotation bots).
