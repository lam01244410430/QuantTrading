# QuantTrading API contract — 0.1.0

The versioned machine-readable contract is [backend/openapi.json](../backend/openapi.json).
Regenerate it with `python -m backend.export_openapi` from the repository root.
Only the routes in OpenAPI are in the first slice. See [architecture](architecture.md) for all later stages.

## Network and authentication

The browser talks only to the Next.js BFF (same origin). The BFF calls FastAPI
at a server-only origin (`QUANTTRADING_API_URL`, e.g. `http://api:8000` when on
the Compose network) and adds `Authorization: Bearer <access_token>` to
authenticated requests. Do not expose this origin or bearer token via
`NEXT_PUBLIC_*`, client bundles, or browser JSON responses.

1. The BFF sends `POST /api/v1/auth/login` with `{ "username": "…", "password": "…" }`.
   FastAPI returns `{ "access_token": "…", "token_type": "bearer", "expires_in": 3600,
   "user": { "username": "…", "role": "admin" } }`. Use the returned
   `expires_in` as the cookie TTL; there is no refresh endpoint.
2. The BFF sets an HttpOnly, SameSite session cookie (Secure under HTTPS);
   protection against cross-origin writes is the BFF's responsibility.
   `GET /api/v1/auth/me` returns only the current admin identity.
3. On logout, the BFF calls `POST /api/v1/auth/logout` with the bearer, then
   clears its cookie. FastAPI revokes the session and returns `204`. Clear the
   local cookie on `401` as well (expired/revoked/missing session). Protected
   requests require HS256, issuer `quanttrading-private-api`, audience
   `quanttrading-next-bff`, valid expiry and a live PostgreSQL session.

This slice has a single environment-seeded administrator; no registration,
public accounts or user-supplied exchange credentials. PostgreSQL stores
only a salted scrypt password hash and a SHA-256 digest of the random JWT
session ID, never the raw password or bearer.

Validly shaped login requests (including successful logins) count toward
the Redis fixed window. By default the limit is 10 per client and 120
across clients per 60 seconds. Once limited, the API returns `429` with
`{"detail":"Too many login attempts"}` and a `Retry-After` header in whole
seconds. The BFF may relay those to the browser. If the rate-limit store is
unavailable, or the process already has two login attempts in progress,
login fails closed with `503` and
`{"detail":"Login temporarily unavailable"}`. Requests rejected by either
guard do not run the password hash.

Client identity is the connection peer by default. With explicitly
configured trusted proxy CIDRs, the API uses the rightmost untrusted IP
in the trusted peer's `X-Forwarded-For` chain, parsing at most the last
2048 header bytes. If no client can be determined, requests from trusted
peers share one invalid-forwarding bucket. Proxies must append the actual
connecting address or replace the incoming header. With no trusted
proxies configured, all forwarded headers are ignored; requests from one
BFF peer share that peer's limit.

## Public market data, candles and backtest runs

| Method and path (under `/api/v1`) | Contract |
| --- | --- |
| `GET /markets` | Database-only snapshot for the ten supported Binance Spot `*USDT` symbols. Returns `{markets:[{symbol,base_asset,quote_asset,last_price,change_24h_pct,last_time}]}`; last price is the latest 1m close, falling back to 15m when unavailable. The 24h change compares this price with the 15m open exactly 24 hours earlier, and `last_time` is the latest 15m bar's open time; unavailable values are `null`. |
| `GET /candles?symbol=SYNTH&interval=15m&limit=200&end=...` | Accepts `SYNTH` or the ten supported Binance Spot symbols. Binance intervals are `1m`, `15m`, `1h`, `4h`, `1d`, `1w`; SYNTH supports only `15m` and `1d` (other valid intervals return `404`). Without `end`, Binance includes its latest open bar; with UTC Unix-seconds `end` from 0 through 253402300799, returns closed candles whose `open_ts <= end`. SYNTH is closed-only. Limit 1–1000; default symbol is `SYNTH`, interval `15m`. |
| `GET /markets/{symbol}/depth?limit=20`, `/trades?limit=30`, `/ticker` | Authenticated unsigned Binance Spot data for the ten supported symbols. Depth returns `{symbol,last_update_id,bids,asks}`; trades returns `{symbol,trades:[{id,price,qty,time,side}]}` newest first (`side` is SELL for buyer-maker trades); ticker returns `{symbol,last_price,price_change,price_change_pct,high,low,volume,quote_volume}`. Depth limits are 5/10/20/50; trade limits are 1–100. Decimal values are strings. Redis TTLs are 2 seconds for depth/trades and 5 seconds for ticker; upstream failure without cache returns `503 market_data_unavailable`. |
| `POST /backtests` | SYNTH defaults remain `{"symbol":"SYNTH","interval":"1d","starting_capital":"10000.00","position_size":"50","fee_rate":"0.001","strategy":null,"params":null,"allocation_pct":"100"}`. Coin runs accept an allowlisted Binance Spot symbol, interval `15m/1h/4h/1d`, strategy `sma_cross`, `rsi_reversion`, `consensus` (ADR 016: `tier1_pct` ≤ `tier2_pct` ≤ `tier3_pct` 1–100, `stop_loss_pct` 1–90, `btc_drop_bps` 50–5000; sizes entries by tier instead of `allocation_pct`; no `walk_forward`) or `ma_deviation` (`period` 5–200, `entry_pct` 1–50, `exit_pct` 0–49, `stop_pct` 2–90 as whole percentages below the moving average, with `exit_pct < entry_pct < stop_pct`), validated params, and `allocation_pct` from 1–100 (default 100); `position_size` is ignored. Runs use up to 1000 closed candles, next-open fills, and fail with `insufficient_data` below warmup + 2 bars. Result metrics are `return_pct`, `max_drawdown_pct`, `sharpe`, `round_trips`, `win_rate`, `exposure_pct`, and `buy_hold_return_pct`, decimal strings rounded half-even to four places; nullable metrics use `null`, and legacy runs may omit metrics. Returns `202` and `{id,status,created_at,request}`. |
| `POST /backtests` with `start_time`, `end_time` | Coin runs only, both or neither: UTC Unix seconds, end exclusive, covering 2–10000 candle opens of the interval. The run uses every stored closed bar in the range; without a range it uses the latest 1000 bars without a hole. `walk_forward` windows must then fit the range instead of 1000 bars. The result's `history` is `{first_time,last_time,bars,missing_bars}` for the bars used. |
| Coin run `result.robustness` | `{samples,sharpe_low,sharpe_high,sharpe_p_value,return_low_pct,return_high_pct,trades,drawdown_median_pct,drawdown_p95_pct,trials,deflated_sharpe}`: 5th–95th percentile of a fixed-seed block bootstrap, max drawdown with the trade order shuffled, and the deflated (one try: probabilistic) Sharpe as a probability from 0 to 1. `null` for SYNTH, runs under 30 bar returns and flat curves (ADR 017). |
| Backtest `result.manifest` | Successful worker runs record `{manifest_version,created_at,config,config_sha256,data_sha256,code_version,extra}`. Version 1 hashes the canonical request JSON and uses the summary's input hash. Typed research artifacts may additionally carry verifiable `data_fingerprint_v2`, `policy_version`, `freeze_sha256` and `frozen_params_sha256`; untyped legacy manifests remain legacy evidence. `code_version` falls back to `unknown` when no configured version or Git commit is available. Legacy results can return `null`. `result.research_lab` is reserved for the offline workflow and absent or `null` for worker runs (ADR 028/037). |
| Bot research approval | After the existing checks, linked research requires at least one recorded trial and a deflated-Sharpe probability at or above the threshold of `0.6` (raised by Lam
  on 2026-12-10 from the 0.5 threshold confirmed earlier the same day). Approval reports `research_no_deflated_sharpe` for missing or invalid statistics and `research_deflated_sharpe_low` below the threshold. Paper-bot approval remains informational (ADR 028). |
