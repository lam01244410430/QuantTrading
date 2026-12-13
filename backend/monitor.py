"""Read-only bot decay and decision-parity monitoring (ADR 032)."""
from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import select

from quanttrading.metrics import sharpe

from . import market
from .alpha_study import _forward_returns, _spearman
from .bots import INTERVALS, _floor_utc
from .coin_backtest import simulate_coin
from .composite import _decision, _time_series_scores_for_bars
from .database import backtests, candles, paper_bot_intents, paper_bots
from .funding import attach_funding
from .metrics import BARS_PER_YEAR
from .schemas import BotMonitor, BotMonitorDifference, CompositeSignalSpec, INTERVAL_SECONDS
from .strategies import decide, indicators
from .walk_forward import _text as _walk_forward_text

MONITOR_MIN_BARS = 30
MONITOR_Z = Decimal("-2")
MONITOR_MAX_LIVE_BARS = 1500
MONITOR_MAX_WARMUP_BARS = 1000
MONITOR_STRATEGIES = {
    "sma_cross", "rsi_reversion", "ma_deviation", "breakout", "momentum", "composite",
}


def _utc(value) -> datetime:
    if isinstance(value, datetime):
        result = value
    elif isinstance(value, (int, float, Decimal)):
        result = datetime.fromtimestamp(float(value), timezone.utc)
    elif isinstance(value, str):
        if value.isdigit():
            result = datetime.fromtimestamp(int(value), timezone.utc)
        else:
            result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    else:
        raise ValueError("invalid timestamp")
    if result.tzinfo is None:
        result = result.replace(tzinfo=timezone.utc)
    return result.astimezone(timezone.utc)


def _seconds(value) -> int:
    return int(_utc(value).timestamp())


def _empty_monitor(status: str = "no_research") -> BotMonitor:
    return BotMonitor(
        status=status,
        reasons=[],
        live_start=None,
        live_bars=None,
        gap=None,
        live_return_pct=None,
        live_sharpe=None,
        research_sharpe=None,
        sharpe_z=None,
        live_fills=None,
        live_ic=None,
        research_ic=None,
        ic_z=None,
        ic_pairs=None,
        ic_horizon=None,
        decisions_matched=None,
        decisions_missed=None,
        decisions_extra=None,
        risk_exits=None,
        differences=[],
    )


def _research_range(run: Mapping) -> tuple[datetime, datetime] | None:
    folds = ((run.get("result") or {}).get("walk_forward") or {}).get("folds") or []
    if not folds:
        return None
    return _utc(folds[0]["test_start"]), _utc(folds[-1]["test_end"])


def _has_research(bot: Mapping, run: Mapping | None) -> bool:
    if (
        not bot.get("research_run_id")
        or not run
        or run.get("status") != "succeeded"
        or bot.get("strategy") not in MONITOR_STRATEGIES
    ):
        return False
    request = run.get("request") or {}
    if not request.get("walk_forward") or _research_range(run) is None:
        return False
    if bot["strategy"] == "composite":
        return bool(
            request.get("composite")
            and not request.get("rotation")
            and bot.get("signal_spec")
        )
    return bool(
        request.get("strategy") == bot["strategy"]
        and not request.get("composite")
        and not request.get("rotation")
    )


def _contiguous_warmup(
    rows: Sequence[Mapping],
    next_open: datetime,
    interval_seconds: int,
) -> list[Mapping]:
    if not rows or (next_open - _utc(rows[-1]["open_ts"])).total_seconds() != interval_seconds:
        return []
    start = len(rows) - 1
    while start > 0 and (
        _utc(rows[start]["open_ts"]) - _utc(rows[start - 1]["open_ts"])
    ).total_seconds() == interval_seconds:
        start -= 1
    return list(rows[start:])


