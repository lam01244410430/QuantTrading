"""Read-only bot decay and decision-parity monitoring (ADR 032)."""
from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import select

from quanttrading.metrics import sharpe

from . import allocation as allocator, market, portfolio_risk
from .alpha_study import _forward_returns, _spearman
from .bots import (
    HEDGE_MARKET, INTERVALS, ROTATION_RISK_DETAIL, _floor_utc, _rotation_current_weights,
    _rotation_delta_actions,
    _rotation_risk_overlay,
)
from .coin_backtest import simulate_coin
from .composite import _decision, _time_series_scores_for_bars
from .database import backtests, candles, live_orders, paper_bot_intents, paper_bots, paper_trade_orders
from .funding import attach_funding
from .metrics import BARS_PER_YEAR
from .portfolio import align
from .rotation import rotation_selection, simulate_rotation
from .schemas import (
    BotMonitor, BotMonitorDifference, CompositeSignalSpec, INTERVAL_SECONDS, RotationRequest,
)
from .sizing import ATR_PERIOD
from .strategies import decide, indicators
from .trading import FEE_RATE
from .walk_forward import _text as _walk_forward_text

MONITOR_MIN_BARS = 30
MONITOR_Z = Decimal("-2")
MONITOR_MAX_LIVE_BARS = 1500
MONITOR_MAX_WARMUP_BARS = 1000
MONITOR_STRATEGIES = {
    "sma_cross", "rsi_reversion", "ma_deviation", "breakout", "momentum", "composite", "rotation",
}


def rotation_monitor_warmup_bars(rotation: RotationRequest, params: Mapping | None = None) -> int:
    """Closed bars needed before the live window for rotation decisions, plus one safety bar."""
    if rotation.feature == "composite":
        required = max(component.period for component in rotation.composite.components)
    else:
        required = (params or {}).get("period", rotation.period) or 1
    if rotation.regime_sma is not None:
        required = max(required, rotation.regime_sma)
    if rotation.weighting == "inverse_volatility":
        required = max(required, ATR_PERIOD + 1)
    if rotation.allocation == "mean_variance":
        required = max(required, allocator.LOOKBACK)
    if rotation.risk_gate is not None:
        required = max(required, portfolio_risk.LOOKBACK)
    return min(MONITOR_MAX_WARMUP_BARS, required + 1)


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