| Coin request `risk_pct` | Optional string above 0 and at most 100, two decimals. Each entry spends `cash × allocation_pct × risk_pct / 100 / ATR share` (14-bar ATR over the signal close), capped at the allocation; entries before 15 bars are skipped. Refused for SYNTH and `consensus`. Bots accept the same field against `order_notional_usdt` (ADR 018), except `live` bots, whose entry size is fixed. |
| Bot request `interval` | Paper bots accept `1m`, `15m`, `1h`, `4h` or `1d`. This does not change backtest intervals, which remain `15m`, `1h`, `4h` or `1d`. Exchange/live bots require matching approved walk-forward research, and no 1m walk-forward interval exists, so 1m exchange/live creation remains blocked by the research gate. |
| Bot request `research_run_id` | Paper bots may omit it; if provided, the caller's succeeded walk-forward run must match symbol, interval, strategy, `risk_pct` and last-window parameters. Exchange/live bots require a linked run at create and start; it must have a `good` verdict, ≥4 folds, ≥10 out-of-sample fills, fee rate ≥0.001, slippage ≥5 bps, and run/last fold within 30 days. Missing links return 409 `research_required`; other failures return `research_not_found`, `research_mismatch`, `research_not_approved`, `research_too_few_folds`, `research_too_few_trades`, `research_no_costs` or `research_stale`. Paper approval failures do not block. Consensus cannot link research and therefore remains blocked on exchange/live with `research_required`; walk-forward-supported strategies may use the live venue under ADR 017. Bots return `research` (`run_id`, `verdict`, `approved`, `approval_reason`, out-of-sample metrics, `folds`) or null (ADR 020). |
| `POST /paper/bots` with `strategy:"composite"` | Paper-only A3 bots require a succeeded, owner-scoped, single-coin composite walk-forward run with no rotation, matching symbol and interval. `params`, `risk_pct`, and exchange/live venues are refused; the run is required. The bot freezes `request.composite.score.components`, `result.composite.weights` (the last-fold weights), `result.walk_forward.folds[-1].params.zscore_bars`, and the request entry/exit into `signal_spec`; `params` stores only that z-score window. The run's approval result is informational and does not gate paper creation/start. Later run edits or deletion do not change the frozen signal; deletion only clears the research link. Composite decisions use the newest contiguous 1,500 closed bars and the same A3 score path as backtests (ADR 027). |
| `GET /paper/bots/{id}/monitor` | Owner-scoped, read-only `BotMonitor`; missing, deleted, failed or mismatched research returns `no_research`, while strategies outside the supported set return `unsupported` (metrics null). Rotation bots use the same linked/succeeded/owner-matched research gate as other supported bots. The monitor replays at most 1,500 newest live bars with up to 1,000 warm-up bars, uses the newest gap-free run, reports shadow Sharpe decay and (for composite only) IC decay, and compares candle-aligned strategy intents with shadow decisions. Rotation aligns every configured symbol and supports the paper hedge using the worker's funding buckets. Research-performance shadowing is separate from runtime parity: after ADR 038, spot parity is reconstructed by a fixed-budget runtime shadow conditional on observed fills, while hedge parity remains research-simulation based. Intents count regardless of status/detail except `stop_loss`, `btc_guard` and `rotation_risk`, which are counted as `risk_exits`; the newest live bar is excluded. `hedge_actions` is null unless the rotation hedge is enabled. No bot/order state changes are made (ADR 032/038). |
| `POST /paper/bots` with `strategy:"rotation"` | Paper and exchange testnet bots require `research_run_id` for a succeeded, owner-scoped rotation walk-forward run that matches the bot symbol, interval and `rotation` request. The run freezes `rotation_spec` and its last-fold `params`. The first rotation symbol is the bot symbol. Only regular features with candle data are supported. Composite features, `funding_rate`, `taker_buy_ratio`, client-supplied `params`, `risk_pct` and the live venue return 422. Exchange creation and start require the existing research approval. `order_notional_usdt` is the fixed total rebalance budget. Target weights become target notionals; intents are delta-aware increases, trims, entries or exits, carry `target_notional` and `policy_version`, and execution recomputes quantity from actual holdings/free balances at submit time. Configured VaR/CVaR/stress gates fail closed reduce-only at rebalance, between rebalances and before BUY submission; mid-period reductions use detail `rotation_risk`. Bot `state` exposes target/effective weights, target notionals, allocation/risk diagnostics labelled `operational_observation`, budget semantics, policy version and typed research provenance when present. Per-symbol holdings are stored in bot state and `position_qty` stays zero (ADR 029/038). A rotation bot whose frozen `rotation_spec` enables `hedge` runs the paper hedge (ADR 031): the bot opens one simulated short BTCUSDT perpetual at a rebalance bar after `hedge_confirm_bars` consecutive closes below the regime SMA with no longs left, and closes it on the `hedge_stop_pct` stop or the SMA reclaim. Hedge intents carry `market:"futures"` with `detail` `hedge_open`/`hedge_close`; at open, effective paper hedge equity is `min(shared free+locked USDT, bot order_notional_usdt)`, then `hedge_pct` of that amount is locked as 1x isolated margin. Before booking a new open, execution also requires aggregate open hedge margin across the owner's rotation bots plus the candidate margin to fit `max_hedge_margin_pct` of paper account equity; breaches reject as `account_hedge_cap` without resizing existing hedges (ADR 040). The fill charges the `futures_fee_rate` taker fee and accrues funding from `funding_rates` per 8h print. The hedge lives in bot state under `hedge`, never in `positions`. Exchange/testnet bots reject hedge intents (`hedge_futures_unavailable`): there is no futures adapter and no futures key yet. Stopping a bot settles its open hedge; deleting a bot with an uncloseable hedge returns 409 `hedge_open`. |
| Coin request `portfolio` | Optional `{symbols, weighting, rebalance_bars}`: 1–10 different pairs starting with `symbol`; `weighting` is `equal` (default) or `inverse_volatility`; `rebalance_bars` 1–10000 or absent. The strategy trades every symbol on one cash balance over the bars all of them have; an entry is capped at the symbol's weight of the equity. The result adds `portfolio` (per-symbol rows, correlation matrix) and fills carry `symbol` and `kind`. Refused for SYNTH, `consensus`, walk-forward, and `rebalance_bars` with `risk_pct` (ADR 019). |
| Coin request `rotation` | An alternative to `strategy`/`params`/`portfolio`/`risk_pct`; those fields must be omitted or null, and non-null values are refused. Rotation is refused for SYNTH. A regular `{symbols,feature,period,direction,top_k,rebalance_bars,weighting,absolute_filter,regime_sma?}` uses 2–10 distinct supported coins with the run's symbol first, an A1 feature and its period range, `direction` high/low, `top_k` up to the symbol count, `rebalance_bars` 1–500 (default 7), equal or inverse-volatility weighting, an optional signed-feature absolute filter, and an optional 2–500 bar BTCUSDT SMA regime. An optional `hedge` block `{enabled,hedge_pct,hedge_confirm_bars,hedge_stop_pct,hedge_symbol:"BTCUSDT",futures_fee_rate,hedge_trailing_pct?,hedge_partial_pct?,hedge_allow_longs?}` adds one short BTCUSDT perpetual, 1x isolated, `hedge_pct` of equity (0 < pct ≤ 0.5, hard-capped in schema), opened only in a bad regime with no longs open after `hedge_confirm_bars` closes below the regime SMA, closed on the stop or the reclaim; it requires `regime_sma` and the hedge symbol in `symbols`. Hedge runs need BTC funding data: the worker attaches it from `funding_rates` and the engine refuses a hedge run without it. The result reports the separate hedge ledger (`hedge_fills`, `hedge_realized_pnl`, `hedge_funding_pnl`, `hedge_max_adverse_excursion_pct`, `hedge_bars_open`); long-only metrics use long fills only (ADR 030/031). With `feature:"composite"`, `period` is null/absent, `direction` must be `high`, `composite` is required, and `absolute_filter` must be false; the composite ranks cross-sectional scores. At close bars `anchor + j×R`, rotation ranks only values through that bar and fills sells before buys at the next open; `portfolio.rebalances` counts rebalance fills, while optional `rotation.decisions` counts scheduled decision bars (older saved results may omit it). Missing aligned intervals fail with `data_gap`; an absent anchor or too few bars fail with `insufficient_data` (ADR 023/024). |
| Coin request `composite` | Alternative single-coin strategy `{score:{components,weighting,ic_horizon},zscore_bars,entry,exit}`. The score has 1–6 unique A1 `(feature,period)` components, each with direction `high`/`low`; `weighting` is `equal` (default) or `ic`, and `ic_horizon` is 1–100 (default 5). `zscore_bars` is 10–500 (default 100); entry/exit are decimal strings from −3 to 3 with at most two fractional digits and `exit ≤ entry`. It cannot combine with strategy, params, portfolio, rotation or risk sizing, and is unavailable for SYNTH. IC weighting requires walk-forward; its grid accepts only `zscore_bars`. Training history must cover twice the longest feature-plus-z-score warm-up, with additional IC horizon and boundary bars for IC weighting. The result includes `composite` with components, final weights and per-fold IC/weight arrays (ADR 024). |
| Coin request `logistic` | Alternative `{features,horizon,l2,entry,exit}` strategy using 1–6 distinct A1 feature/period pairs. `horizon` is 1–100 (default 5), `l2` is a decimal string from 0.0001 to 100 with at most four fractional digits (default `"0.1"`), and entry/exit are probability strings in 0.50–0.99 and 0.01–0.99 (defaults `"0.55"`/`"0.50"`), with exit no greater than entry. Walk-forward is required; strategy, params, portfolio, rotation, risk sizing and composite are forbidden, and SYNTH is unsupported. Z-score windows come only from `walk_forward.grid.zscore_bars` (10–500); the grid accepts no other key. The 125,000-unit budget and purge/embargo train-length rule are described below. Q3 robustness counts grid candidates as trials (ADR 025). |
| `BacktestResult.logistic` | `{features,horizon,l2,folds,test_samples,test_accuracy,test_log_loss,baseline_log_loss}`. Each fold reports its test start, train sample count/positive rate, nullable intercept/coefficients, test sample count/accuracy/log-loss. A fold has no model with fewer than `2 × (features + 1)` training samples or only one class; all diagnostics are six-place decimal strings rounded half-even. The pooled model beats its baseline only when `test_log_loss < baseline_log_loss` (ADR 025). |
| Rotation `composite` | Composite rotation uses the same 1–6 component score definition as the single-coin request. IC weighting requires walk-forward and at least three symbols. Its walk-forward grid accepts only `top_k` and `rebalance_bars`; `train_bars` must be at least twice the longest component, regime-SMA or inverse-volatility ATR warm-up, with additional IC horizon and boundary bars when weighted by IC. Per-fold weights are frozen for decisions in the corresponding test window. |
| `BacktestResult.composite` | `{mode,components,weighting,ic_horizon,weights,folds}`. Each fold reports `test_start` and component-order `ics`/`weights`; equal weighting reports null ICs, and a fold with no positive IC reports zero weights. Top-level weights are those used by the run, including an all-zero vector when the last IC fold has no positive value (ADR 024). |
| Rotation `walk_forward` | Regular-feature grid keys are limited to `period`, `top_k`, and `rebalance_bars`; composite rotation uses only `top_k` and `rebalance_bars`. Values must be valid for the selected feature and symbols. At most 24 combinations; `combinations × folds × train_bars × symbols ≤ 1,000,000`, and train plus test bars must fit the history. For regular features, `train_bars` must be at least twice the longest grid period (or base period if period is not searched), regime SMA, and inverse-volatility ATR history. The grid uses sorted keys and values, with unsearched values fixed to the request; the first grid point wins ties. Each training window anchors at its first bar. One continuous test simulation maps a decision to the fold of the test window containing that bar and resets the rebalance schedule at each test-window start. Robustness counts combinations as trials. A hedge rotation run is a normal rotation run whose `rotation.hedge` is enabled; the gate, the verdict rule and the trial counting are unchanged (ADR 028/030). Rotation runs can back rotation bots. Other bot strategies receive 409 `research_mismatch` for a rotation run (ADR 023/024/029). |
| `GET /candles/coverage?symbol=&interval=` | Stored closed history of a coin series (15m/1h/4h/1d) as `{first_time,last_time,bars,missing_bars}`; `404` when nothing is stored. `GET /candles` accepts `limit` up to 10000 and an optional `start` (first `open_ts`, Unix seconds). The worker backfills older bars and holes once a minute unless `QT_HISTORY_BACKFILL=0` (ADR 015). |
| `POST /backtests` with `walk_forward` | Coin runs only. Strategy runs use `{"train_bars":300,"test_bars":100,"objective":"sharpe","grid":{"fast":[5,7,10],"slow":[25,40]}}`: `train_bars` 50–900, `test_bars` 10–500, `objective` `sharpe` or `return`, `grid` maps 1–4 strategy parameters to 1–20 integers each; parameters not in the grid keep the value from `params`. Composite and logistic runs accept only the `zscore_bars` grid. Logistic training samples satisfy `a ≤ t ≤ b − 2h − 2`; train length must be at least `2 × (max(feature periods) + max(zscore_bars) − 1) + 2 × horizon + 2`. Only combined strategy sets are validated; invalid sets are dropped. `422` when no set is valid, a parameter is unknown, train plus test exceeds available history, warm-up is insufficient, or the applicable simulation budget is exceeded. Strategy runs retain the 250,000 budget; composite and logistic runs use their ADR-specific 125,000 budgets, with additional IC pair boundary requirements for composite weighting. The dashboard repeats these checks to name the reason. Folds end on the newest bar and step by `test_bars`; each fold selects on train bars and uses its selected parameters/weights/model for that test window, with first-grid-point tie handling. A fold's out-of-sample figures run from the close before its test window to the window's last close (`test_end`). `result.summary`, `equity_curve`, `fills` and `metrics` then cover the test windows only. Fewer than `train_bars + test_bars` contiguous bars fails with `insufficient_data`. |
| `GET /backtests?limit=20` | `{runs:[...]}`, newest first, same run metadata as POST; limit 1–100. |
| `GET /backtests/{id}` | Run metadata plus `result` and `error`, each nullable; `404` for an unknown run. |
| `POST /studies` | Strict body `{symbols,interval,start_time?,end_time?,features:[{name,period}],horizons,split_pct?}`. Symbols are 1–10 distinct supported Binance Spot pairs; intervals are `15m`, `1h`, `4h`, `1d`; date endpoints are paired UTC Unix seconds and cover 2–10000 interval bars; features are 1–8 distinct name/period pairs from `momentum`, `volatility`, `vol_adj_momentum`, `ma_gap`, `rsi`, `range_position`, `volume_ratio`, `atr_share`, `taker_buy_ratio` and `funding_rate`, each within its ADR period range; horizons are 1–4 distinct integers from 1–100; `split_pct` is 50–90 (default 70). The calculation budget is `symbols × bars × features × horizons ≤ 3,200,000`, with 1000 bars when no date range is supplied. Returns 202 `{id,status,created_at,request}`; returns 503 if enqueueing fails. |
| `GET /studies?limit=20` | `{studies:[...]}`, newest first and scoped to the authenticated owner; limit 1–100. |
| `GET /studies/{id}` | Owned study metadata plus nullable `result` and `error`; another owner's or unknown study returns 404 `Study not found`. |