def _decision_counts(
    expected: Sequence[tuple[datetime, str]],
    intents: Sequence[Mapping],
    live_opens: set[datetime],
    start: datetime,
    end: datetime,
) -> tuple[int, int, int, int, list[BotMonitorDifference]]:
    expected_by_time: dict[datetime, Counter] = {}
    actual_by_time: dict[datetime, Counter] = {}
    risk_exits = 0
    for timestamp, action in expected:
        expected_by_time.setdefault(_utc(timestamp), Counter())[action] += 1
    for intent in intents:
        timestamp = _utc(intent["open_ts"])
        if not start <= timestamp <= end:
            continue
        if intent.get("detail") in ("stop_loss", "btc_guard"):
            risk_exits += 1
            continue
        if timestamp in live_opens and intent["action"] in ("BUY", "SELL"):
            actual_by_time.setdefault(timestamp, Counter())[intent["action"]] += 1

    matched = missed = extra = 0
    differences: list[BotMonitorDifference] = []
    for timestamp in sorted(expected_by_time.keys() | actual_by_time.keys()):
        expected_actions = expected_by_time.get(timestamp, Counter()).copy()
        actual_actions = actual_by_time.get(timestamp, Counter()).copy()
        same = expected_actions & actual_actions
        matched += sum(same.values())
        expected_actions.subtract(same)
        actual_actions.subtract(same)
        missing = [action for action, count in expected_actions.items() for _ in range(max(0, count))]
        additional = [action for action, count in actual_actions.items() for _ in range(max(0, count))]
        missed += len(missing)
        extra += len(additional)
        if len(missing) == len(additional) == 1:
            differences.append(BotMonitorDifference(
                time=_seconds(timestamp), expected=missing[0], actual=additional[0],
            ))
        else:
            differences.extend(
                BotMonitorDifference(time=_seconds(timestamp), expected=action, actual=None)
                for action in missing
            )
            differences.extend(
                BotMonitorDifference(time=_seconds(timestamp), expected=None, actual=action)
                for action in additional
            )
    return matched, missed, extra, risk_exits, differences[:10]


def _composite_scores(bars: Sequence[Mapping], spec: CompositeSignalSpec) -> list[float | None]:
    return _time_series_scores_for_bars(
        bars, spec.components, [float(weight) for weight in spec.weights], spec.zscore_bars,
    )


def _ic(
    bars: Sequence[Mapping],
    spec: CompositeSignalSpec,
    horizon: int,
    start: int,
    end: int,
) -> tuple[float | None, int]:
    scores = _composite_scores(bars, spec)
    targets = _forward_returns(bars, horizon)
    pairs = [
        (scores[index], targets[index])
        for index in range(max(0, start), min(len(bars), end))
        if scores[index] is not None and targets[index] is not None
    ]
    return _spearman([pair[0] for pair in pairs], [pair[1] for pair in pairs]), len(pairs)


def _decimal_text(value: Decimal | None) -> str | None:
    return _walk_forward_text(value)