def _runtime_rotation_spot_expected(
    simulation_series: Mapping[str, Sequence[Mapping]],
    clock: Sequence[Mapping],
    rotation_spec: RotationRequest,
    params: Mapping[str, int],
    intents: Sequence[Mapping],
    *,
    start: int,
    first_rebalance: int,
    interval: str,
    total_budget: Decimal,
    fee_rate: Decimal,
) -> list[tuple[datetime, str, str | None, str | None]]:
    """Replay rotation decisions under the runtime fixed-budget delta policy.

    The research shadow compounds equity, while runtime bots allocate target
    weights against the configured order notional. Execution parity therefore
    needs a separate fixed-budget shadow; using the research fills here would
    report every intentional trim as an extra decision. Positions are advanced
    only from intents that actually reached the placed state, using exact paper
    filled quantities when available, so the shadow is conditional on observed
    execution rather than an idealised fill path.
    """
    close_lookup = {
        (symbol, _utc(row["open_ts"])): Decimal(row["close"])
        for symbol, rows in simulation_series.items()
        for row in rows
    }
    rotation_intents = sorted(
        (
            intent for intent in intents
            if intent.get("detail") in ("rotation", ROTATION_RISK_DETAIL) and intent.get("market") != HEDGE_MARKET
        ),
        key=lambda intent: (_utc(intent["open_ts"]), intent.get("symbol") or "", intent.get("action") or ""),
    )
    positions: dict[str, Decimal] = {}
    expected: list[tuple[datetime, str, str | None, str | None]] = []
    cursor = 0
    step = INTERVALS[interval]
    rebalance_bars = params["rebalance_bars"]

    for index in range(start, len(clock) - 1):
        timestamp = _utc(clock[index]["open_ts"])
        while cursor < len(rotation_intents) and _utc(rotation_intents[cursor]["open_ts"]) < timestamp:
            intent = rotation_intents[cursor]
            cursor += 1
            if intent.get("status") != "placed":
                continue
            symbol = intent.get("symbol")
            if symbol is None:
                continue
            quantity = positions.get(symbol, Decimal("0"))
            filled_value = intent.get("filled_quantity")
            if filled_value is None:
                filled_value = intent.get("paper_filled_quantity")
            if filled_value is None:
                filled_value = intent.get("exchange_filled_quantity")
            if filled_value is not None:
                filled = Decimal(str(filled_value or "0"))
                if intent.get("action") == "BUY":
                    quantity += filled
                else:
                    quantity = max(Decimal("0"), quantity - filled)
            else:
                if intent.get("target_notional") is None:
                    continue
                close = close_lookup.get((symbol, _utc(intent["open_ts"])))
                if close is None or close <= 0:
                    continue
                target_notional = Decimal(str(intent["target_notional"]))
                current_notional = quantity * close
                if intent.get("action") == "BUY":
                    delta = target_notional - current_notional
                    if delta > 0:
                        quantity += delta / close / (Decimal("1") + fee_rate)
                else:
                    excess = current_notional - target_notional
                    if excess > 0:
                        quantity = max(Decimal("0"), quantity - excess / close)
            if quantity > 0:
                positions[symbol] = quantity
            else:
                positions.pop(symbol, None)

        if index < first_rebalance or (index - first_rebalance) % rebalance_bars:
            continue
        series_upto = {
            symbol: list(rows[:index + 1])
            for symbol, rows in simulation_series.items()
        }
        if any(not rows for rows in series_upto.values()):
            continue
        current_weights, _missing = _rotation_current_weights(
            positions, series_upto, list(rotation_spec.symbols), total_budget,
        )
        weights, usable, _empty_reason = rotation_selection(
            rotation_spec, params, series_upto, timestamp, step,
            previous_weights=current_weights,
            allocation_diagnostics={},
        )
        adjusted_weights, _risk = _rotation_risk_overlay(
            rotation_spec, params, series_upto, positions, weights, total_budget, step,
            required_latest=timestamp,
        )
        target_notional = {
            symbol: total_budget * Decimal(str(weight))
            for symbol, weight in adjusted_weights.items()
            if weight > 0
        }
        closes = {
            symbol: Decimal(series_upto[symbol][-1]["close"])
            for symbol in usable
            if series_upto.get(symbol) and _utc(series_upto[symbol][-1]["open_ts"]) == timestamp
        }
        actions = _rotation_delta_actions(positions, target_notional, closes, usable)
        for action in ("SELL", "BUY"):
            expected.extend(
                (timestamp, action, symbol, "spot")
                for symbol, intent_action in sorted(actions.items())
                if intent_action == action
            )
    return expected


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
        hedge_actions=None,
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
    if bot["strategy"] == "rotation":
        try:
            run_rotation = RotationRequest.model_validate(request.get("rotation"))
            bot_rotation = RotationRequest.model_validate(bot.get("rotation_spec"))
        except (TypeError, ValueError):
            return False
        return bool(
            request.get("symbol") == bot.get("symbol")
            and request.get("interval") == bot.get("interval")
            and run_rotation.model_dump(mode="json") == bot_rotation.model_dump(mode="json")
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
    expected: Sequence[tuple[datetime, str, str | None, str | None]],
    intents: Sequence[Mapping],
    live_opens: set[datetime],
    start: datetime,
    end: datetime,
    *,
    rotation: bool = False,
) -> tuple[int, int, int, int, int, list[BotMonitorDifference]]:
    expected_by_time: dict[datetime, Counter] = {}
    actual_by_time: dict[datetime, Counter] = {}
    risk_exits = 0
    hedge_actions = 0
    for timestamp, action, symbol, leg in expected:
        expected_by_time.setdefault(_utc(timestamp), Counter())[(action, symbol, leg)] += 1
    for intent in intents:
        timestamp = _utc(intent["open_ts"])
        if not start <= timestamp <= end:
            continue
        if intent.get("detail") in ("stop_loss", "btc_guard", ROTATION_RISK_DETAIL):
            risk_exits += 1
            continue
        if timestamp in live_opens and intent["action"] in ("BUY", "SELL"):
            if rotation:
                symbol = intent.get("symbol")
                leg = "hedge" if intent.get("market") == HEDGE_MARKET else "spot"
                if leg == "hedge":
                    hedge_actions += 1
            else:
                symbol = leg = None
            actual_by_time.setdefault(timestamp, Counter())[
                (intent["action"], symbol, leg)
            ] += 1

    matched = missed = extra = 0
    differences: list[BotMonitorDifference] = []
    for timestamp in sorted(expected_by_time.keys() | actual_by_time.keys()):
        expected_actions = expected_by_time.get(timestamp, Counter()).copy()
        actual_actions = actual_by_time.get(timestamp, Counter()).copy()
        same = expected_actions & actual_actions
        matched += sum(same.values())
        expected_actions.subtract(same)
        actual_actions.subtract(same)
        missing = [
            key for key, count in expected_actions.items()
            for _ in range(max(0, count))
        ]
        additional = [
            key for key, count in actual_actions.items()
            for _ in range(max(0, count))
        ]
        missed += len(missing)
        extra += len(additional)
        while missing:
            expected_key = missing[0]
            actual_index = next(
                (index for index, actual_key in enumerate(additional)
                 if actual_key[1:] == expected_key[1:]),
                None,
            )
            if actual_index is None:
                break
            missing.pop(0)
            actual_key = additional.pop(actual_index)
            differences.append(BotMonitorDifference(
                time=_seconds(timestamp),
                expected=expected_key[0],
                actual=actual_key[0],
                symbol=expected_key[1],
                leg=expected_key[2],
            ))
        differences.extend(
            BotMonitorDifference(
                time=_seconds(timestamp), expected=action, actual=None, symbol=symbol, leg=leg,
            )
            for action, symbol, leg in missing
        )
        differences.extend(
            BotMonitorDifference(
                time=_seconds(timestamp), expected=None, actual=action, symbol=symbol, leg=leg,
            )
            for action, symbol, leg in additional
        )
    return matched, missed, extra, risk_exits, hedge_actions, differences[:10]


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
    bars: Sequence[Mapping] | Mapping[str, Sequence[Mapping]],
    research_bars: Sequence[Mapping],
    intents: Sequence[Mapping],
) -> BotMonitor:
    strategy = bot.get("strategy")
    if not bot.get("research_run_id") or strategy == "consensus":
        return _empty_monitor()
    if strategy not in MONITOR_STRATEGIES:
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
    rotation_spec = (
        RotationRequest.model_validate(bot["rotation_spec"])
        if strategy == "rotation" else None
    )
    aligned_series = None
    unaligned_clock_start = None
    if rotation_spec is not None:
        unaligned_clock = sorted(
            (
                row for row in bars.get(bot["symbol"], ())
                if _utc(row["open_ts"]) >= first_live_open
            ),
            key=lambda row: _utc(row["open_ts"]),
        )[-MONITOR_MAX_LIVE_BARS:]
        unaligned_clock_start = (
            _utc(unaligned_clock[0]["open_ts"]) if unaligned_clock else None
        )
        aligned_series = align({
            symbol: sorted(
                bars.get(symbol, ()),
                key=lambda row: _utc(row["open_ts"]),
            )
            for symbol in rotation_spec.symbols
        })
        clock_bars = aligned_series[bot["symbol"]]
    else:
        clock_bars = bars
    candidates = sorted(
        (row for row in clock_bars if _utc(row["open_ts"]) >= first_live_open),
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
    if (
        rotation_spec is not None
        and unaligned_clock_start is not None
        and live_start is not None
        and unaligned_clock_start < live_start
    ):
        gap = True
    warmup_limit = (
        rotation_monitor_warmup_bars(rotation_spec, bot["params"])
        if rotation_spec is not None else MONITOR_MAX_WARMUP_BARS
    )
    pre_live = sorted(
        (
            row for row in clock_bars
            if live_start is not None and _utc(row["open_ts"]) < live_start
        ),
        key=lambda row: _utc(row["open_ts"]),
    )[-warmup_limit:]
    warmup = _contiguous_warmup(pre_live, live_start, interval_seconds) if live else []
    simulation_bars = [*warmup, *live]
    start = len(warmup)
    count = len(live)
    simulation_series = None
    hedge_enabled = False
    if rotation_spec is not None:
        simulation_times = {_utc(row["open_ts"]) for row in simulation_bars}
        simulation_series = {
            symbol: [
                row for row in aligned_series[symbol]
                if _utc(row["open_ts"]) in simulation_times
            ]
            for symbol in rotation_spec.symbols
        }
        hedge_enabled = bool(rotation_spec.hedge and rotation_spec.hedge.enabled)

    live_return = live_sharpe_text = sharpe_z_text = live_fills = None
    sharpe_z_value = None
    expected: list[tuple[datetime, str, str | None, str | None]] = []
    live_ic = research_ic = ic_z_text = ic_z_value = None
    ic_pairs = ic_horizon = None
    research_start_end = _research_range(run)

    spec = (
        CompositeSignalSpec.model_validate(bot["signal_spec"])
        if strategy == "composite" else None
    )
    if spec is not None:
        score_values = _composite_scores(simulation_bars, spec)
        entry, exit_value = float(Decimal(spec.entry)), float(Decimal(spec.exit))

        def decide_at(index, position_open):
            action = _decision(score_values[index], position_open, entry, exit_value)
            if action is not None:
                expected.append((_utc(simulation_bars[index]["open_ts"]), action, None, None))
            return action
    elif rotation_spec is None:
        closes = [Decimal(row["close"]) for row in simulation_bars]
        values = indicators(bot["strategy"], bot["params"], closes)

        def decide_at(index, position_open):
            action = decide(
                bot["strategy"], bot["params"], values[index], closes[index], position_open,
            )
            if action is not None:
                expected.append((_utc(simulation_bars[index]["open_ts"]), action, None, None))
            return action

    simulation = None
    live_sharpe_value = None
    if count and rotation_spec is None:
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
    elif count >= 2 and rotation_spec is not None:
        params = bot["params"]
        shadow_spec = RotationRequest.model_validate({
            **bot["rotation_spec"],
            "period": params["period"],
            "top_k": params["top_k"],
            "rebalance_bars": params["rebalance_bars"],
        })
        rebalance_bars = params["rebalance_bars"]
        offset = (
            int((live_start - first_live_open).total_seconds() // interval_seconds)
            % rebalance_bars
        )
        shift = (rebalance_bars - offset) % rebalance_bars
        funding_btc = None
        if hedge_enabled:
            funding_btc = [
                row["funding"]
                for row in simulation_series[shadow_spec.hedge.hedge_symbol]
            ]
        simulation = simulate_rotation(
            simulation_series,
            rotation=shadow_spec,
            allocation_pct=Decimal(str(request["allocation_pct"])),
            fee_rate=Decimal(str(request["fee_rate"])),
            starting_capital=Decimal(str(request["starting_capital"])),
            slippage_bps=Decimal(str(request.get("slippage_bps") or "0")),
            interval=bot["interval"],
            start=start,
            anchor=lambda _index: start + shift,
            params_at=lambda _index: dict(bot["params"]),
            funding_btc=funding_btc,
        )
        expected.extend(_runtime_rotation_spot_expected(
            simulation_series,
            simulation_bars,
            shadow_spec,
            params,
            intents,
            start=start,
            first_rebalance=start + shift,
            interval=bot["interval"],
            total_budget=Decimal(str(bot.get("order_notional_usdt") or request["starting_capital"])),
            fee_rate=FEE_RATE,
        ))
        expected.extend(
            (
                _utc(fill.signal_time),
                fill.side,
                fill.symbol,
                "hedge",
            )
            for fill in simulation.fills
            if fill.kind in ("hedge_open", "hedge_close")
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
        matched, missed, extra, risk_exits, hedge_action_count, differences = _decision_counts(
            expected,
            intents,
            {_utc(row["open_ts"]) for row in live},
            live_start,
            _utc(live[-2]["open_ts"]),
            rotation=rotation_spec is not None,
        )
    else:
        matched, missed, extra, risk_exits, hedge_action_count, differences = 0, 0, 0, 0, 0, []
    hedge_actions = hedge_action_count if hedge_enabled else None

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
        hedge_actions=hedge_actions,
        risk_exits=risk_exits,
        differences=differences,
    )


async def monitor_for_bot(connection, bot: Mapping) -> BotMonitor:
    if bot["research_run_id"] is None or bot["strategy"] == "consensus":
        return _empty_monitor()
    if bot["strategy"] not in MONITOR_STRATEGIES:
        return _empty_monitor("unsupported")
    run = (await connection.execute(select(
        backtests.c.status, backtests.c.request, backtests.c.result,
    ).where(
        backtests.c.id == bot["research_run_id"],
        backtests.c.username == bot["username"],
        backtests.c.status == "succeeded",
    ))).mappings().first()
    if not _has_research(bot, run):
        return _empty_monitor()

    interval = bot["interval"]
    first_live_open = _floor_utc(_utc(bot["created_at"]), INTERVALS[interval])
    if bot["strategy"] == "rotation":
        rotation = RotationRequest.model_validate(bot["rotation_spec"])
        warmup_limit = rotation_monitor_warmup_bars(rotation, bot["params"])
        live_by_symbol = {}
        for symbol in rotation.symbols:
            live_by_symbol[symbol] = list(reversed((await connection.execute(select(candles).where(
                candles.c.exchange == market.EXCHANGE,
                candles.c.market == market.MARKET,
                candles.c.symbol == symbol,
                candles.c.timeframe == interval,
                candles.c.is_closed.is_(True),
                candles.c.open_ts >= first_live_open,
            ).order_by(candles.c.open_ts.desc()).limit(MONITOR_MAX_LIVE_BARS))).mappings().all()))
        clock_live = live_by_symbol[bot["symbol"]]
        bars_by_symbol = {}
        intents: list[Mapping] = []
        if clock_live:
            live_start = clock_live[0]["open_ts"]
            for symbol in rotation.symbols:
                symbol_live = live_by_symbol[symbol]
                warmup_end = symbol_live[0]["open_ts"] if symbol_live else live_start
                warmup = list(reversed((await connection.execute(select(candles).where(
                    candles.c.exchange == market.EXCHANGE,
                    candles.c.market == market.MARKET,
                    candles.c.symbol == symbol,
                    candles.c.timeframe == interval,
                    candles.c.is_closed.is_(True),
                    candles.c.open_ts < warmup_end,
                ).order_by(candles.c.open_ts.desc()).limit(warmup_limit))).mappings().all()))
                bars_by_symbol[symbol] = [*warmup, *symbol_live]
            intents = (await connection.execute(select(
                paper_bot_intents.c.open_ts,
                paper_bot_intents.c.action,
                paper_bot_intents.c.detail,
                paper_bot_intents.c.market,
                paper_bot_intents.c.symbol,
                paper_bot_intents.c.status,
                paper_bot_intents.c.target_notional,
                paper_trade_orders.c.filled_quantity.label("paper_filled_quantity"),
                live_orders.c.filled_quantity.label("exchange_filled_quantity"),
            ).select_from(paper_bot_intents.outerjoin(
                paper_trade_orders,
                paper_bot_intents.c.order_id == paper_trade_orders.c.id,
            ).outerjoin(
                live_orders,
                paper_bot_intents.c.id == live_orders.c.id,
            )).where(
                paper_bot_intents.c.bot_id == bot["id"],
                paper_bot_intents.c.open_ts <= clock_live[-1]["open_ts"],
            ))).mappings().all()
        else:
            bars_by_symbol = live_by_symbol
        bars_by_symbol = align(bars_by_symbol)
        if rotation.hedge is not None and rotation.hedge.enabled:
            hedge_symbol = rotation.hedge.hedge_symbol
            bars_by_symbol[hedge_symbol] = await attach_funding(
                connection, hedge_symbol, interval, bars_by_symbol[hedge_symbol],
            )
        return compute_monitor(bot, run, bars_by_symbol, [], intents)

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
            paper_bot_intents.c.open_ts,
            paper_bot_intents.c.action,
            paper_bot_intents.c.detail,
            paper_bot_intents.c.market,
            paper_bot_intents.c.symbol,
            paper_bot_intents.c.status,
            paper_bot_intents.c.target_notional,
        ).where(
            paper_bot_intents.c.bot_id == bot["id"],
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


async def bot_monitor(engine, username: str, bot_id) -> BotMonitor:
    async with engine.connect() as connection:
        bot = (await connection.execute(select(paper_bots).where(
            paper_bots.c.id == bot_id,
            paper_bots.c.username == username,
        ))).mappings().first()
        if bot is None:
            raise HTTPException(404, detail="Not found")
        return await monitor_for_bot(connection, bot)