Studies use historical Binance Spot candles and, when requested, stored taker
volume and USD-M funding prints. They do not read strategy, bot, order,
exchange-execution or live state. `taker_buy_ratio` is defined over the selected
bar window; `funding_rate` averages prints in the preceding period through the
bar close, with no lookahead. Open interest is out of scope. Feature definitions,
forward-return target, split, statistical tests, spread, multiple-testing
correction, verdict and sort order are specified by [ADR 022](../.adr/022-alpha-study.md)
and [ADR 026](../.adr/026-non-price-data.md).
Each symbol loads its latest contiguous 1000 closed candles without a date
range, or every stored closed candle in the requested range. The aligned
history fails with `data_gap` when it contains missing interval bars and with
`insufficient_data` below 200 bars. Reports contain aligned `bars`, symbol
count, the Unix-second split time, `history`, test count and sorted rows. Each
row reports the feature, period, horizon, mode, in/out-of-sample IC, t-stat,
p-value, hit rate, spread percentage and samples, plus q-value and verdict;
numeric statistics are four-decimal strings or null. Worker timeout and queue
expiry errors are `job_timeout` and `job_expired`.

| Coin backtest request `slippage_bps` | Optional decimal string from 0 through 1000 with at most 2 decimal places; omitted requests default to 0. SYNTH requires zero slippage and the dashboard omits this field. The dashboard defaults Binance symbols to 5 bps. |
| `POST /paper/bots/{id}/start` request `research_run_id` | Optional UUID to relink the bot to a succeeded walk-forward run matching its symbol, interval, strategy, sizing and last-window parameters. Exchange/live starts still require an approved fresh run; paper starts only check that a supplied run matches. Successful create/start/stop/relink/delete mutations write owner-scoped `paper.bot.*` audit interventions carrying before/after status, research links, runtime-config fingerprints and `split_or_invalidate_per_ADR039` evidence guidance. Repeating stop on an already stopped bot is a no-op unless it actually cancels residual pending intents or settles an open hedge; only effective repetitions write another stop intervention. Lifecycle cancellation marks pending intents `bot_stopped` for stop and `bot_restarted` for start/restart/relink. |

