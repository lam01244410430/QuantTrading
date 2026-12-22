import asyncio
import logging
from functools import partial
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
from os import environ
from uuid import UUID

import httpx
from quanttrading.constants import EQUITY_COLUMNS, FILL_COLUMNS
from quanttrading.engine import simulate
from quanttrading.validation import Rejected, parameters, validate
from . import alpha_study, credentials, exchange, history, live, market, robustness, runs, studies
from .coin_backtest import simulate_coin
from .composite import simulate_composite, walk_forward_composite
from .database import candles, create_engine
from .logistic import walk_forward_logistic
from .manifest import build_manifest
from .portfolio import align, simulate_portfolio
from .funding import attach_funding
from .metrics import BARS_PER_YEAR, compute_metrics
from .schemas import RANGE_MAX_BARS, BacktestRequest, BacktestResult, HistoryCoverage, Manifest
from .synthetic import FIXTURE, closed_series, source_bytes
from .strategies import CONSENSUS_WARMUP
from .walk_forward import walk_forward
from .rotation import simulate_rotation, walk_forward_rotation

logger = logging.getLogger(__name__)

DOCKER_HEALTH_KEY = "qt:worker:arq-health"
DOCKER_HEALTH_TTL_MS = 15_000
DOCKER_HEALTH_INTERVAL_SECONDS = 5.0


async def docker_health(redis, *, sleep=asyncio.sleep) -> None:
    """Keep the container health sentinel fresh even when every ARQ job slot is occupied."""
    while True:
        try:
            await redis.psetex(DOCKER_HEALTH_KEY, DOCKER_HEALTH_TTL_MS, "alive")
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.warning("Worker container heartbeat failed")
        await sleep(DOCKER_HEALTH_INTERVAL_SECONDS)


def unix_time(value: str) -> int | None:
    return int(datetime.fromisoformat(value).timestamp()) if value else None


def simulate_result(raw: bytes, request: BacktestRequest) -> BacktestResult:
    filename = FIXTURE.name if request.interval == "1d" else "fixture_v1_basic_synthetic_15m.csv"
    fills, equity, summary = simulate(
        validate(raw),
        parameters(request.starting_capital, request.position_size, request.fee_rate),
        filename,
        sha256(raw).hexdigest(),
    )
    summary["max_drawdown_peak_time"] = unix_time(summary.pop("max_drawdown_peak_timestamp"))
    summary["max_drawdown_trough_time"] = unix_time(summary.pop("max_drawdown_trough_timestamp"))

    points = []
    for row in equity:
        point = dict(zip(EQUITY_COLUMNS, row, strict=True))
        point["time"] = unix_time(point.pop("timestamp"))
        points.append(point)

    executions = []
    for row in fills:
        fill = dict(zip(FILL_COLUMNS, row, strict=True))
        fill["id"] = int(fill.pop("fill_id"))
        fill["signal_time"] = unix_time(fill.pop("signal_timestamp"))
        fill["fill_time"] = unix_time(fill.pop("fill_timestamp"))
        executions.append(fill)
    result = BacktestResult.model_validate({
        "summary": summary, "equity_curve": points, "fills": executions,
    })
    return result.model_copy(update={
        "metrics": compute_metrics(
            result.equity_curve, result.fills, request.interval, Decimal(request.starting_capital),
        ),
    })


def coverage_of(rows, interval: str) -> HistoryCoverage | None:
    if not rows:
        return None
    first, last = rows[0]["open_ts"], rows[-1]["open_ts"]
    return HistoryCoverage(
        first_time=int(first.timestamp()), last_time=int(last.timestamp()),
        bars=len(rows), missing_bars=(last - first) // history.STEPS[interval] + 1 - len(rows),
    )


def _needs_funding(request: BacktestRequest) -> bool:
    if request.rotation:
        # A hedge run needs BTC funding prints even though its feature is
        # momentum: the engine raises "hedge requires funding data" without
        # them (design/short-hedge §6).
        if request.rotation.hedge is not None and request.rotation.hedge.enabled:
            return True
        if request.rotation.feature == "composite":
            return any(
                component.feature == "funding_rate"
                for component in request.rotation.composite.components
            )
        return request.rotation.feature == "funding_rate"
    if request.composite:
        return any(component.feature == "funding_rate" for component in request.composite.score.components)
    if request.logistic:
        return any(feature.feature == "funding_rate" for feature in request.logistic.features)
    return False


