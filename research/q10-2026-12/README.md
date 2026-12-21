# Q10-A proposal: market-neutral long/short on the Q8-B composite (not measured)

Status: **proposed, not registered in the ledger, not measured.** H1 stays locked and is outside this batch.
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