| Coin backtest request `slippage_bps` | Optional decimal string from 0 through 1000 with at most 2 decimal places; omitted requests default to 0. SYNTH rejects this field. The dashboard defaults Binance symbols to 5 bps. |
| `POST /paper/bots/{id}/start` request `research_run_id` | Optional UUID to relink the bot to a succeeded walk-forward run matching its symbol, interval, strategy, sizing and last-window parameters. Exchange/live starts still require an approved fresh run; paper starts only check that a supplied run matches. Successful create/start/stop/relink/delete mutations write owner-scoped `paper.bot.*` audit interventions carrying before/after status, research links, runtime-config fingerprints and `split_or_invalidate_per_ADR039` evidence guidance. Repeating stop on an already stopped bot is a no-op unless it actually cancels residual pending intents or settles an open hedge; only effective repetitions write another stop intervention. Lifecycle cancellation marks pending intents `bot_stopped` for stop and `bot_restarted` for start/restart/relink. |

Run status is `queued`, `running`, `succeeded` or `failed`. Poll detail
until terminal. A succeeded run contains `result.summary`,
`result.equity_curve` (oldest first), and `result.fills` (execution order).
A failed run has a non-null `error` code and no result. Request bounds:
capital 0 < value ≤ 1,000,000,000 with up to two decimal places, position
size 1–1,000,000 whole units, fee rate 0–0.01 with up to eight decimal
places. API request validation returns a sanitized `422`:
`{"detail":[{"loc":[],"msg":"Invalid request","type":"invalid_request"}]}`.
Rejected fields and values are neither reflected nor logged.