async def load_symbol_bars(connection, symbol, interval, start_time=None, end_time=None):
    """Closed bars for a coin run and what they cover.

    A date range uses every stored bar inside it. Without one the run keeps the
    latest 1000 bars, cut back to the newest stretch that has no hole.
    """
    query = closed_series(symbol, interval)
    step = history.STEPS[interval]
    if start_time is not None:
        rows = list((await connection.execute(query.where(
            candles.c.open_ts >= datetime.fromtimestamp(start_time, timezone.utc),
            candles.c.open_ts < datetime.fromtimestamp(end_time, timezone.utc),
        ).order_by(candles.c.open_ts).limit(RANGE_MAX_BARS))).mappings().all())
    else:
        rows = list((await connection.execute(
            query.order_by(candles.c.open_ts.desc()).limit(1000)
        )).mappings().all())
        rows.reverse()
        segment_start = len(rows) - 1
        while segment_start > 0 and rows[segment_start]["open_ts"] - rows[segment_start - 1]["open_ts"] == step:
            segment_start -= 1
        rows = rows[segment_start:]
    return rows, coverage_of(rows, interval)


async def load_bars(connection, request: BacktestRequest):
    return await load_symbol_bars(
        connection, request.symbol, request.interval, request.start_time, request.end_time,
    )