def compute_monitor(
    bot: Mapping,
    run: Mapping | None,
    bars: Sequence[Mapping],
    research_bars: Sequence[Mapping],
    intents: Sequence[Mapping],
) -> BotMonitor:
    if bot.get("strategy") == "rotation":
        return _empty_monitor("unsupported")
    if not _has_research(bot, run):
        return _empty_monitor()

    request = run["request"]
    report = run["result"]["walk_forward"]
    research_sharpe_value = report.get("out_of_sample_sharpe")
    research_sharpe = (
        Decimal(str(research_sharpe_value)) if research_sharpe_value is not None else None
    )
    research_sharpe_text = _decimal_text(research_sharpe)
    interval_seconds = INTERVAL_SECONDS[bot["interval"]]
    created_at = _utc(bot["created_at"])
    first_live_open = _floor_utc(created_at, INTERVALS[bot["interval"]])
    candidates = sorted(
        (row for row in bars if _utc(row["open_ts"]) >= first_live_open),
        key=lambda row: _utc(row["open_ts"]),
    )[-MONITOR_MAX_LIVE_BARS:]
    gaps = [
        index for index in range(1, len(candidates))
        if (_utc(candidates[index]["open_ts"]) - _utc(candidates[index - 1]["open_ts"])).total_seconds()
        != interval_seconds
    ]
    gap = bool(gaps)
    live = candidates[gaps[-1]:] if gaps else candidates
    live_start = _utc(live[0]["open_ts"]) if live else None
    pre_live = sorted(
        (row for row in bars if live_start is not None and _utc(row["open_ts"]) < live_start),
        key=lambda row: _utc(row["open_ts"]),
    )[-MONITOR_MAX_WARMUP_BARS:]
    warmup = _contiguous_warmup(pre_live, live_start, interval_seconds) if live else []
    simulation_bars = [*warmup, *live]
    start = len(warmup)
    count = len(live)

    live_return = live_sharpe_text = sharpe_z_text = live_fills = None
    sharpe_z_value = None
    expected: list[tuple[datetime, str]] = []
    live_ic = research_ic = ic_z_text = ic_z_value = None
    ic_pairs = ic_horizon = None
    research_start_end = _research_range(run)

    spec = (
        CompositeSignalSpec.model_validate(bot["signal_spec"])
        if bot["strategy"] == "composite" else None
    )
    if spec is not None:
        score_values = _composite_scores(simulation_bars, spec)
        entry, exit_value = float(Decimal(spec.entry)), float(Decimal(spec.exit))

        def decide_at(index, position_open):
            action = _decision(score_values[index], position_open, entry, exit_value)
            if action is not None:
                expected.append((_utc(simulation_bars[index]["open_ts"]), action))
            return action
    else:
        closes = [Decimal(row["close"]) for row in simulation_bars]
        values = indicators(bot["strategy"], bot["params"], closes)

        def decide_at(index, position_open):
            action = decide(
                bot["strategy"], bot["params"], values[index], closes[index], position_open,
            )
            if action is not None:
                expected.append((_utc(simulation_bars[index]["open_ts"]), action))
            return action

    simulation = None
    live_sharpe_value = None
    if count:
        simulation = simulate_coin(
            simulation_bars,
            strategy=bot["strategy"],
            params=bot["params"],
            allocation_pct=Decimal(str(request["allocation_pct"])),
            fee_rate=Decimal(str(request["fee_rate"])),
            starting_capital=Decimal(str(request["starting_capital"])),
            source_label=f"monitor:{bot['interval']}",
            slippage_bps=Decimal(str(request.get("slippage_bps") or "0")),
            start=start,
            decide_at=decide_at,
            risk_pct=(
                Decimal(str(request["risk_pct"])) if request.get("risk_pct") is not None else None
            ),
        )
        live_return = _decimal_text(Decimal(simulation.metrics.return_pct))
        live_fills = simulation.summary.fills
        equities = [Decimal(point.equity) for point in simulation.equity_curve]
        live_sharpe_value = sharpe(equities, BARS_PER_YEAR[bot["interval"]])
        live_sharpe_text = _decimal_text(live_sharpe_value)
        if research_sharpe is not None:
            sharpe_z_value = ((live_sharpe_value or Decimal("0")) - research_sharpe) * (
                Decimal(count) / Decimal(BARS_PER_YEAR[bot["interval"]])
            ).sqrt()
            sharpe_z_text = _decimal_text(sharpe_z_value)

    if spec is not None:
        ic_horizon = int(request["composite"]["score"].get("ic_horizon") or 5)
        live_ic, ic_pairs = _ic(
            simulation_bars, spec, ic_horizon, start, len(simulation_bars),
        )
        if ic_pairs >= MONITOR_MIN_BARS:
            if research_start_end and research_bars:
                research_start, research_end = research_start_end
                bounded_research_bars = [
                    row for row in research_bars if _utc(row["open_ts"]) <= research_end
                ]
                research_times = [_utc(row["open_ts"]) for row in bounded_research_bars]
                first_oos = next(
                    (index for index, time in enumerate(research_times) if time >= research_start),
                    len(research_times),
                )
                last_oos = next(
                    (index for index, time in enumerate(research_times) if time > research_end),
                    len(research_times),
                )
                research_ic, _ = _ic(
                    bounded_research_bars, spec, ic_horizon, first_oos, last_oos,
                )
            if live_ic is not None and research_ic is not None:
                ic_z_value = Decimal(str(live_ic - research_ic)) * (
                    Decimal(ic_pairs) / Decimal(ic_horizon)
                ).sqrt()
                ic_z_text = _decimal_text(ic_z_value)
        else:
            live_ic = None

    if len(live) >= 2:
        matched, missed, extra, risk_exits, differences = _decision_counts(
            expected,
            intents,
            {_utc(row["open_ts"]) for row in live},
            live_start,
            _utc(live[-2]["open_ts"]),
        )
    else:
        matched, missed, extra, risk_exits, differences = 0, 0, 0, 0, []

    reasons: list[str] = []
    if count >= MONITOR_MIN_BARS:
        if sharpe_z_value is not None and sharpe_z_value < MONITOR_Z:
            reasons.append("sharpe")
        if ic_z_value is not None and ic_z_value < MONITOR_Z:
            reasons.append("ic")
    status = (
        "insufficient_data" if count < MONITOR_MIN_BARS
        else "decay" if reasons
        else "ok"
    )

    return BotMonitor(
        status=status,
        reasons=reasons,
        live_start=_seconds(live_start) if live_start else None,
        live_bars=count,
        gap=gap,
        live_return_pct=live_return,
        live_sharpe=live_sharpe_text,
        research_sharpe=research_sharpe_text,
        sharpe_z=sharpe_z_text,
        live_fills=live_fills,
        live_ic=_decimal_text(Decimal(str(live_ic))) if live_ic is not None else None,
        research_ic=_decimal_text(Decimal(str(research_ic))) if research_ic is not None else None,
        ic_z=ic_z_text,
        ic_pairs=ic_pairs,
        ic_horizon=ic_horizon,
        decisions_matched=matched,
        decisions_missed=missed,
        decisions_extra=extra,
        risk_exits=risk_exits,
        differences=differences,
    )