PostgreSQL commits the run before enqueue; ARQ uses the run ID as the job
ID. The worker bounds computation at 20 seconds (25-second ARQ outer
timeout). An enqueue failure returns `503` and attempts to mark the run
`queue_unavailable`; if Redis accepted the job before the failure, the first
DB state transition wins. Unclaimed jobs after 120 seconds and abandoned
running jobs after 60 seconds become `failed` with `job_expired` on worker
reconciliation (every 15 seconds) or API reads. This is queue maintenance,
not a backtest or market-data schedule.

The worker fetches only unsigned public klines from `QT_BINANCE_API_URL`
(default `https://data-api.binance.vision`), once per minute at second 5.
Each supported symbol is synced for `1m`, `15m`, `1h`, `4h`, `1d`, and `1w`; new series request 500
rows and existing series request 3. Closed candles are immutable on conflict.
`QT_MARKET_SYNC_ENABLED=0` disables network sync but still runs limit-order
matching. The same history job repairs NULL taker volume on closed candles and
performs resumable backfills of public USD-M funding rates for supported symbols, with
`limit=1000` pages and one retry of gaps greater than 8 hours 1 minute. Funding
errors are logged and do not fail the worker tick. Binance candles do not write
synthetic outbox events. No keys, signed endpoints or order-submission
endpoints are used.

For the run chart, fetch candles with the run's `request.symbol` and
`request.interval`. The `1d` series uses the canonical fixture unchanged;
the `15m` series reuses its OHLCV and signal rows on a deterministic
15-minute synthetic grid. Neither series represents market data.