async def run_backtest(ctx, run_id: str) -> None:
    engine = ctx["engine"]
    rid = UUID(run_id)
    request = await runs.claim_run(engine, rid)
    if request is None:
        return
    try:
        async with asyncio.timeout(runs.JOB_TIMEOUT):
            query = closed_series(request.symbol, request.interval)
            if request.symbol == "SYNTH":
                async with engine.connect() as connection:
                    rows = (await connection.execute(
                        query.order_by(candles.c.open_ts)
                    )).all()
                result = await asyncio.to_thread(simulate_result, source_bytes(rows), request)
            else:
                async with engine.connect() as connection:
                    rows, coverage = await load_bars(connection, request)
                params = request.params or {}
                warmup = 0 if request.rotation else (
                    max(component.period for component in request.composite.score.components)
                    + request.composite.zscore_bars - 1
                ) if request.composite else (
                    max(feature.period for feature in request.logistic.features)
                    + max(request.walk_forward.grid["zscore_bars"]) - 1
                    if request.logistic and request.walk_forward
                    else params["slow"] if request.strategy == "sma_cross"
                    else params["period"] + 1 if request.strategy in ("rsi_reversion", "breakout", "momentum")
                    else CONSENSUS_WARMUP if request.strategy == "consensus"
                    else params["period"]
                )
                search = request.walk_forward
                series = None
                if request.rotation:
                    series = {request.symbol: rows}
                    async with engine.connect() as connection:
                        for symbol in request.rotation.symbols[1:]:
                            series[symbol], _ = await load_symbol_bars(
                                connection, symbol, request.interval, request.start_time, request.end_time,
                            )
                    series = align(series)
                    rows = series[request.symbol]
                    coverage = coverage_of(rows, request.interval)
                elif request.portfolio:
                    series = {request.symbol: rows}
                    async with engine.connect() as connection:
                        for symbol in request.portfolio.symbols[1:]:
                            series[symbol], _ = await load_bars(
                                connection, request.model_copy(update={"symbol": symbol}),
                            )
                    series = align(series)
                    rows = series[request.symbol]
                    # The run covers the bars every coin has.
                    coverage = coverage_of(rows, request.interval)
                if coverage is not None and coverage.missing_bars > 0:
                    await runs.finish_run(engine, rid, error="data_gap")
                    return
                minimum = search.train_bars + search.test_bars if search else warmup + 2
                if len(rows) < minimum:
                    await runs.finish_run(engine, rid, error="insufficient_data")
                    return
                if _needs_funding(request):
                    async with engine.connect() as connection:
                        if request.rotation:
                            for symbol, symbol_rows in series.items():
                                series[symbol] = await attach_funding(
                                    connection, symbol, request.interval, symbol_rows,
                                )
                            rows = series[request.symbol]
                        else:
                            rows = await attach_funding(
                                connection, request.symbol, request.interval, rows,
                            )
                if request.rotation:
                    # The hedge leg accrues funding on the hedge symbol's
                    # prints (BTCUSDT); the buckets were attached above by
                    # _needs_funding. Without them the engine refuses a hedge
                    # run, so a disabled hedge passes None and runs unchanged.
                    funding_btc = None
                    if request.rotation.hedge is not None and request.rotation.hedge.enabled:
                        funding_btc = [
                            bar["funding"] for bar in series[request.rotation.hedge.hedge_symbol]
                        ]
                    simulate = (
                        partial(
                            walk_forward_rotation, rotation=request.rotation, search=search,
                            interval=request.interval, funding_btc=funding_btc,
                        )
                        if search else partial(
                            simulate_rotation, rotation=request.rotation, interval=request.interval,
                            funding_btc=funding_btc,
                        )
                    )
                    result = await asyncio.to_thread(
                        simulate,
                        series,
                        allocation_pct=Decimal(request.allocation_pct),
                        fee_rate=Decimal(request.fee_rate),
                        starting_capital=Decimal(request.starting_capital),
                        slippage_bps=Decimal(request.slippage_bps),
                    )
                elif request.composite:
                    simulate = (
                        partial(
                            walk_forward_composite,
                            composite=request.composite,
                            search=search,
                            interval=request.interval,
                        )
                        if search else partial(
                            simulate_composite,
                            composite=request.composite,
                        )
                    )
                    result = await asyncio.to_thread(
                        simulate,
                        rows,
                        allocation_pct=Decimal(request.allocation_pct),
                        fee_rate=Decimal(request.fee_rate),
                        starting_capital=Decimal(request.starting_capital),
                        source_label=f"binance-spot:{request.symbol}:{request.interval}",
                        slippage_bps=Decimal(request.slippage_bps),
                    )
                elif request.logistic:
                    simulate = partial(
                        walk_forward_logistic,
                        logistic=request.logistic,
                        search=search,
                        interval=request.interval,
                    )
                    result = await asyncio.to_thread(
                        simulate,
                        rows,
                        allocation_pct=Decimal(request.allocation_pct),
                        fee_rate=Decimal(request.fee_rate),
                        starting_capital=Decimal(request.starting_capital),
                        source_label=f"binance-spot:{request.symbol}:{request.interval}",
                        slippage_bps=Decimal(request.slippage_bps),
                    )
                else:
                    simulate = (
                        partial(walk_forward, search=search, interval=request.interval) if search
                        else partial(
                            lambda _rows, source_label, **options: simulate_portfolio(series, **options),
                            interval=request.interval, weighting=request.portfolio.weighting,
                            rebalance_bars=request.portfolio.rebalance_bars,
                        ) if request.portfolio
                        else simulate_coin
                    )
                    if request.strategy == "consensus" and history.STEPS[request.interval] <= timedelta(hours=1):
                        # The Bitcoin drop guard is a one-hour rule, so it applies to bars of an hour or less.
                        async with engine.connect() as connection:
                            guard_closes = {row.open_ts: row.close for row in await connection.execute(
                                closed_series("BTCUSDT", request.interval).with_only_columns(
                                    candles.c.open_ts, candles.c.close,
                                ).where(candles.c.open_ts >= rows[0]["open_ts"] - timedelta(hours=1))
                            )}
                        simulate = partial(simulate, guard_closes=guard_closes, guard_window=timedelta(hours=1))
                    result = await asyncio.to_thread(
                        simulate,
                        rows,
                        strategy=request.strategy,
                        params=params,
                        allocation_pct=Decimal(request.allocation_pct),
                        risk_pct=Decimal(request.risk_pct) if request.risk_pct else None,
                        fee_rate=Decimal(request.fee_rate),
                        starting_capital=Decimal(request.starting_capital),
                        source_label=f"binance-spot:{request.symbol}:{request.interval}",
                        slippage_bps=Decimal(request.slippage_bps),
                    )
                report = result.walk_forward
                found = await asyncio.to_thread(
                    robustness.analyse,
                    [float(point.equity) for point in result.equity_curve],
                    result.fills,
                    BARS_PER_YEAR[request.interval],
                    trials=report.combinations if report else 1,
                    trial_variance=float(report.sharpe_variance or 0) if report else 0.0,
                )
                result = result.model_copy(update={"history": coverage, "robustness": found})
    except Rejected as exc:
        await runs.finish_run(engine, rid, error=exc.issues[0].code)
    except ValueError as exc:
        if str(exc) != "insufficient_data":
            raise
        await runs.finish_run(engine, rid, error="insufficient_data")
    except TimeoutError:
        await runs.finish_run(engine, rid, error="job_timeout")
    else:
        manifest = await asyncio.to_thread(
            build_manifest, config=request.model_dump(mode="json"),
            data_sha256=getattr(result.summary, "input_sha256", None) or "unknown",
        )
        result = result.model_copy(update={"manifest": Manifest(**manifest)})
        await runs.finish_run(engine, rid, result=result.model_dump(mode="json"))


