# Q8: 30-symbol universe and futures positioning

| Batch | Trials | Discovery | Rotation OOS | Gate |
|---|---|---|---|---|
| Q8-A | N=91–102 | pass (F05, F04) | Sharpe 0.08, −13.8%, 4/13 folds, DSR 0.20 vs R2b-60 0.50 | fail |
| Q8-B | N=103–110 | pass (G01 OI change 20, F05, F04) | Sharpe 0.25, +7.3%, 5/12 folds, DSR 0.25 vs R2b-60 0.50 | fail |

Both batches were registered and committed before measurement (`47df54e`, `5f481b4`).
Q8-B's first result (`d08dc60e`, Sharpe 0.25, +7.1%) was superseded: the OI feature had scored
windows with a missing interior day, against the registered data rule. Discovery was unaffected.
Costs: spot fee 0.1% and 5 bps slippage per fill. OOS turnover: Q8-B candidate
1,849 fills over about 3.3 years (about 560 per year), comparator 733 (about 220 per year).

## Trading-feasibility review

No candidate passed the gate, so there is no surviving alpha to size. Evidence for
any future candidate stands as follows:

| Item | Evidence | Status |
|---|---|---|
| Fees | Backtest assumption 0.1% spot; Q9 measured 42 paper fills (TRX only) | Insufficient sample |
| Funding | Archive through 2026-11-30; long-only spot rotation pays none | Measured, not applicable |
| Slippage vs liquidity | Flat 5 bps; no order-book depth by symbol for the 30-symbol universe | Missing |
| Position capacity | No volume-share cap in rotation research | Missing |
| Trade frequency | Fill counts above; no cost-drag per fold | Partial |
| Hedge limit | Account cap 25% (ADR 040); legacy hedges at 42% block new hedges | Enforced |
| Operations | Collector `connected=false` reported on the new host; no dead-man alert | Open |
| Survivorship | Universe uses symbols trading in 2026 | Known bias |

## Proposed next steps, by expected impact

Infrastructure (does not touch any measurement):
1. Dead-man alert when the collector or worker stops (runtime session).
2. Record turnover and cost drag per fold in rotation results.
3. Separate capital per paper bot instead of one shared account.

Research (each needs a new registration and adds trials):
1. Holdout H1 (2027-01-01 to 2027-03-12) for J1/R2b; no new trials, opens only on "mở holdout".
2. Market-neutral long/short on perpetuals for the OI and low-volatility signals: long-only top-6 spot cannot capture the short leg the IC measures.
3. Lower-turnover variants with costs scaled by symbol liquidity.