async def bot_monitor(engine, username: str, bot_id) -> BotMonitor:
    async with engine.connect() as connection:
        bot = (await connection.execute(select(paper_bots).where(
            paper_bots.c.id == bot_id,
            paper_bots.c.username == username,
        ))).mappings().first()
        if bot is None:
            raise HTTPException(404, detail="Not found")
        if bot["strategy"] == "rotation":
            return _empty_monitor("unsupported")
        if bot["research_run_id"] is None or bot["strategy"] not in MONITOR_STRATEGIES:
            return _empty_monitor()
        run = (await connection.execute(select(
            backtests.c.status, backtests.c.request, backtests.c.result,
        ).where(
            backtests.c.id == bot["research_run_id"],
            backtests.c.username == username,
            backtests.c.status == "succeeded",
        ))).mappings().first()
        if not _has_research(bot, run):
            return _empty_monitor()

        interval = bot["interval"]
        first_live_open = _floor_utc(_utc(bot["created_at"]), INTERVALS[interval])
        live_rows = list(reversed((await connection.execute(select(candles).where(
            candles.c.exchange == market.EXCHANGE,
            candles.c.market == market.MARKET,
            candles.c.symbol == bot["symbol"],
            candles.c.timeframe == interval,
            candles.c.is_closed.is_(True),
            candles.c.open_ts >= first_live_open,
        ).order_by(candles.c.open_ts.desc()).limit(MONITOR_MAX_LIVE_BARS))).mappings().all()))
        warmup_rows: list[Mapping] = []
        intents: list[Mapping] = []
        if live_rows:
            warmup_rows = list(reversed((await connection.execute(select(candles).where(
                candles.c.exchange == market.EXCHANGE,
                candles.c.market == market.MARKET,
                candles.c.symbol == bot["symbol"],
                candles.c.timeframe == interval,
                candles.c.is_closed.is_(True),
                candles.c.open_ts < live_rows[0]["open_ts"],
            ).order_by(candles.c.open_ts.desc()).limit(MONITOR_MAX_WARMUP_BARS))).mappings().all()))
            intents = (await connection.execute(select(
                paper_bot_intents.c.open_ts, paper_bot_intents.c.action, paper_bot_intents.c.detail,
            ).where(
                paper_bot_intents.c.bot_id == bot_id,
                paper_bot_intents.c.open_ts >= live_rows[0]["open_ts"],
                paper_bot_intents.c.open_ts <= live_rows[-1]["open_ts"],
            ))).mappings().all()
        bars = [*warmup_rows, *live_rows]

        research_bars: list[Mapping] = []
        if bot["strategy"] == "composite":
            research_start, research_end = _research_range(run)
            research_warmup = list(reversed((await connection.execute(select(candles).where(
                candles.c.exchange == market.EXCHANGE,
                candles.c.market == market.MARKET,
                candles.c.symbol == bot["symbol"],
                candles.c.timeframe == interval,
                candles.c.is_closed.is_(True),
                candles.c.open_ts < research_start,
            ).order_by(candles.c.open_ts.desc()).limit(MONITOR_MAX_WARMUP_BARS))).mappings().all()))
            research_oos = (await connection.execute(select(candles).where(
                candles.c.exchange == market.EXCHANGE,
                candles.c.market == market.MARKET,
                candles.c.symbol == bot["symbol"],
                candles.c.timeframe == interval,
                candles.c.is_closed.is_(True),
                candles.c.open_ts >= research_start,
                candles.c.open_ts <= research_end,
            ).order_by(candles.c.open_ts))).mappings().all()
            research_bars = [*research_warmup, *research_oos]

        spec = (
            CompositeSignalSpec.model_validate(bot["signal_spec"])
            if bot["strategy"] == "composite" else None
        )
        if spec and any(component.feature == "funding_rate" for component in spec.components):
            bars = await attach_funding(connection, bot["symbol"], interval, bars)
            research_bars = await attach_funding(
                connection, bot["symbol"], interval, research_bars,
            )
        return compute_monitor(bot, run, bars, research_bars, intents)