async def run_study(ctx, study_id: str) -> None:
    engine = ctx["engine"]
    sid = UUID(study_id)
    request = await studies.claim_study(engine, sid)
    if request is None:
        return
    try:
        async with asyncio.timeout(studies.JOB_TIMEOUT):
            series = {}
            async with engine.connect() as connection:
                for symbol in request.symbols:
                    series[symbol], _ = await load_symbol_bars(
                        connection, symbol, request.interval, request.start_time, request.end_time,
                    )
            series = align(series)
            coverage = coverage_of(series[request.symbols[0]], request.interval) if series else None
            if coverage is not None and coverage.missing_bars > 0:
                await studies.finish_study(engine, sid, error="data_gap")
                return
            if not series or len(series[request.symbols[0]]) < 200:
                await studies.finish_study(engine, sid, error="insufficient_data")
                return
            if any(feature.name == "funding_rate" for feature in request.features):
                async with engine.connect() as connection:
                    series = {
                        symbol: await attach_funding(connection, symbol, request.interval, symbol_rows)
                        for symbol, symbol_rows in series.items()
                    }
            result = await asyncio.to_thread(alpha_study.study, series, request)
    except TimeoutError:
        await studies.finish_study(engine, sid, error="job_timeout")
    else:
        await studies.finish_study(engine, sid, result=result.model_dump(mode="json"))


async def reconcile(ctx) -> None:
    await runs.reap_runs(ctx["engine"])
    await studies.reap_studies(ctx["engine"])


async def scheduled_market_tick(ctx) -> None:
    try:
        if environ.get("QT_MARKET_SYNC_ENABLED", "1") != "0" and environ.get("QT_MARKET_SOURCE", "rest") != "stream":
            async with httpx.AsyncClient(timeout=10.0) as client:
                await market.sync_market(ctx["engine"], client)
    except Exception:
        logger.warning("Market sync failed; continuing with limit-order matching")

    from .trading import match_limit_orders, snapshot_day_equity
    from .bots import run_paper_bots

    try:
        await snapshot_day_equity(ctx["engine"])
    except Exception:
        logger.warning("Paper equity snapshot failed before limit-order matching")
    try:
        await match_limit_orders(ctx["engine"])
    except Exception:
        logger.warning("Limit-order matching failed")
    try:
        if exchange.mode() == "paper":
            await run_paper_bots(ctx["engine"])
        else:
            async with httpx.AsyncClient(timeout=10.0) as client:
                await run_paper_bots(ctx["engine"], adapter=credentials.Accounts(ctx["engine"], client))
    except Exception:
        logger.warning("Paper bot execution failed")


# ARQ hands each job a copy of the worker context, so this lives in the module.
HISTORY_DONE: set = set()


async def backfill_history(ctx) -> None:
    if environ.get("QT_MARKET_SYNC_ENABLED", "1") == "0" or environ.get("QT_HISTORY_BACKFILL", "1") == "0":
        return
    async with httpx.AsyncClient(timeout=10.0) as client:
        await history.backfill(ctx["engine"], client, HISTORY_DONE)


async def reconcile_exchange(ctx) -> None:
    if exchange.mode() == "paper":
        return
    async with httpx.AsyncClient(timeout=10.0) as client:
        await live.reconcile(ctx["engine"], credentials.Accounts(ctx["engine"], client))


async def startup(ctx) -> None:
    exchange.mode()
    credentials.master_key()
    ctx["engine"] = create_engine()
    await reconcile(ctx)
    from . import user_stream
    ctx["user_stream"] = asyncio.create_task(user_stream.run(ctx["engine"]))
    ctx["docker_health"] = asyncio.create_task(docker_health(ctx["redis"]))


async def shutdown(ctx) -> None:
    ctx["user_stream"].cancel()
    ctx["docker_health"].cancel()
    await asyncio.gather(ctx["user_stream"], ctx["docker_health"], return_exceptions=True)
    await ctx["engine"].dispose()