Chart timestamps (`time`, `signal_time`, `fill_time`, drawdown peak/trough)
are UTC Unix **seconds**, not milliseconds; `created_at` is ISO 8601.
Prices, fees, volumes, position sizes, cash, equity, drawdown fractions and
PnL are **decimal strings**. Convert only at the chart display boundary;
e.g. Lightweight Charts uses `{time, open: Number(open), ...}` for candles
and `{time, value: Number(equity)}` for equity. Put BUY/SELL markers on
`fill.fill_time` (execution at the next bar's open), not `fill.signal_time`
(the signal bar). Unfilled signals produce no marker; all backtests are
historical simulations and never place exchange orders. Binance coin runs use
public Spot candles only; the canonical offline engine remains SYNTH-only.

## Manual paper trading

All routes below require the authenticated admin session and scope records to
that username. The account is lazily seeded with 10,000 virtual USDT on first
account/order use. Balances include `free` and `locked`; equity includes USDT
and priced non-USDT holdings using the latest 1m close, skipping holdings
with no available price. Amounts are decimal strings.

| Method and path | Contract |
| --- | --- |
| `GET /api/v1/paper/account` | `{balances:[{asset,free,locked}],equity_usdt,starting_usdt,pnl_usdt}`. |
| `GET /api/v1/paper/execution-costs?lookback_days=90` | Owner-scoped `ExecutionCosts`; lookback defaults to 90 days and is bounded 1–365. Samples are linked spot bot-intent MARKET fills, compared with the same symbol/interval candle open at the next interval; missing references are counted. `configured_maker_fee_rate`, `configured_taker_fee_rate`, `configured_slippage_bps` and `configured_depth_participation` expose the non-secret paper execution assumptions active in the backend process so forward evidence can be compared with the intended protocol. Overall and symbol/interval summaries include mean, median, p10/p90 slippage, standard error, fee rate and median delay. Suggestions are returned only with at least 30 referenced fills and are advisory; `bots` splits the window's costs per owned bot: spot fills (all in-window, `measured_fills` with a next-open reference), hedge open/close actions from `paper_account_movements`, `turnover_usdt`, `fees_usdt`, `slippage_usdt` (measured spot fills against the next open; negative is improvement), `funding_usdt` (hedge funding received +/paid −) and `net_cost_usdt` = fees + slippage − funding. The BFF returns `{ok:true,costs}` (ADR 033). |
| `GET /api/v1/paper/bots/capital` | Owner-scoped `PaperBotCapitalReport`. Per bot: `capital_usdt`, cash = capital − spot buys (with fees) + spot sells (net of fees) + hedge journal deltas, holdings and open hedge marked at the latest stored 1m candle close (the same mark account equity uses), `equity_usdt`, `pnl_usdt`, `return_pct` on its own capital, fees and fills. `capital_exceeded` flags a bot whose cash went negative (the shared account funded it), `hedge_journal_gap` an open hedge without its `hedge_open` journal row, `unmarked_symbols` holdings with no mark (valued at 0). Totals: allocated capital, account equity/P&L, sum of bot P&L and `unattributed_pnl_usdt` = account P&L − (bot P&L − open hedge marks), since account equity holds an open hedge at its margin; the remainder comes from manual orders and deleted bots. Never seeds a paper account. BFF: `GET /api/paper/bots/capital` returns `{ok:true,capital}`. Read-only; orders and bot state are untouched (ADR 042). |
| `GET /api/v1/paper/risk` | Returns per-admin limits, halt state, UTC day-start equity, current equity, daily PnL, remaining loss allowance and aggregate open paper hedge margin (`hedge_margin_usdt`, `hedge_margin_pct`; null when unsafe to assess). |
| `PUT /api/v1/paper/risk` | Strict decimal strings for `max_order_notional_usdt`, `max_position_pct`, `daily_loss_limit_usdt`, and `max_hedge_margin_pct`; all are required and >0, notional/loss ≤1,000,000 and percentages ≤100. Unknown fields are rejected. Any effective risk-limit change writes a `paper.risk.update` intervention audit row with only the changed fields. Resubmitting the current values leaves the settings row untouched. |
| `POST /api/v1/paper/risk/halt` | Sets halt state/time, stops running bots, cancels all open orders and releases reservations atomically; returns status and `cancelled_orders`. Halt audit rows carry the cancelled-order count plus the count/ids of bots stopped. A repeat while already halted preserves the original halt timestamp and, when no residual active order is cancelled and no residual running bot is stopped, writes no new intervention audit row. |
| `POST /api/v1/paper/risk/resume` | Clears the halt state/time and returns risk status. Repeating resume while not halted is a no-op and does not touch the settings row or write a new audit intervention. |
| `POST /api/v1/paper/orders` | Body `{symbol,side,type,quantity,limit_price?,stop_price?}`. MARKET forbids prices; LIMIT requires `limit_price`; STOP_LIMIT requires positive `stop_price` and `limit_price`. Quantity/stop price use `^[0-9]{1,10}(\.[0-9]{1,8})?$`. Notional must be ≥5 USDT or returns `422 min_notional`. Extra keys are rejected. Successful manual creation writes a `paper.order.create` intervention audit row (ADR 039). |
| `GET /api/v1/paper/orders?status=open&limit=50` | Returns `{orders:[...]}`; `status` may be `open`, `filled` or `cancelled`; limit is 1–100 and defaults to 50. Optional `symbol` filters orders before the limit. `open` also returns `partially_filled` orders. Each order has `filled_quantity`; `fill_price` is the volume-weighted price of its fills and `fee` their sum. |
| `GET /api/v1/paper/orders/{id}/fills` | Returns `{fills:[{seq,price,quantity,fee,liquidity,filled_at}]}` for an owned order, oldest first; `liquidity` is `maker` or `taker`. Unknown/not-owned is `404`. |
| Paper execution | Orders fill against the public depth snapshot. MARKET and marketable LIMIT walk the book as taker, using at most `QT_PAPER_DEPTH_PARTICIPATION` (0.25) of each level; a MARKET order that cannot fill completely is `409 insufficient_liquidity`, and with no snapshot `503 depth_unavailable`. LIMIT remainders stay `partially_filled` and fill at the limit as maker once the opposite side trades through it. |
| `POST /api/v1/paper/orders/{id}/cancel` | Cancels an owned open order and releases its reservation. Unknown/not-owned is `404`; a non-open order is `409` with `order_not_open`. Operator cancellation writes a `paper.order.cancel` intervention audit row, including when the target was bot-generated (ADR 039). |

Market orders execute at the latest 1m candle close. A missing or older-than-
5-minute candle returns `503` with `{"detail":"price_unavailable"}`. The
default fee is 0.1% of notional, charged in USDT on both sides. MARKET BUY
requires free USDT for notional plus fee; MARKET SELL requires free base
asset. Insufficient funds returns `409` with `insufficient_balance` and
changes no state.

MARKET, LIMIT and STOP_LIMIT order notional must be at least 5 USDT, using the latest
1-minute close for MARKET orders and `limit_price` for LIMIT/STOP_LIMIT orders. Smaller
orders return `422` with `{"detail":"min_notional"}` and do not change balances.

Paper risk defaults are 5000 USDT maximum BUY notional, 50% maximum position,
500 USDT daily loss and 25% maximum aggregate open hedge margin. The first snapshot per UTC day records day-start
equity. Increase-exposure risk valuation requires every positive non-USDT holding to have a positive 1m close no
older than five minutes. Before a BUY, a missing or stale mark returns `503` with `price_unavailable` and does not
write an incomplete day-start baseline; during matching, it pauses BUY fills for that account. BUY checks otherwise
run in order: `risk_halted`, `risk_order_notional`, `risk_daily_loss`, then `risk_position_limit`. SELL skips
BUY-only limits; halt blocks both sides. The worker snapshots after matching in its own transaction.

LIMIT/STOP_LIMIT BUY reserves `quantity × limit_price × (1 + fee_rate)` USDT;
SELL reserves the base quantity. The worker syncs first, then matches open
limits once per minute against the latest 1m close. A STOP_LIMIT BUY triggers
at close ≥ stop; a SELL triggers at close ≤ stop. Matching checks its limit
rule in that same pass. Fills use the limit price, not the candle close. This
is close-based paper matching, not a live order book or execution
guarantee. These orders use separate `paper_trade_orders` and `paper_balances`
tables; synthetic replay continues using its existing tables.

## Exchange orders (testnet and guarded mainnet)

Off unless `QT_EXCHANGE_MODE=testnet` and both testnet key variables are set;
`live` (Binance mainnet, real money) is refused at startup unless
`QT_LIVE_TRADING=real-money`; `sandbox` is then `mainnet`, orders are manual
only and capped at 20 USDT each (ADR 013). All routes need the admin session.

| Route | Purpose |
| --- | --- |
| `GET /api/v1/live/status` | Mode, `sandbox` (`testnet` or `demo`), whether credentials are set, halts, open breaks, last reconciliation |
| `PUT`/`DELETE /api/v1/live/credentials` | Store or remove the caller's own sandbox API key. `PUT` takes `api_key`, `api_secret` and `password`, checks the key with a signed read on the sandbox, and stores it encrypted. Returns the status with `credentials_source` (`user`, `shared` or null) and the last 4 characters of the key; the key and secret are never returned. `409 open_orders_exist` while the caller has open exchange orders, unless the new key belongs to the exchange account already stored; `409 exchange_bots_active` while an exchange bot of the caller runs or holds a position. An order placed across a key change is refused with `409 credentials_changed`. Successful update/delete writes `credentials.update`/`credentials.delete` intervention rows with non-secret before/after configured state and evidence-window guidance (ADR 039). `422 credentials_rejected`, `503 credentials_storage_disabled` without `QT_CREDENTIALS_KEY` |
| `GET`/`PUT /api/v1/live/risk` | Per-user limits; turning `live_enabled` on or increasing any limit needs `password` (403 otherwise; 429 after 5 attempts in 15 minutes). Only effective changes mutate the settings and write a `risk.update` audit row with changed before/after fields and evidence-window guidance |
| `POST /api/v1/live/risk/halt`, `/resume` | User kill switch; halt cancels open exchange orders. `cancelled_orders` counts only cancellations confirmed by that sweep, not orders the exchange reports as already terminal or never submitted; an acknowledged mirrored order missing from the exchange remains unresolved and counts as failed. Only confirmed cancellations write `order.cancel` audit rows. Resume takes `{password}` and requires confirmation. Repeating resume while neither user halt nor stored-key adapter-failure state remains is a no-op and writes no new `risk.resume` audit intervention |
| `GET /api/v1/live/account` | Exchange balances and USDT equity |
| `POST /api/v1/live/orders` | MARKET or LIMIT order through the risk gate; optional `client_request_id` UUID makes a manual request idempotent. Repeating the same key and order returns its existing result (except `pending_submit`, which returns 503); reusing it with a different username, symbol, side, type, quantity or limit price returns `409 idempotency_key_reused`. MARKET is sent as LIMIT IOC at the edge of the price band. Successful manual submissions write `order.submit` rows with manual-intervention and evidence-window detail (ADR 039); bot submissions are marked as bot-initiated. After submission, active orders are cancelled immediately if a user, global, or applicable shared-key exchange halt arrived during the send. |
| `GET /api/v1/live/orders`, `POST /api/v1/live/orders/{id}/cancel` | Mirror of exchange orders. Cancel returns the updated mirror; when the exchange reports that the target was already terminal or a pending submission never reached the exchange, that settlement is not counted or audited as an operator cancellation; an acknowledged mirrored order missing from the exchange is unresolved and returns `503 exchange_unavailable` |
| `GET /api/v1/live/activity?symbol=BTCUSDT` | Read-only sandbox mirror activity for the caller and the selected symbol: active and recent terminal orders since the most recent sandbox binding, and their actual recorded fills. Empty in paper/live mode or while the mirror is bound to another environment. |
| `GET /api/v1/live/reconciliation`, `POST .../{id}/resolve` | Breaks found by reconciliation |
| `POST /api/v1/ops/trading-halt`, `/trading-resume` | Global kill switch; also refuses paper orders and prevents paper LIMIT/STOP_LIMIT matching. Resume takes `{password}` and requires confirmation; it also lifts `exchange_halt`. Repeating resume while no halt or adapter-failure state remains is a no-op and writes no new audit intervention. |

The dashboard reaches these only through the Next.js BFF: `/api/live/status`,
`/api/live/account`, `/api/live/risk` (`GET`/`PUT`), `/api/live/risk/halt|resume`,
`/api/live/orders` (`GET`/`POST`), `/api/live/orders/{id}/cancel`, `/api/live/activity`,
`/api/live/reconciliation`, `/api/live/reconciliation/{id}/resolve` and
`/api/ops/trading-halt|resume`. Each needs the session cookie; state changes
also need a same-origin request. The BFF validates order, risk and password-confirmation bodies with
an allowlist before forwarding and returns `{ok:false,error}` with the
backend's status and error code. Order rate limits stay in the backend.

A bot created with `"venue": "exchange"` (default `"paper"`; `409
exchange_mode_paper` when the backend runs in paper mode) sends its intents to
the sandbox as MARKET orders through the same risk gate, so it trades only
while `live_enabled` is on and no halt is set. Its orders appear in
`GET /api/v1/live/orders` with `bot_id`. The intent ID is the order ID, so an
intent is never submitted twice; an order with an unknown outcome keeps the
intent pending until reconciliation settles it.

`"venue": "live"` creates a real-money bot ([ADR 017](../.adr/017-mainnet-consensus-bots.md)): strategies with walk-forward research are allowed, subject to a matching approved run at creation and every start. The schema accepts any strategy at the fixed entry size, but `consensus` remains blocked by `research_required` because it has no walk-forward run. The linked live run must not use `risk_pct`. Live bots require `password` confirmation on creation and every start (403 without it; 429 when rate-limited), `order_notional_usdt` exactly `10`, no `risk_pct`, and only while the backend runs in `live` mode (`409 live_bots_disabled`; an `exchange` bot is refused on mainnet). Each entry is 10 USDT and the user's `live` bots together hold at
most 50 USDT; a further entry is rejected with `live_bot_capital`. A Bitcoin-guard half sale below the symbol's
minimum notional sells the whole position. A `live` bot that still holds a position cannot be deleted
(`409 bot_position_open`) while the account holds a sellable lot of its coin.

`controls.exchange_halt` is set after five consecutive exchange failures
(for example Binance testnet maintenance). It refuses exchange orders only;
paper orders continue.

Order errors: `409` with `exchange_mode_paper`, `global_halt`, `exchange_halt`, `sandbox_switch_pending`,
`live_disabled`, `live_order_cap`, `live_bots_disabled`, `live_bot_capital`, `risk_halted`, `stream_gap`, `risk_open_orders`,
`risk_price_band`, `risk_order_notional`, `insufficient_balance`,
`risk_daily_loss`, `risk_position_limit`, `risk_total_exposure`,
`filter_lot_size`, `filter_price`, `filter_notional` or `exchange_rejected`; `429 order_rate_limited` with `Retry-After`; `503` with
`exchange_credentials_missing`, `exchange_unavailable` or
`rate_limit_unavailable`. A `201` with `status: pending_submit` means the
exchange did not answer; reconciliation settles it. Resume returns
`409 open_reconciliation_breaks` while a break is unresolved.

## Knowledge base and advisory RAG

All routes require the authenticated admin session. The BFF uses same-origin
CSRF checks for writes, sends no-store responses, and clears the session cookie
when FastAPI reports an expired or invalid session. Request bodies reject
unknown fields.

| Method and path | Contract |
| --- | --- |
| `GET /api/v1/ops/stream-health` | Bearer session. `{exchange, market, stream, window_seconds, collector:{connected,alive,heartbeat_age_seconds,last_message_age_seconds,reconnects,bars_repaired}, series:{live,backfilling,gap,stale,not_live:[{symbol,timeframe,status,last_closed_time}]}, lag_seconds:{close_to_persisted,relay,consumer}, outbox:{unpublished,oldest_unpublished_age_seconds}, redis:{entries,over_max_entries,groups:[{name,pending,lag,oldest_pending_age_seconds}]}, dead_letters}`. Each lag is `{p50,p95,p99,samples}` in seconds (nearest rank) over outbox events created in the last 24 hours; values are `null` with no samples. Read-only; `collector.connected` is true only while the collector's 60 s heartbeat key exists, and a `live` series whose cursor is more than one bar plus the grace behind counts as `stale`. |
| `GET /api/v1/ops/alerts` | Bearer session. `{checked_at, checks:[{key,kind,severity,detail}], alerts:[{key,kind,severity,detail,status,opened_at,last_seen_at,resolved_at,reopen_count}]}`. `checks` are evaluated on read; `alerts` are the open and last-24h resolved rows recorded by the worker/collector sweeps; bot alerts are limited to the caller's own bots. Read-only. |
| `GET /api/v1/ops/deployment` | Bearer session. `{revision,branch,dirty,deployed_at,migration_revision}`. Revision/branch/dirty/deploy timestamp come from non-secret build-time `QT_DEPLOY_*` values exported by `deploy/export-revision.sh` and baked into the backend image; each is `null` when unavailable or invalid. `migration_revision` is the live `alembic_version` row. When provenance is present, API startup also writes one deduplicated `deployment.backend` intervention audit row for the observed provenance/migration combination (ADR 039). Read-only; the BFF proxies it as `/api/ops/deployment` with `{ok:true,deployment}`. |
| `GET /api/v1/ops/audit-log` | Bearer session. Query `limit` 1–200 (default 50), optional `before_id` for stable newest-first pagination and optional exact lowercase `action`. Returns caller-owned plus `system` rows as `{entries:[{id,username,action,detail,created_at}]}`, newest first. Read-only. Detail is defensively redacted after NFKC/casefold normalization and punctuation-insensitive matching for keys containing password/passphrase, secret, token, API/access/private key, session, cookie or credential markers; keys that remain non-ASCII fail closed as uninspectable, and normal audit rows must not store those values. The BFF proxies it as `/api/ops/audit-log` with `{ok:true,entries}`. |
| `GET /api/v1/events` | Bearer session. `text/event-stream` of refresh hints for the signed-in admin: `ready` (on every connect), `order.updated`, `order.filled`, `bot.event`, `risk.halted`; `data` is `{}`. The stream ends after ten minutes and the client reconnects. The BFF proxies it at `/api/events` with the session cookie. |
| `GET /api/v1/knowledge/status` | `{firecrawl_configured, vertex_configured, sources_ready, chunks}`. |
| `GET /api/v1/knowledge/sources` | `{sources:[{id,url,title,status,error,chunks_count,last_crawled_at,created_at}]}`. Sources are shared across authenticated admins. |
| `POST /api/v1/knowledge/sources` | Body `{url}`; HTTPS, at most 2048 characters, no IP literal, `localhost` or `*.local` host; URL fragments are stripped and empty paths normalize to `/`. Returns 201 and enqueues ingestion. Duplicate URLs or more than 200 sources return 409. Without `QT_FIRECRAWL_API_KEY`, returns 503 `firecrawl_unavailable`. |
| `POST /api/v1/knowledge/sources/{id}/recrawl` | Enqueues a source crawl and returns 202 `{status:"queued"}`; without `QT_FIRECRAWL_API_KEY`, returns 503 `firecrawl_unavailable`. |
| `DELETE /api/v1/knowledge/sources/{id}` | Deletes a source and its chunks; returns 204. |
| `POST /api/v1/knowledge/ask` | Body `{question}` with 3–1000 non-whitespace characters. Returns `{answer,citations,model}`; citations are ordered `{n,source_id,url,title,snippet}` records. At most 20 questions per user per 10 minutes; further asks return 429 `rate_limited`. |
| `GET /api/v1/knowledge/queries?limit=20` | `{queries:[{id,question,answer,citations,model,created_at}]}` for the authenticated user's history; limit is 1–50. |

The ingest worker uses Firecrawl REST v1, splits Markdown into at most 200
overlapping chunks per source, and stores 768-dimensional Vertex embeddings
with cosine-distance retrieval. Weekly recrawls run Sunday at 03:00 UTC and
skip sources updated within six days. RAG retrieves up to six passages and
instructs Gemini to use only those untrusted passages, cite them inline, and
answer in the question's language in no more than 250 words. With no matching
chunks it returns exactly `Chưa có kiến thức phù hợp trong thư viện. Hãy thêm
nguồn ở tab Knowledge.` without calling Gemini. The answer is education, not
financial advice; the LLM cannot place or change orders, bots, or risk settings.

Telegram notifications (worker only, no API): with `QT_TELEGRAM_BOT_TOKEN` and
`QT_TELEGRAM_CHAT_ID` set, `backend/telegram.py: tick` runs every minute and
sends bot orders and refusals and trading halts committed since the last tick,
with alerts arriving about 5 minutes after the event, and once per UTC day
after 00:05 the previous day's PnL from the opening equity snapshots plus a
read-only A6b status section for running, researched supported bots. Decaying
bots are named in a warning immediately below the title; it repeats each UTC
day while decay persists. The monitor section is sent even without equity
snapshots and cannot change bot or order state. Without both values the worker
does nothing.

Optional backend configuration: `QT_FIRECRAWL_API_KEY`,
`QT_GCP_PROJECT`, `QT_VERTEX_LOCATION` (default `global`),
`QT_GEMINI_MODEL` (default `gemini-3-flash-preview`), and
`QT_EMBEDDING_MODEL` (default `text-multilingual-embedding-002`). Vertex authentication
uses Application Default Credentials through `GOOGLE_APPLICATION_CREDENTIALS`;
production mounts `deploy/gcp-wif.json` read-only only when that file exists.

## Sandbox training

Both endpoints require the same administrator session as other private
FastAPI routes. The Next.js `/training` page reads them server-side.

| Endpoint | Result |
| --- | --- |
| `GET /api/v1/training/status` | Sandbox and worker status/heartbeat, selected universe, open or pending positions, latest market/coin sentiment and source URLs, and learned weights and PnL grouped by pair/setup. Statistics use the latest 500 closed trips. |
| `GET /api/v1/training/lessons?limit=30&offset=0` | Newest closed trips, with string decimal quantities and USDT values, fee amounts by asset, TA/news snapshots, exit reason and Vietnamese lesson. Limit is 1–100; offset is nonnegative. |

## Other planned surfaces, not implemented

Only the drafts below are unimplemented; do not wire UI calls to them yet.
The manual paper desk above is a separate feature from the synthetic replay
CLI and does not expose replay orders.

| Surface | Draft shape |
| --- | --- |
| `GET/POST /api/v1/bots`, `GET/PATCH/DELETE /api/v1/bots/{id}` | Future strategy automation and configuration; not part of manual account-scoped paper orders. |
| `GET /api/v1/bots/{id}/orders`, `GET /api/v1/bots/{id}/fills` | Future bot-scoped event and fill history. |
| `GET /api/v1/pnl` | `{currency, realized, unrealized, total, as_of}` (separate from backtest summaries). |
| `WS /ws/events` | Draft BFF-mediated envelope `{id, type, occurred_at, data}` with types `order.updated`, `fill.created`, `pnl.updated`; data uses the matching shape above. |
| `GET/POST /api/v1/exchange-keys`, `DELETE /api/v1/exchange-keys/{id}` | Future write-only secret; return metadata only: `{id, exchange, label, masked_key, environment, created_at}`. Require Read + applicable Spot/Futures Trade, Withdraw disabled, fixed VPS IP allowlisted. |
| `GET /api/v1/billing/plans`, `POST /api/v1/billing/checkout`, `POST /api/v1/billing/webhook` | Plan `{id, name, price, currency, interval}`; checkout `{plan_id}` → `{checkout_url}`; provider-signed webhook. No payment integration active. |

## Internal synthetic candle stream (not a BFF API)

`qt:synthetic:candles` uses Redis Stream fields (all strings), for example:

```json
{"type":"candle.closed","event_id":"<outbox UUID>","exchange":"synthetic","market":"fixture","symbol":"SYNTH","timeframe":"15m","open_ts":"2026-01-05T00:00:00+00:00"}
```

Deduplicate using `event_id`, not the Redis-generated entry ID. The
`paper-strategy` consumer group acknowledges only after the associated
PostgreSQL transaction commits.
