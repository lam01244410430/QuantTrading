# Q10-A: market-neutral long/short on the Q8-B composite — measured, **fail**

Status: **measured 2026-12-22, gate failed; the batch ends here.** H1 stays locked and is outside this batch.
Ledger N=113 (trials 111–113). Registration [`q10a-preregistration.json`](q10a-preregistration.json),
perp snapshot [`perp-snapshot.json`](perp-snapshot.json) (30 symbols, 2021-05-01 → 2026-11-30, no missing day),
result [`q10a-results.json`](q10a-results.json).

| Metric (OOS 2023-08-19 → 2026-11-30, net of costs) | Q10-A | Gate |
|---|---|---|
| OOS Sharpe | 0.339 | ≥ R2b-60 0.496 — **fail** |
| Deflated Sharpe (N=113) | 0.066 | ≥ 0.6 — **fail** |
| Profitable folds | 7 / 12 | ≥ 7 — pass |
| Fills | 799 | ≥ 10 — pass |
| Return / max drawdown | +19.9% / 42.5% | — |
| Fees / funding PnL | −709 / −199 USDT on 10k | — |
| Short liquidations (2× entry, 1x isolated) | 12 | — |

The fee total counts regular fills only. Each liquidation also pays 0.1% on about 0.2× equity (a 0.1× short leg at twice its entry), so at most about 3 USDT each and under 40 USDT for all 12. Equity, Sharpe, DSR and every gate check already include these fees.

Folds chose rebalance 28 in 11 of 12 folds. Fold returns range from −21.4% (2025-07-19 → 2025-10-26)
to +24.7% (2026-02-04 → 2026-05-14); the bootstrap Sharpe interval is −0.63 to 1.39.
For context, Q8-B long-only spot had OOS Sharpe 0.251 and DSR 0.250 on the same folds.

The first `measure` crashed in the gate check before writing or printing any figure (string DSR, numpy
bools). The trials were recorded `aborted`, the script fix is pinned by
[`q10a-amendment-1.json`](q10a-amendment-1.json) (only `scripts/research_q10.py` changed), and the identical
frozen configuration was re-run.

## Proposal (frozen before measurement)
Full specification: [`q10a-proposal.json`](q10a-proposal.json).

| Item | Choice |
|---|---|
| Hypothesis | Q8-B discovery found G01 (OI change 20), F05 (volatility 20), F04 (MA gap 60), all "low". Long-only top-6 spot cannot earn the short side; a dollar-neutral book can |
| Signal | Frozen Q8-B composite, equal-weight z-scores; no new factor trials |
| Book | Long top 5, short bottom 5, 0.5 + 0.5 gross, 1x, next-bar open, no regime filter |
| Universe / data | Q8 30 symbols; new UM perpetual 1d kline snapshot, gap-checked; funding from the Q8 snapshot |
| Costs | 0.1% per fill + 5 bps slippage + actual funding per leg (not loosened to the perp fee) |
| Walk-forward | train 800, test 100, OOS 2023-08-19 to 2026-11-30; rebalance grid {7, 14, 28} |
| Trials | 3, N=111–113 |
| Comparator | R2b-60 on the same 30 symbols, unchanged |
| Gate | DSR ≥ 0.6 at N=113, ≥ 7 profitable folds, OOS Sharpe ≥ comparator, all net of costs |

The rebalance grid is slower than Q8-B's {3, 7}: Q8-B traded about 560 fills a year, 2.5× the
comparator, and lower turnover is the cheapest direction to test feasibility after costs.

Before any measurement: Lam's approval, a merged long/short perpetual simulator with tests, the
hashed perpetual snapshot, and the registration committed with the trials appended to the ledger.
A failed gate is reported intact and ends the batch; a pass still needs H1 and paper admission.
