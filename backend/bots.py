from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_DOWN
from hashlib import sha256
import logging
from uuid import UUID, uuid4, uuid5

from fastapi import HTTPException
import numpy as np
from pydantic import ValidationError
from sqlalchemy import func, select, update, delete
from sqlalchemy.dialects.postgresql import insert

from . import exchange, live, market, portfolio_risk, trading
from .composite import composite_signal
from .database import (
    audit_log, backtests, candles, funding_rates, live_orders, market_series_state, paper_balances,
    paper_bot_events, paper_bot_intents, paper_bots, paper_risk_settings, paper_rotation_decisions,
    paper_trade_orders,
)
from .funding import attach_funding
from .manifest import verify_manifest
from .research_data import canonical_json_bytes
from .rotation import rotation_selection
from .schemas import (
    LIVE_BOT_ENTRY_NOTIONAL_USDT, CompositeSignalSpec, LiveOrderRequest, PaperBot,
    PaperBotCreate, PaperBotEventList, PaperOrderRequest, RotationRequest, rotation_parameter_grid,
)
from .sizing import ATR_PERIOD, entry_budget
from .walk_forward import research_approval, verdict
from .strategies import (
    CONSENSUS_WARMUP, btc_guard_hit, consensus_exit, consensus_tier_pct, consensus_votes, signal, stop_hit,
)

INTERVALS = {"1m": timedelta(minutes=1), "15m": timedelta(minutes=15), "1h": timedelta(hours=1),
             "4h": timedelta(hours=4), "1d": timedelta(days=1)}
GUARD_SYMBOL = "BTCUSDT"
GUARD_WINDOW = timedelta(hours=1)
# Hedge execution (design/short-hedge §7.1): a paper short-BTC perpetual is
# simulated, never sent to an exchange. Its intents carry market="futures"
# (the market column has no check constraint) and detail hedge_open /
# hedge_close; the position lives in bot state under "hedge", never in
# state.positions. No futures adapter, no futures keys, no live venue.
HEDGE_MARKET = "futures"
HEDGE_OPEN_DETAIL = "hedge_open"
HEDGE_CLOSE_DETAIL = "hedge_close"
HEDGE_DETAILS = (HEDGE_OPEN_DETAIL, HEDGE_CLOSE_DETAIL)
ROTATION_RUNTIME_POLICY_VERSION = "rotation-runtime-delta-v2"
ROTATION_RISK_DETAIL = "rotation_risk"
logger = logging.getLogger(__name__)


def _audit_json(value):
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, Mapping):
        return {str(key): _audit_json(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_audit_json(item) for item in value]
    return value


def _bot_config_fingerprint(bot) -> str:
    payload = {
        key: bot.get(key)
        for key in ("strategy", "symbol", "interval", "params", "rotation_spec", "venue")
    }
    notional = bot["order_notional_usdt"]
    payload["order_notional_usdt"] = format(notional, "f") if isinstance(notional, Decimal) else str(notional)
    return sha256(canonical_json_bytes(_audit_json(payload))).hexdigest()


async def _audit_bot_intervention(connection, username, action: str, before, after, **extra) -> None:
    before = dict(before or {})
    after = dict(after or {})
    await connection.execute(insert(audit_log).values(
        username=username,
        action=action,
        detail={
            "bot_id": str(before.get("id") or after.get("id")),
            "name": before.get("name") or after.get("name"),
            "symbol": before.get("symbol") or after.get("symbol"),
            "interval": before.get("interval") or after.get("interval"),
            "strategy": before.get("strategy") or after.get("strategy"),
            "venue": before.get("venue") or after.get("venue"),
            "before_status": before.get("status"),
            "after_status": after.get("status"),
            "research_run_id_before": str(before["research_run_id"]) if before.get("research_run_id") else None,
            "research_run_id_after": str(after["research_run_id"]) if after.get("research_run_id") else None,
            "last_candle_open_ts_before": _audit_json(before.get("last_candle_open_ts")),
            "last_candle_open_ts_after": _audit_json(after.get("last_candle_open_ts")),
            "before_config_sha256": _bot_config_fingerprint(before) if before else None,
            "after_config_sha256": _bot_config_fingerprint(after) if after else None,
            "evidence_window": "split_or_invalidate_per_ADR039",
            "reason": f"operator requested {action.rsplit('.', 1)[-1]}",
            **extra,
        },
    ))


def _floor8(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.00000001"), rounding=ROUND_DOWN)


async def _event(connection, bot, candle_ts, action, *, order_id=None, detail=None, now):
    statement = insert(paper_bot_events).values(
        id=uuid4(), bot_id=bot["id"], candle_open_ts=candle_ts, action=action,
        order_id=order_id, detail=detail, created_at=now,
    )
    if bot["strategy"] == "rotation":
        # The event log has one row per candle. Each symbol's result is recorded on its intent.
        statement = statement.on_conflict_do_nothing(index_elements=["bot_id", "candle_open_ts"])
    await connection.execute(statement)


async def run_paper_bots(engine, now: datetime | None = None, books=None, adapter=None) -> int:
    """Minute tick: decide for every running bot, then execute pending intents."""
    now = now or datetime.now(timezone.utc)
    async with engine.begin() as connection:
        bot_ids = (await connection.execute(
            select(paper_bots.c.id).where(paper_bots.c.status == "running")
            .with_for_update(skip_locked=True)
        )).scalars().all()
    for bot_id in bot_ids:
        try:
            async with engine.begin() as connection:
                await guard(connection, bot_id, now)
            async with engine.begin() as connection:
                await decide(connection, bot_id, now)
        except Exception:
            logger.exception("Paper bot failed bot_id=%s", bot_id)
    return await execute_intents(engine, now, books, adapter)


async def on_candle(connection, event_id, current, _signal, now: datetime | None = None):
    """`paper-bots` group handler: the intents commit with the processed marker.

    The event only says that a series has a new closed candle; each bot then decides
    on the newest closed candle in PostgreSQL, so late or reordered events are harmless.
    """
    if (current["exchange"], current["market"]) != (market.EXCHANGE, market.MARKET):
        return
    bot_ids = (await connection.execute(select(paper_bots.c.id).where(
        paper_bots.c.status == "running", paper_bots.c.symbol == current["symbol"],
        paper_bots.c.interval == current["timeframe"],
    ).order_by(paper_bots.c.created_at, paper_bots.c.id))).scalars().all()
    for bot_id in bot_ids:
        await decide(connection, bot_id, now or datetime.now(timezone.utc))


async def _set_state(connection, bot, now, **changes):
    state = {key: value for key, value in {**bot["state"], **changes}.items() if value is not None}
    await connection.execute(update(paper_bots).where(paper_bots.c.id == bot["id"]).values(state=state, updated_at=now))
    return state


async def _btc_drop(connection, params, now: datetime) -> bool:
    """Whether Bitcoin's 1m close fell by the bot's threshold over the last hour; False without both prices."""
    async def close(at, oldest):
        return await connection.scalar(select(candles.c.close).where(
            candles.c.exchange == market.EXCHANGE, candles.c.market == market.MARKET,
            candles.c.symbol == GUARD_SYMBOL, candles.c.timeframe == "1m",
            candles.c.open_ts <= at, candles.c.open_ts >= oldest,
        ).order_by(candles.c.open_ts.desc()).limit(1))
    stale = timedelta(minutes=5)
    return btc_guard_hit(
        params, await close(now - GUARD_WINDOW, now - GUARD_WINDOW - stale), await close(now, now - stale),
    )


async def _pending(connection, bot_id) -> bool:
    return bool(await connection.scalar(select(func.count()).select_from(paper_bot_intents).where(
        paper_bot_intents.c.bot_id == bot_id, paper_bot_intents.c.status == "pending",
    )))


async def _exit_behind_pending(connection, bot_id) -> bool:
    """Whether a sale already waiting covers the strategy exit.

    A waiting stop sells everything and keeps its lockout. A waiting Bitcoin guard sale would sell
    only half, so it becomes the full exit.
    """
    pending = (await connection.execute(select(paper_bot_intents.c.id, paper_bot_intents.c.detail).where(
        paper_bot_intents.c.bot_id == bot_id, paper_bot_intents.c.status == "pending",
    ))).all()
    if not pending:
        return False
    widened = 0
    for intent_id, detail in pending:
        if detail == "btc_guard":
            widened += (await connection.execute(update(paper_bot_intents).where(
                paper_bot_intents.c.id == intent_id, paper_bot_intents.c.status == "pending",
            ).values(detail=None))).rowcount
    return widened > 0 or any(detail != "btc_guard" for _, detail in pending)


async def guard(connection, bot_id, now: datetime) -> bool:
    """Minute check of a consensus bot's open position: hard stop, then the Bitcoin drop guard.

    Writes a SELL intent whose `detail` names the rule; `btc_guard` sells half the position.
    """
    bot = (await connection.execute(select(paper_bots).where(
        paper_bots.c.id == bot_id, paper_bots.c.status == "running", paper_bots.c.strategy == "consensus",
    ).with_for_update(skip_locked=True))).mappings().first()
    if bot is None or Decimal(bot["position_qty"]) <= 0:
        return False
    if await _pending(connection, bot_id):
        return False
    reason = None
    entry = bot["state"].get("entry_price")
    if entry:
        try:
            price = await trading._required_price(connection, bot["symbol"], now)
        except HTTPException:
            price = None
        if bot["state"].get("stopping") or price is not None and stop_hit(bot["params"], Decimal(entry), price):
            # A stop that filled in part keeps selling even if the price recovers.
            reason = "stop_loss"
    if reason is None:
        halved = bot["state"].get("guard_at")
        if (halved is None or datetime.fromisoformat(halved) <= now - GUARD_WINDOW) and await _btc_drop(
            connection, bot["params"], now,
        ):
            reason = "btc_guard"
            await _set_state(connection, bot, now, guard_at=now.isoformat())
    if reason is None:
        return False
    # `open_ts` is the moment of the check: it cannot equal a candle open, which keys the strategy's own intents.
    await connection.execute(insert(paper_bot_intents).values(
        id=uuid4(), bot_id=bot_id, exchange=market.EXCHANGE, market=market.MARKET,
        symbol=bot["symbol"], timeframe=bot["interval"], open_ts=now,
        action="SELL", status="pending", detail=reason, created_at=now,
    ))
    return True


async def _closed_bars(connection, symbol, timeframe, limit, *, end=None):
    query = select(candles).where(
        candles.c.exchange == market.EXCHANGE,
        candles.c.market == market.MARKET,
        candles.c.symbol == symbol,
        candles.c.timeframe == timeframe,
        candles.c.is_closed.is_(True),
    )
    if end is not None:
        query = query.where(candles.c.open_ts <= end)
    rows = (await connection.execute(query.order_by(candles.c.open_ts.desc()).limit(limit))).mappings().all()
    return list(reversed(rows))


def _hedge_state(bot) -> dict:
    """The bot's hedge ledger from state, or {} when it never hedged.

    Open shape: {"status": "open", "symbol", "side": "SHORT", "entry_price",
    "qty", "notional", "margin", "opened_ts", "funding_pnl",
    "funding_last_ms"}. Flat shape: {"status": "flat", "symbol", "side",
    "funding_pnl", "funding_last_ms", "last_close_reason",
    "last_close_price", "last_close_ts", "last_realised_pnl",
    "confirm_bars"}. Amounts are decimal strings, like positions.
    """
    hedge = bot["state"].get("hedge")
    return dict(hedge) if isinstance(hedge, dict) else {}


def _hedge_is_open(hedge) -> bool:
    return hedge.get("status") == "open" and Decimal(hedge.get("qty", "0")) > 0


# Fixed namespace for hedge lifecycle IDs in the movement journal. The ID is
# derived, never stored in bot state, so a hedge opened before journaling
# (or before a reconciliation baseline) joins to its later movements by the
# same bot ID + opened_ts pair. paper_reconcile derives it identically.
HEDGE_POSITION_NAMESPACE = UUID("6f1c2b8e-4a5d-4c3b-9e2f-7a8b9c0d1e2f")


def _hedge_position_id(bot_id, opened_ts: str) -> UUID:
    return uuid5(HEDGE_POSITION_NAMESPACE, f"{bot_id}:{opened_ts}")


def _tail(rows, interval):
    """The trailing stretch of `rows` with no gap (the decide clock)."""
    start = len(rows) - 1
    while start > 0 and rows[start]["open_ts"] - rows[start - 1]["open_ts"] == interval:
        start -= 1
    return rows[start:]


def _sma_series(closes, period):
    """SMA ending at each bar, None where the window is incomplete."""
    out = []
    running = Decimal("0")
    for index, close in enumerate(closes):
        running += close
        if index >= period:
            running -= closes[index - period]
        out.append(running / period if index >= period - 1 else None)
    return out


def _bearish_streak(closes, smas, index) -> int:
    """Consecutive closes below their SMA ending at `index` (engine rule)."""
    count = 0
    for position in range(index, -1, -1):
        average = smas[position]
        if average is None or closes[position] >= average:
            break
        count += 1
    return count


async def _pending_hedge_intent(connection, bot_id) -> bool:
    return bool(await connection.scalar(select(func.count()).select_from(paper_bot_intents).where(
        paper_bot_intents.c.bot_id == bot_id, paper_bot_intents.c.status == "pending",
        paper_bot_intents.c.detail.in_(HEDGE_DETAILS),
    )))


async def _pending_rotation_sell(connection, bot_id) -> bool:
    return bool(await connection.scalar(select(func.count()).select_from(paper_bot_intents).where(
        paper_bot_intents.c.bot_id == bot_id, paper_bot_intents.c.status == "pending",
        paper_bot_intents.c.detail == "rotation", paper_bot_intents.c.action == "SELL",
    )))


async def _accrue_hedge_funding(connection, bot, hedge, up_to_ms, now):
    """Settle funding prints since the watermark into the paper USDT balance.

    One print per 8h: a positive rate pays the short, a negative rate
    charges it, on the notional fixed at open. The charge is floored at
    the free balance so a funding print can never push the paper account
    negative; `funding_pnl` records what actually moved. The watermark
    advances only past prints actually seen, so a late-arriving print is
    still settled on the next call instead of being skipped.
    """
    last_ms = int(hedge.get("funding_last_ms") or 0)
    if up_to_ms <= last_ms:
        return hedge
    rows = (await connection.execute(
        select(funding_rates.c.funding_time, funding_rates.c.rate).where(
            funding_rates.c.symbol == hedge["symbol"],
            funding_rates.c.funding_time > datetime.fromtimestamp(last_ms / 1000, timezone.utc),
            funding_rates.c.funding_time <= datetime.fromtimestamp(up_to_ms / 1000, timezone.utc),
        ).order_by(funding_rates.c.funding_time)
    )).mappings().all()
    if not rows:
        return hedge
    notional = Decimal(hedge["notional"])
    amount = sum((notional * Decimal(row["rate"]) for row in rows), Decimal("0"))
    await trading._ensure_balances(connection, bot["username"], set())
    # Read free USDT under the balance lock, in the same asset order paper
    # settlement locks, so the clamp and the journal row below are atomic
    # against concurrent spot settlement for this owner.
    balances = await trading._lock_balances(connection, bot["username"])
    free = Decimal(balances[market.QUOTE_ASSET]["free"])
    applied = max(-free, amount)
    if applied != amount:
        logger.warning(
            "Hedge funding charge clamped to the free balance bot_id=%s amount=%s applied=%s",
            bot["id"], amount, applied,
        )
    if applied:
        await connection.execute(update(paper_balances).where(
            paper_balances.c.username == bot["username"], paper_balances.c.asset == market.QUOTE_ASSET,
        ).values(free=free + applied))
    last = max(int(row["funding_time"].timestamp() * 1000) for row in rows)
    position_id = _hedge_position_id(bot["id"], hedge["opened_ts"])
    await trading._journal_movement(
        connection,
        event_key=f"hedge_funding:{position_id}:{last}",
        username=bot["username"],
        bot_id=bot["id"],
        order_id=None,
        occurred_at=now,
        kind="hedge_funding",
        free_delta=applied,
        locked_delta=Decimal("0"),
        fee_usdt=Decimal("0"),
        detail={
            "hedge_position_id": str(position_id), "symbol": hedge["symbol"],
            "qty": hedge["qty"], "notional": hedge["notional"],
            "prints": [
                {"funding_time": row["funding_time"].isoformat(),
                 "rate": format(Decimal(row["rate"]), "f")}
                for row in rows
            ],
            "amount": format(amount, "f"), "applied": format(applied, "f"),
            "clamped": applied != amount,
            "watermark_before_ms": last_ms, "watermark_after_ms": last,
        },
    )
    total = Decimal(hedge.get("funding_pnl", "0")) + applied
    return {**hedge, "funding_pnl": format(total, "f"), "funding_last_ms": last}


async def _hedge_tick(connection, bot, spec, bars, latest, interval, now):
    """Funding accrual plus the stop/reclaim exits for an open hedge.

    Runs on every new candle, like the backtest checks the stop on every
    bar. Returns (hedge dict, whether a hedge_close intent was created).
    The caller persists the returned dict: funding moves even on bars
    where no exit fires.
    """
    hedge = _hedge_state(bot)
    if not _hedge_is_open(hedge):
        return hedge, False
    config = spec.hedge
    btc_rows = _tail(bars[config.hedge_symbol], interval)
    if not btc_rows:
        return hedge, False
    close_ms = (
        int(btc_rows[-1]["open_ts"].timestamp() * 1000) + int(interval.total_seconds() * 1000) - 1
    )
    hedge = await _accrue_hedge_funding(connection, bot, hedge, close_ms, now)
    closes = [Decimal(bar["close"]) for bar in btc_rows]
    smas = _sma_series(closes, spec.regime_sma)
    index = len(closes) - 1
    if smas[index] is None:
        return hedge, False
    entry = Decimal(hedge["entry_price"])
    # Stop first (design §4.3 priority), then reclaim. The stop uses the
    # closed bar's high as the mark-price proxy, like the backtest: the bot
    # only decides on closed candles, so an intra-day squeeze is seen at
    # the next close, not live. The reason sticks in state once decided:
    # if the close intent is cancelled before it settles (stale candle),
    # the next tick recreates it instead of silently dropping the stop.
    reason = hedge.get("close_reason")
    if reason is None:
        if Decimal(btc_rows[index]["high"]) >= entry * (Decimal("1") + config.hedge_stop_pct):
            reason = "hedge_stop"
        elif closes[index] >= smas[index]:
            reason = "hedge_reclaim"
    if reason is None:
        return hedge, False
    hedge = {**hedge, "close_reason": reason}
    if await _pending_hedge_intent(connection, bot["id"]):
        return hedge, False
    created = await connection.scalar(insert(paper_bot_intents).values(
        id=uuid4(), bot_id=bot["id"], exchange=market.EXCHANGE, market=HEDGE_MARKET,
        symbol=config.hedge_symbol, timeframe=bot["interval"], open_ts=latest,
        action="BUY", status="pending", detail=HEDGE_CLOSE_DETAIL, created_at=now,
    ).on_conflict_do_nothing().returning(paper_bot_intents.c.id))
    return hedge, created is not None


async def _hedge_open_tick(connection, bot, spec, bars, latest, interval, now, remaining_longs) -> bool:
    """Open the single short at a rebalance bar (the backtest's open rule).

    Only with no longs left after this rebalance, no hedge open, no hedge
    intent already waiting, and enough consecutive bearish closes. The
    execution still re-checks the no-longs rule when the intent settles,
    because the rebalance sells only land after decide returns.
    """
    if remaining_longs:
        return False
    if await _pending_hedge_intent(connection, bot["id"]):
        return False
    config = spec.hedge
    btc_rows = _tail(bars[config.hedge_symbol], interval)
    if not btc_rows:
        return False
    closes = [Decimal(bar["close"]) for bar in btc_rows]
    smas = _sma_series(closes, spec.regime_sma)
    index = len(closes) - 1
    if smas[index] is None:
        return False
    if _bearish_streak(closes, smas, index) < config.hedge_confirm_bars:
        return False
    created = await connection.scalar(insert(paper_bot_intents).values(
        id=uuid4(), bot_id=bot["id"], exchange=market.EXCHANGE, market=HEDGE_MARKET,
        symbol=config.hedge_symbol, timeframe=bot["interval"], open_ts=latest,
        action="SELL", status="pending", detail=HEDGE_OPEN_DETAIL, created_at=now,
    ).on_conflict_do_nothing().returning(paper_bot_intents.c.id))
    return created is not None


def _latest_closed_open(now: datetime, interval: timedelta) -> datetime:
    seconds = int(interval.total_seconds())
    return datetime.fromtimestamp((int(now.timestamp()) // seconds - 1) * seconds, tz=timezone.utc)


def _rotation_returns_matrix(bars, symbols, interval, count, required_latest):
    """Synchronized trailing close returns through the required bar, or None when stale/gapped."""
    columns = []
    for symbol in symbols:
        tail = _tail(bars.get(symbol, []), interval)
        if len(tail) < count + 1 or tail[-1]["open_ts"] != required_latest:
            return None
        columns.append([Decimal(row["close"]) for row in tail[-count - 1:]])
    rows = []
    for index in range(count):
        rows.append([
            float(column[index + 1] / column[index] - 1)
            for column in columns
        ])
    return np.array(rows)


def _rotation_current_weights(positions, bars, symbols, total_budget):
    weights = {}
    missing = []
    for symbol in symbols:
        quantity = positions.get(symbol, Decimal("0"))
        if quantity <= 0:
            weights[symbol] = 0.0
            continue
        rows = bars.get(symbol) or []
        if not rows:
            missing.append(symbol)
            weights[symbol] = 0.0
            continue
        weights[symbol] = float(quantity * Decimal(rows[-1]["close"]) / total_budget)
    return weights, missing


def _rotation_risk_overlay(spec, params, bars, positions, weights, total_budget, interval, required_latest):
    """Apply the shared VaR/CVaR gate to target weights for runtime rotation.

    Runtime budget semantics use `order_notional_usdt` as the capital base. An
    invalid/stale/binding forecast is reduce-only: reductions and exits remain
    possible, but no target may exceed the current weight of that symbol.
    """
    if spec.risk_gate is None:
        return dict(weights), None
    symbols = list(spec.symbols)
    current, missing = _rotation_current_weights(positions, bars, symbols, total_budget)
    target = {symbol: float(weights.get(symbol, 0.0)) for symbol in symbols}
    returns = _rotation_returns_matrix(bars, symbols, interval, portfolio_risk.LOOKBACK, required_latest)
    if returns is None or missing:
        decision = {
            "scale": 1.0, "allow_increase": False, "binding": [],
            "reason": "missing_close_history" if returns is None else "missing_mark",
        }
        snapshot_valid = False
    else:
        cvar_limit = (
            float(params["cvar_limit_pct"]) / 100
            if "cvar_limit_pct" in params else spec.risk_gate.cvar_limit
        )
        snapshot = portfolio_risk.risk_snapshot(target, returns, symbols)
        decision = portfolio_risk.risk_decision(
            snapshot,
            var_limit=spec.risk_gate.var_limit,
            cvar_limit=cvar_limit,
            stress_limit=spec.risk_gate.stress_limit,
        )
        snapshot_valid = snapshot["valid"]
    adjusted = portfolio_risk.apply_scale(target, decision["scale"])
    reduce_only = not decision["allow_increase"] or decision["scale"] < 1
    if reduce_only:
        adjusted = portfolio_risk.apply_reduce_only(adjusted, current)
    diagnostics = {
        "valid": snapshot_valid,
        "scale": decision["scale"],
        "allow_increase": decision["allow_increase"],
        "binding": decision["binding"],
        "reason": decision["reason"],
        "reduce_only": reduce_only,
        "missing_marks": missing,
        "current_weights": current,
        "target_weights": target,
        "adjusted_weights": adjusted,
    }
    return adjusted, diagnostics


def _rotation_midperiod_risk_weights(current_weights, stored_target, symbols):
    if stored_target is None:
        return dict(current_weights)
    return {
        symbol: current_weights.get(symbol, 0.0)
        if Decimal(str(stored_target.get(symbol, "0"))) > 0 else 0.0
        for symbol in symbols
    }


def _rotation_delta_actions(positions, target_notional, closes, usable):
    actions = {}
    for symbol in sorted((set(positions) | set(target_notional)) & usable):
        if symbol not in closes:
            continue
        current_notional = positions.get(symbol, Decimal("0")) * closes[symbol]
        delta = target_notional.get(symbol, Decimal("0")) - current_notional
        if delta > 0:
            actions[symbol] = "BUY"
        elif delta < 0:
            actions[symbol] = "SELL"
    return actions


async def _rotation_pre_submit_risk_block(connection, bot, intent, position, symbol, now) -> str | None:
    """Conservative reduce-only check immediately before a rotation BUY submit."""
    spec = RotationRequest.model_validate(bot["rotation_spec"])
    target_notional = _target_notional(intent)
    if spec.risk_gate is None or target_notional is None or intent["action"] != "BUY":
        return None
    interval = INTERVALS[bot["interval"]]
    bars = {}
    for item in spec.symbols:
        bars[item] = await _closed_bars(connection, item, bot["interval"], 300, end=now)
    total_budget = Decimal(bot["order_notional_usdt"])
    positions = {
        item: Decimal(qty)
        for item, qty in bot["state"].get("positions", {}).items()
        if Decimal(qty) > 0
    }
    positions[symbol] = position
    current, missing = _rotation_current_weights(positions, bars, list(spec.symbols), total_budget)
    target = dict(current)
    target_weight = float(target_notional / total_budget)
    target[symbol] = target_weight
    pending_buys = (await connection.execute(select(
        paper_bot_intents.c.symbol, paper_bot_intents.c.target_notional,
    ).where(
        paper_bot_intents.c.bot_id == bot["id"],
        paper_bot_intents.c.status == "pending",
        paper_bot_intents.c.action == "BUY",
        paper_bot_intents.c.detail == "rotation",
        paper_bot_intents.c.id != intent["id"],
    ))).all()
    for pending in pending_buys:
        if pending.target_notional is not None:
            target[pending.symbol] = max(
                target.get(pending.symbol, 0.0), float(pending.target_notional / total_budget),
            )
    adjusted, diagnostics = _rotation_risk_overlay(
        spec, bot["params"], bars, positions, target, total_budget, interval,
        required_latest=_latest_closed_open(now, interval),
    )
    if diagnostics is None:
        return None
    if missing or not diagnostics["valid"]:
        return "risk_snapshot_invalid"
    if diagnostics["reduce_only"]:
        return "risk_reduce_only" if diagnostics["reason"] is None else f"risk_{diagnostics['reason']}"
    if adjusted.get(symbol, 0.0) + 1e-12 < target_weight:
        return "risk_gate_block"
    return None


async def _decide_rotation(connection, bot, rows, interval, now):
    latest = rows[-1]["open_ts"]
    spec = RotationRequest.model_validate(bot["rotation_spec"])
    bars = {bot["symbol"]: rows}
    for symbol in spec.symbols[1:]:
        bars[symbol] = await _closed_bars(connection, symbol, bot["interval"], 1500, end=latest)
    hedge = _hedge_state(bot)
    hedge_created = False
    hedge_enabled = (
        bot["venue"] == "paper" and spec.hedge is not None and spec.hedge.enabled
    )
    if hedge_enabled:
        hedge, hedge_created = await _hedge_tick(connection, bot, spec, bars, latest, interval, now)
        if hedge != _hedge_state(bot):
            await _set_state(connection, bot, now, hedge=hedge)
            bot = {**bot, "state": {**bot["state"], "hedge": hedge}}
    last = bot["state"].get("last_rebalance_open_ts")
    if last and latest - datetime.fromisoformat(last) < bot["params"]["rebalance_bars"] * interval:
        if spec.risk_gate is None:
            return hedge_created
        positions = {
            symbol: Decimal(qty)
            for symbol, qty in bot["state"].get("positions", {}).items()
            if Decimal(qty) > 0
        }
        if not positions:
            return hedge_created
        total_budget = Decimal(bot["order_notional_usdt"])
        current_weights, _missing_drift_marks = _rotation_current_weights(
            positions, bars, list(spec.symbols), total_budget,
        )
        risk_weights = _rotation_midperiod_risk_weights(
            current_weights, bot["state"].get("target"), list(spec.symbols),
        )
        adjusted_weights, risk_diagnostics = _rotation_risk_overlay(
            spec, bot["params"], bars, positions, risk_weights, total_budget, interval,
            required_latest=latest,
        )
        if not risk_diagnostics or not risk_diagnostics["reduce_only"]:
            return hedge_created
        target_notional = {
            symbol: total_budget * Decimal(str(weight))
            for symbol, weight in adjusted_weights.items()
            if weight > 0
        }
        usable = {
            symbol for symbol in spec.symbols
            if bars.get(symbol) and bars[symbol][-1]["open_ts"] == latest
        }
        closes = {symbol: Decimal(bars[symbol][-1]["close"]) for symbol in usable}
        actions = {
            symbol: action
            for symbol, action in _rotation_delta_actions(positions, target_notional, closes, usable).items()
            if action == "SELL"
        }
        if actions:
            pending = (await connection.execute(select(
                paper_bot_intents.c.symbol, paper_bot_intents.c.action,
            ).where(
                paper_bot_intents.c.bot_id == bot["id"], paper_bot_intents.c.status == "pending",
                paper_bot_intents.c.detail.in_(("rotation", ROTATION_RISK_DETAIL)),
            ))).all()
            waiting = {(row.symbol, row.action) for row in pending}
            intents = [
                dict(id=uuid4(), bot_id=bot["id"], exchange=market.EXCHANGE, market=market.MARKET,
                     symbol=symbol, timeframe=bot["interval"], open_ts=latest, action="SELL",
                     status="pending", detail=ROTATION_RISK_DETAIL, created_at=now,
                     target_notional=target_notional.get(symbol, Decimal("0")),
                     policy_version=ROTATION_RUNTIME_POLICY_VERSION)
                for symbol in sorted(actions)
                if (symbol, "SELL") not in waiting
            ]
            created = None
            if intents:
                created = await connection.scalar(insert(paper_bot_intents).values(intents)
                                                  .on_conflict_do_nothing().returning(paper_bot_intents.c.id))
            await _set_state(
                connection, bot, now,
                target_effective={
                    symbol: format(Decimal(str(weight)), "f")
                    for symbol, weight in adjusted_weights.items() if weight > 0
                },
                target_notional={symbol: format(value, "f") for symbol, value in target_notional.items()},
                risk=risk_diagnostics,
                policy_version=ROTATION_RUNTIME_POLICY_VERSION,
                budget_semantics="order_notional_total_budget",
                evidence_class="operational_observation",
            )
            return created is not None or hedge_created
        return hedge_created
    positions = {
        symbol: Decimal(qty)
        for symbol, qty in bot["state"].get("positions", {}).items()
        if Decimal(qty) > 0
    }
    total_budget = Decimal(bot["order_notional_usdt"])
    current_weights, _missing_current_marks = _rotation_current_weights(
        positions, bars, list(spec.symbols), total_budget,
    )
    allocation_diagnostics = {}
    weights, usable, empty_reason = rotation_selection(
        spec, bot["params"], bars, latest, interval,
        previous_weights=current_weights,
        allocation_diagnostics=allocation_diagnostics,
    )
    if not usable:
        return hedge_created

    adjusted_weights, risk_diagnostics = _rotation_risk_overlay(
        spec, bot["params"], bars, positions, weights, total_budget, interval,
        required_latest=latest,
    )
    target_notional = {
        symbol: total_budget * Decimal(str(weight))
        for symbol, weight in adjusted_weights.items()
        if weight > 0
    }
    closes = {
        symbol: Decimal(bars[symbol][-1]["close"])
        for symbol in usable
        if bars.get(symbol) and bars[symbol][-1]["open_ts"] == latest
    }
    actions = _rotation_delta_actions(positions, target_notional, closes, usable)
    # An unsent intent belongs to its original target. Already submitted orders still have to settle.
    await connection.execute(update(paper_bot_intents).where(
        paper_bot_intents.c.bot_id == bot["id"], paper_bot_intents.c.status == "pending",
        paper_bot_intents.c.open_ts < latest,
        paper_bot_intents.c.id.not_in(select(live_orders.c.id).where(live_orders.c.bot_id == bot["id"])),
    ).values(status="cancelled", detail="rotation_rebalanced", executed_at=now))
    intents = [
        dict(id=uuid4(), bot_id=bot["id"], exchange=market.EXCHANGE, market=market.MARKET,
             symbol=symbol, timeframe=bot["interval"], open_ts=latest, action=action,
             status="pending", detail="rotation", created_at=now,
             target_notional=target_notional.get(symbol, Decimal("0")),
             policy_version=ROTATION_RUNTIME_POLICY_VERSION)
        for action in ("SELL", "BUY")
        for symbol, intent_action in sorted(actions.items())
        if intent_action == action
    ]
    created = None
    if intents:
        created = await connection.scalar(insert(paper_bot_intents).values(intents)
                                          .on_conflict_do_nothing().returning(paper_bot_intents.c.id))
    operator_risk = dict(risk_diagnostics or {})
    if allocation_diagnostics:
        operator_risk["allocation"] = allocation_diagnostics
    if empty_reason:
        operator_risk["decision_reason"] = empty_reason
    state = await _set_state(
        connection, bot, now,
        target={symbol: format(weight, "f") for symbol, weight in weights.items()},
        target_effective={symbol: format(Decimal(str(weight)), "f") for symbol, weight in adjusted_weights.items() if weight > 0},
        target_notional={symbol: format(value, "f") for symbol, value in target_notional.items()},
        risk=operator_risk or None,
        policy_version=ROTATION_RUNTIME_POLICY_VERSION,
        budget_semantics="order_notional_total_budget",
        evidence_class="operational_observation",
        last_rebalance_open_ts=latest.isoformat(), hedge=hedge,
    )
    bot = {**bot, "state": state}
    if hedge_enabled and not _hedge_is_open(hedge):
        # The hedge opens only once this rebalance leaves no longs: the
        # sells above are intents until they settle, so the check counts
        # what this rebalance sells as already gone.
        remaining = {
            symbol for symbol in positions
            if not (actions.get(symbol) == "SELL" and target_notional.get(symbol, Decimal("0")) == 0)
        }
        if not remaining and not any(action == "BUY" for action in actions.values()):
            hedge_created = await _hedge_open_tick(
                connection, bot, spec, bars, latest, interval, now, remaining,
            ) or hedge_created
    if (
        bot["venue"] == "paper" and not weights and not positions and not intents
        and not hedge_created and not _hedge_is_open(hedge)
        and not await _pending(connection, bot["id"])
    ):
        # Due rebalance on sufficient data that targeted and held nothing,
        # hedge closed, nothing waiting: record the stand-aside explicitly
        # so a quiet day is evidence, not absence. Observe-only; the unique
        # key dedupes repeat ticks on the same candle.
        await connection.execute(insert(paper_rotation_decisions).values(
            bot_id=bot["id"], candle_open_ts=latest, recorded_at=now,
            outcome="stand_aside", reason=empty_reason,
        ).on_conflict_do_nothing(index_elements=["bot_id", "candle_open_ts"]))
    return created is not None or hedge_created


async def decide(connection, bot_id, now: datetime) -> bool:
    """Advance one bot to the newest closed candle and record its intent, if any."""
    bot = (await connection.execute(
        select(paper_bots).where(
            paper_bots.c.id == bot_id, paper_bots.c.status == "running",
        ).with_for_update(skip_locked=True)
    )).mappings().first()
    if bot is None:
        return False
    # An exchange bot's holdings live at the exchange; they are checked when the intent executes.
    rotation = bot["strategy"] == "rotation"
    position = Decimal(bot["position_qty"])
    if not rotation and bot["venue"] == "paper":
        position = await _position(connection, bot, now)
    interval = INTERVALS[bot["interval"]]
    rows = await _closed_bars(
        connection, bot["symbol"], bot["interval"], 1500 if rotation or bot["strategy"] == "composite" else 500,
    )
    if not rows:
        return False
    segment_start = len(rows) - 1
    while segment_start > 0 and rows[segment_start]["open_ts"] - rows[segment_start - 1]["open_ts"] == interval:
        segment_start -= 1
    rows = rows[segment_start:]
    latest = rows[-1]
    if bot["last_candle_open_ts"] and latest["open_ts"] <= bot["last_candle_open_ts"]:
        return False
    if await connection.scalar(select(market_series_state.c.status).where(
        market_series_state.c.exchange == market.EXCHANGE,
        market_series_state.c.market == market.MARKET,
        market_series_state.c.symbol == bot["symbol"],
        market_series_state.c.timeframe == bot["interval"],
    )) == "gap":
        logger.warning(
            "Skipping paper bot on a candle gap bot_id=%s symbol=%s interval=%s",
            bot_id, bot["symbol"], bot["interval"],
        )
        return False
    if latest["open_ts"] + interval < now - interval * 2:
        logger.warning(
            "Skipping paper bot with stale candles bot_id=%s symbol=%s interval=%s latest_open_ts=%s",
            bot_id, bot["symbol"], bot["interval"], latest["open_ts"],
        )
        return False
    await connection.execute(update(paper_bots).where(
        paper_bots.c.id == bot_id,
    ).values(last_candle_open_ts=latest["open_ts"], updated_at=now))
    if rotation:
        return await _decide_rotation(connection, bot, rows, interval, now)
    closes = [Decimal(row["close"]) for row in rows]
    if bot["strategy"] == "consensus":
        if position <= 0 and len(rows) < CONSENSUS_WARMUP:
            return False
        action = None
        if position > 0:
            if consensus_exit(bot["state"].get("voters", []), closes) and not await _exit_behind_pending(
                connection, bot_id,
            ):
                action = "SELL"
        elif not (voters := consensus_votes(closes)):
            # A stopped-out bot waits for the signal that lost to end before it may enter again.
            if bot["state"].get("stopped"):
                await _set_state(connection, bot, now, stopped=None)
        elif not bot["state"].get("stopped") and not await _btc_drop(connection, bot["params"], now):
            action = "BUY"
            await _set_state(connection, bot, now, voters=voters)
    elif bot["strategy"] == "composite":
        spec = CompositeSignalSpec.model_validate(bot["signal_spec"])
        if any(component.feature == "funding_rate" for component in spec.components):
            rows = await attach_funding(connection, bot["symbol"], bot["interval"], rows)
        action = composite_signal(spec, rows, position > 0)
    else:
        action = signal(bot["strategy"], bot["params"], closes, position > 0)
        if bot["venue"] != "paper":
            if action is None and position > 0 and bot["state"].get("exiting") \
                    and not await _exit_behind_pending(connection, bot_id):
                action = "SELL"
            if action == "SELL":
                await _set_state(connection, bot, now, exiting=True)
    if action is None:
        return False
    created = await connection.scalar(insert(paper_bot_intents).values(
        id=uuid4(), bot_id=bot_id, exchange=market.EXCHANGE, market=market.MARKET,
        symbol=bot["symbol"], timeframe=bot["interval"], open_ts=latest["open_ts"],
        action=action, status="pending", created_at=now,
    ).on_conflict_do_nothing().returning(paper_bot_intents.c.id))
    return created is not None


async def _balance(connection, bot, symbol):
    row = (await connection.execute(
        select(paper_balances.c.free, paper_balances.c.locked).where(
            paper_balances.c.username == bot["username"],
            paper_balances.c.asset == market.base_asset(symbol),
        )
    )).mappings().first()
    if row is None:
        return Decimal("0"), Decimal("0")
    return Decimal(row["free"]), Decimal(row["free"]) + Decimal(row["locked"])


def _position_qty(bot, symbol):
    if bot["strategy"] == "rotation":
        return Decimal(bot["state"].get("positions", {}).get(symbol, "0"))
    return Decimal(bot["position_qty"])


async def _record_position(connection, bot, symbol, position, now):
    if bot["strategy"] == "rotation":
        positions = dict(bot["state"].get("positions", {}))
        if position > 0:
            positions[symbol] = format(position, "f")
        else:
            positions.pop(symbol, None)
        state = await _set_state(
            connection, bot, now, positions=positions, exiting=bot["state"].get("exiting") if positions else None,
        )
        return {**bot, "state": state}
    await connection.execute(update(paper_bots).where(paper_bots.c.id == bot["id"]).values(
        position_qty=position, updated_at=now,
    ))
    return {**bot, "position_qty": position}


async def _position(connection, bot, now, symbol=None):
    """The bot's position, clamped to what the account still holds."""
    symbol = symbol or bot["symbol"]
    _, held = await _balance(connection, bot, symbol)
    booked = _position_qty(bot, symbol)
    position = min(booked, held)
    if position != booked:
        await _record_position(connection, bot, symbol, position, now)
    return position


async def execute_intents(engine, now: datetime | None = None, books=None, adapter=None) -> int:
    """Turn pending intents into paper or sandbox orders; returns the number of orders placed.

    The order, the bot position, the bot event and the intent status commit together,
    so a retry after a crash finds the intent either still pending or already closed.
    """
    now = now or datetime.now(timezone.utc)
    placed, failed = 0, []
    rotation_buy = (paper_bot_intents.c.detail == "rotation") & (paper_bot_intents.c.action == "BUY")
    async with trading.open_books(books) as books:
        while True:
            try:
                async with engine.begin() as connection:
                    intent = (await connection.execute(
                        select(paper_bot_intents).where(
                            paper_bot_intents.c.status == "pending",
                            paper_bot_intents.c.id.not_in(failed),
                        ).order_by(
                            paper_bot_intents.c.created_at, rotation_buy.is_(True), paper_bot_intents.c.id,
                        )
                        .limit(1).with_for_update(skip_locked=True)
                    )).mappings().first()
                    if intent is None:
                        return placed
                    failed.append(intent["id"])
                    result = await _execute(engine, connection, intent, now, books, adapter)
                    if result is not None:
                        placed += result
                        failed.pop()
            except Exception:
                logger.exception("Paper bot intent failed intent_id=%s", failed[-1] if failed else None)
                if not failed:
                    return placed


async def _close_hedge_position(connection, bot, hedge, price, now, reason) -> dict | None:
    """Settle an open paper short at `price` (1x isolated margin).

    Funding is accrued through now first, then the margin is released and
    the realised P&L (entry minus exit, less the futures taker fee on the
    close) is booked to the free USDT balance. Returns the flat hedge dict
    to persist, or None when no hedge was open. The caller owns the event
    and intent bookkeeping; the balance move and the state update commit
    with the caller's transaction.
    """
    if not _hedge_is_open(hedge):
        return None
    hedge = await _accrue_hedge_funding(connection, bot, hedge, int(now.timestamp() * 1000), now)
    quantity = Decimal(hedge["qty"])
    entry = Decimal(hedge["entry_price"])
    notional = Decimal(hedge["notional"])
    config = RotationRequest.model_validate(bot["rotation_spec"]).hedge
    fee = quantity * price * config.futures_fee_rate
    realised = quantity * (entry - price) - fee
    await trading._ensure_balances(connection, bot["username"], set())
    balances = await trading._lock_balances(connection, bot["username"])
    usdt = balances[market.QUOTE_ASSET]
    release = min(notional, Decimal(usdt["locked"]))
    free_delta = release + realised
    clamped = False
    if Decimal(usdt["free"]) + free_delta < 0:
        # Unreachable at 1x with a 10% stop (the loss is bounded by the
        # margin), but never let a settlement push the balance negative.
        logger.warning(
            "Hedge close settlement clamped to the free balance bot_id=%s realised=%s",
            bot["id"], realised,
        )
        free_delta = -Decimal(usdt["free"])
        clamped = True
    await trading._move(connection, bot["username"], balances, market.QUOTE_ASSET, free_delta, -release)
    position_id = _hedge_position_id(bot["id"], hedge["opened_ts"])
    await trading._journal_movement(
        connection,
        event_key=f"hedge_close:{position_id}",
        username=bot["username"],
        bot_id=bot["id"],
        order_id=None,
        occurred_at=now,
        kind="hedge_close",
        free_delta=trading._quantize(free_delta),
        locked_delta=trading._quantize(-release),
        fee_usdt=trading._quantize(fee),
        detail={
            "hedge_position_id": str(position_id), "symbol": hedge["symbol"],
            "qty": hedge["qty"], "entry_price": hedge["entry_price"],
            "exit_price": format(price, "f"), "notional": hedge["notional"],
            "margin_released": format(release, "f"),
            "realised_pnl": format(realised, "f"),
            "funding_pnl": hedge.get("funding_pnl", "0"),
            "clamped": clamped, "reason": reason,
        },
    )
    return {
        "status": "flat", "symbol": hedge["symbol"], "side": "SHORT",
        "funding_pnl": hedge.get("funding_pnl", "0"),
        "funding_last_ms": hedge.get("funding_last_ms"),
        "last_close_reason": reason,
        "last_close_price": format(price, "f"),
        "last_close_ts": now.isoformat(),
        "last_realised_pnl": format(realised, "f"),
        "confirm_bars": 0,
    }


async def _settle_open_hedge(connection, bot, now, reason) -> bool:
    """Close an open paper hedge when its bot stops or is deleted.

    Best effort: without any price at all the hedge stays open in state
    (a made-up fill would be worse) and the caller decides what to do.
    The price is the latest 1m close, falling back to the latest closed
    bar at the bot's interval.
    """
    hedge = _hedge_state(bot)
    if not _hedge_is_open(hedge):
        return True
    if bot["venue"] != "paper":
        return False
    config = RotationRequest.model_validate(bot["rotation_spec"]).hedge
    if config is None or not config.enabled:
        return False
    try:
        price = await trading._required_price(connection, config.hedge_symbol, now)
    except HTTPException:
        latest = (await connection.execute(select(candles.c.close).where(
            candles.c.exchange == market.EXCHANGE, candles.c.market == market.MARKET,
            candles.c.symbol == config.hedge_symbol, candles.c.timeframe == bot["interval"],
            candles.c.is_closed.is_(True),
        ).order_by(candles.c.open_ts.desc()).limit(1))).scalar_one_or_none()
        if latest is None:
            logger.warning("Cannot settle open hedge without a price bot_id=%s", bot["id"])
            return False
        price = Decimal(latest)
    flat = await _close_hedge_position(connection, bot, hedge, price, now, reason)
    if flat is None:
        return False
    # No bot event: the event log keys one row per candle, and this close
    # belongs to no candle; the flat state below is the audit trail.
    await _set_state(connection, bot, now, hedge=flat)
    return True


async def _execute_hedge(connection, intent, bot, now, close, reject) -> int | None:
    """Simulate a paper short-perpetual fill for a hedge intent.

    No spot order and no exchange call: the fill is booked straight into
    the paper USDT balance and the bot's hedge state (design/short-hedge
    §7.1). Returns None to leave the intent pending when the price is
    unknown or the open cannot settle yet (the rebalance sells have not
    landed, so the no-longs rule still holds).
    """
    if bot["venue"] != "paper":
        return await reject("hedge_futures_unavailable")
    config = RotationRequest.model_validate(bot["rotation_spec"]).hedge
    if config is None or not config.enabled:
        return await reject("hedge_disabled")
    hedge = _hedge_state(bot)
    symbol = config.hedge_symbol
    try:
        price = await trading._required_price(connection, symbol, now)
    except HTTPException:
        return None
    if intent["detail"] == HEDGE_OPEN_DETAIL:
        if _hedge_is_open(hedge):
            await close("cancelled", "hedge_open")
            return 0
        if await _pending_rotation_sell(connection, bot["id"]):
            return None
        if any(Decimal(qty) > 0 for qty in bot["state"].get("positions", {}).values()):
            return None
        await trading._ensure_balances(connection, bot["username"], set())
        balances = await trading._lock_balances(connection, bot["username"])
        await trading._ensure_risk_settings(connection, bot["username"])
        settings = (await connection.execute(
            select(paper_risk_settings).where(
                paper_risk_settings.c.username == bot["username"],
            ).with_for_update()
        )).mappings().one()
        # A first spot buy can insert its base-asset row after the first balance
        # scan starts. Once the shared risk row is held, order fills cannot
        # commit underneath this measurement; refresh without row locks because
        # locking a newly inserted asset now would invert asset lock order.
        balances = await trading._read_balances(connection, bot["username"])
        usdt = balances[market.QUOTE_ASSET]
        # Size on this bot's capital (order notional), capped by shared USDT;
        # the open rule already ensures no spot holdings.
        equity = min(
            Decimal(usdt["free"]) + Decimal(usdt["locked"]),
            Decimal(bot["order_notional_usdt"]),
        )
        notional = equity * config.hedge_pct
        quantity = _floor8(notional / price)
        fee = notional * config.futures_fee_rate
        if quantity <= 0 or equity <= 0 or Decimal(usdt["free"]) < notional + fee:
            return await reject("insufficient_balance")
        account_equity = await trading._equity_usdt(connection, balances)
        open_margin = await trading._open_hedge_margin(connection, bot["username"])
        margin_cap = account_equity * Decimal(settings["max_hedge_margin_pct"]) / Decimal("100")
        if open_margin is None or open_margin + notional > margin_cap:
            return await reject("account_hedge_cap")
        await trading._move(
            connection, bot["username"], balances, market.QUOTE_ASSET,
            -(notional + fee), notional,
        )
        opened_ts = intent["open_ts"].isoformat()
        position_id = _hedge_position_id(bot["id"], opened_ts)
        await trading._journal_movement(
            connection,
            event_key=f"hedge_open:{position_id}",
            username=bot["username"],
            bot_id=bot["id"],
            order_id=None,
            occurred_at=now,
            kind="hedge_open",
            free_delta=trading._quantize(-(notional + fee)),
            locked_delta=trading._quantize(notional),
            fee_usdt=trading._quantize(fee),
            detail={
                "hedge_position_id": str(position_id), "symbol": symbol,
                "qty": format(quantity, "f"), "price": format(price, "f"),
                "notional": format(notional, "f"), "margin": format(notional, "f"),
                "opened_ts": opened_ts,
            },
        )
        close_ms = (
            int(intent["open_ts"].timestamp() * 1000)
            + int(INTERVALS[intent["timeframe"]].total_seconds() * 1000) - 1
        )
        await _set_state(connection, bot, now, hedge={
            "status": "open", "symbol": symbol, "side": "SHORT",
            "entry_price": format(price, "f"), "qty": format(quantity, "f"),
            "notional": format(notional, "f"), "margin": format(notional, "f"),
            "opened_ts": opened_ts,
            "funding_pnl": "0", "funding_last_ms": close_ms,
        })
        await _event(connection, bot, intent["open_ts"], "SELL", detail=HEDGE_OPEN_DETAIL, now=now)
        await close("placed", HEDGE_OPEN_DETAIL)
        return 1
    if intent["detail"] == HEDGE_CLOSE_DETAIL:
        if not _hedge_is_open(hedge):
            await close("cancelled", "hedge_closed")
            return 0
        flat = await _close_hedge_position(
            connection, bot, hedge, price, now, hedge.get("close_reason") or "hedge_close",
        )
        if flat is None:
            await close("cancelled", "hedge_closed")
            return 0
        await _set_state(connection, bot, now, hedge=flat)
        await _event(connection, bot, intent["open_ts"], "BUY", detail=HEDGE_CLOSE_DETAIL, now=now)
        await close("placed", HEDGE_CLOSE_DETAIL)
        return 1
    return await reject("hedge_unknown_intent")


async def _execute(engine, connection, intent, now, books, adapter) -> int | None:
    async def close(status, detail=None, order_id=None):
        await connection.execute(update(paper_bot_intents).where(
            paper_bot_intents.c.id == intent["id"],
        ).values(status=status, detail=detail, order_id=order_id, executed_at=now))

    async def reject(detail):
        await _event(connection, bot, intent["open_ts"], "REJECTED", detail=detail, now=now)
        await close("rejected", detail)
        return 0

    bot = (await connection.execute(
        select(paper_bots).where(paper_bots.c.id == intent["bot_id"])
        .with_for_update(skip_locked=True, key_share=True)
    )).mappings().first()
    if bot is None:
        # The bot row is locked (a stop/start or another tick holds it and may be
        # waiting for this intent): leave the intent pending for the next pass.
        return None
    if bot["venue"] != "paper":
        # An order already sent for this intent is booked even if the bot stopped or the candle aged.
        sent = (await connection.execute(
            select(live_orders).where(live_orders.c.id == intent["id"])
        )).mappings().first()
        if sent is not None:
            return await _settle_exchange(connection, intent, bot, sent, now, close, reject)
    if bot["status"] != "running":
        await close("cancelled", "bot_stopped")
        return 0
    interval = INTERVALS[intent["timeframe"]]
    if intent["open_ts"] + interval < now - interval * 2:
        await close("expired", "stale_candle")
        return 0
    if intent["detail"] in HEDGE_DETAILS:
        # Simulated futures leg: never a spot order, never an exchange call.
        return await _execute_hedge(connection, intent, bot, now, close, reject)
    action = intent["action"]
    if action == "BUY" and bot["strategy"] == "consensus" and await _btc_drop(connection, bot["params"], now):
        # Bitcoin started falling while the entry waited.
        return await reject("btc_guard")
    if bot["venue"] != "paper":
        return await _execute_exchange(engine, connection, intent, bot, now, adapter, close, reject)
    rotation = bot["strategy"] == "rotation"
    symbol = intent["symbol"] if rotation else bot["symbol"]
    position_qty = await _position(connection, bot, now, symbol)
    target_notional = _target_notional(intent)
    if action == "BUY" and position_qty > 0 and (not rotation or target_notional is None):
        # An earlier intent already opened the position while this one waited.
        await close("cancelled", "position_open")
        return 0
    if action == "BUY":
        try:
            mark = await trading._required_price(connection, symbol, now)
        except HTTPException as error:
            return await reject(str(error.detail)[:64])
        # Size from the asks the order will walk, not the last close.
        book = await books.get(symbol)
        if book is None:
            return await reject("depth_unavailable")
        if rotation and target_notional is not None:
            budget = max(Decimal("0"), target_notional - position_qty * mark)
            if budget <= 0:
                await close("cancelled", "rotation_up_to_date")
                return 0
            await trading._ensure_balances(connection, bot["username"], {market.QUOTE_ASSET})
            free_quote = await connection.scalar(select(paper_balances.c.free).where(
                paper_balances.c.username == bot["username"], paper_balances.c.asset == market.QUOTE_ASSET,
            )) or Decimal("0")
            budget = min(budget, Decimal(free_quote) / (Decimal("1") + trading.FEES.taker_rate))
            risk_block = await _rotation_pre_submit_risk_block(
                connection, bot, intent, position_qty, symbol, now,
            )
            if risk_block:
                return await reject(risk_block[:64])
        else:
            budget = await _risk_budget(connection, bot, intent)
            if budget is None:
                return await reject("rotation_weight_missing" if rotation else "volatility_unavailable")
        if bot["strategy"] == "consensus":
            await trading._ensure_balances(connection, bot["username"], {market.QUOTE_ASSET})
            free = await connection.scalar(select(paper_balances.c.free).where(
                paper_balances.c.username == bot["username"], paper_balances.c.asset == market.QUOTE_ASSET,
            )) or Decimal("0")
            budget = min(budget, _tier_budget(bot, Decimal(free)))
        quantity = trading.buy_quantity_for(budget, book)
        if quantity <= 0:
            return await reject("insufficient_liquidity")
    else:
        free_quantity, _ = await _balance(connection, bot, symbol)
        if rotation and target_notional is not None:
            try:
                mark = await trading._required_price(connection, symbol, now)
            except HTTPException as error:
                return await reject(str(error.detail)[:64])
            excess = position_qty * mark - target_notional
            if excess <= 0:
                await close("cancelled", "rotation_up_to_date")
                return 0
            quantity = _floor8(min(position_qty, excess / mark, free_quantity))
        else:
            quantity = _floor8(min(position_qty * _sell_share(intent), free_quantity))
        if quantity <= 0:
            return await reject("insufficient_balance")
    body = PaperOrderRequest(
        symbol=symbol, side=action, type="MARKET", quantity=format(quantity, "f"),
    )
    try:
        async with connection.begin_nested():
            order = await trading._place_order(
                connection, bot["username"], body, now, bot_id=bot["id"], books=books,
            )
    except HTTPException as error:
        return await reject(str(error.detail)[:64])
    filled = Decimal(order["filled_quantity"]) if rotation else quantity
    position = position_qty + filled if action == "BUY" else max(Decimal("0"), position_qty - filled)
    await _record_position(connection, bot, symbol, position, now)
    if bot["strategy"] == "consensus":
        price = order["fill_price"] or await trading._required_price(connection, bot["symbol"], now)
        await _book_entry(connection, bot, intent, position, price, now)
    await _event(connection, bot, intent["open_ts"], action, order_id=order["id"], detail=intent["detail"], now=now)
    await close("placed", intent["detail"], order_id=order["id"])
    return 1


async def _risk_budget(connection, bot, intent) -> Decimal | None:
    """The bot's order budget scaled by the volatility at the intent's candle; None when it cannot be measured."""
    budget = Decimal(bot["order_notional_usdt"])
    if bot["strategy"] == "rotation":
        weight = bot["state"].get("target", {}).get(intent["symbol"])
        return budget * Decimal(weight) if weight is not None else None
    if bot["risk_pct"] is None:
        return budget
    rows = (await connection.execute(
        select(candles.c.high, candles.c.low, candles.c.close).where(
            candles.c.exchange == market.EXCHANGE,
            candles.c.market == market.MARKET,
            candles.c.symbol == intent["symbol"],
            candles.c.timeframe == bot["interval"],
            candles.c.is_closed.is_(True),
            candles.c.open_ts <= intent["open_ts"],
        ).order_by(candles.c.open_ts.desc()).limit(ATR_PERIOD + 1)
    )).mappings().all()
    return entry_budget(budget, list(reversed(rows)), bot["risk_pct"])


def _tier_budget(bot, free_quote: Decimal) -> Decimal:
    """Entry size of a consensus bot: the tier's share of free USDT for the number of agreeing strategies."""
    return free_quote * consensus_tier_pct(bot["params"], len(bot["state"].get("voters", []))) / 100


def _target_notional(intent) -> Decimal | None:
    value = intent.get("target_notional")
    return Decimal(str(value)) if value is not None else None


def _sell_share(intent) -> Decimal:
    return Decimal("0.5") if intent["detail"] == "btc_guard" else Decimal("1")


async def _book_entry(connection, bot, intent, position: Decimal, price, now) -> None:
    """Keep the entry price while a consensus position is open; clear the position's state when it closes."""
    if intent["action"] == "BUY":
        await _set_state(connection, bot, now, entry_price=format(Decimal(price), "f"), guard_at=None)
    elif position <= 0:
        await _set_state(
            connection, bot, now, entry_price=None, voters=None, guard_at=None, stopping=None,
            stopped=True if intent["detail"] == "stop_loss" or bot["state"].get("stopping") else None,
        )
    elif intent["detail"] == "stop_loss":
        await _set_state(connection, bot, now, stopping=True)


async def _settle_exchange(connection, intent, bot, order, now, close, reject, filters=None) -> int | None:
    """Book the outcome of the exchange order sent for an intent; None while it is unknown."""
    if order["status"] in ("pending_submit", "unknown"):
        return None
    rotation = bot["strategy"] == "rotation"
    symbol = intent["symbol"] if rotation else bot["symbol"]
    filled, action, position = Decimal(order["filled_quantity"]), intent["action"], _position_qty(bot, symbol)
    if filled <= 0:
        return await reject((order["reject_reason"] or f"order_{order['status']}")[:64])
    position = position + filled if action == "BUY" else max(Decimal("0"), position - filled)
    if action == "SELL" and filters is not None and position > 0:
        remainder = position
        if filters.step_size:
            remainder = (position / filters.step_size).to_integral_value(rounding=ROUND_DOWN) * filters.step_size
        average_price = Decimal(order["quote_quantity"]) / filled
        if remainder < filters.min_quantity or remainder * average_price < filters.min_notional:
            position = Decimal("0")
    await _record_position(connection, bot, symbol, position, now)
    if bot["strategy"] == "consensus":
        price = Decimal(order["quote_quantity"]) / filled or await trading._required_price(connection, bot["symbol"], now)
        await _book_entry(connection, bot, intent, position, price, now)
    elif not rotation and bot["venue"] != "paper" and position <= 0:
        await _set_state(connection, bot, now, exiting=None)
    await _event(connection, bot, intent["open_ts"], action, detail=intent["detail"] or "exchange", now=now)
    await close("placed", intent["detail"] or "exchange")
    return 1


async def _execute_exchange(engine, connection, intent, bot, now, adapter, close, reject) -> int | None:
    """Send one exchange intent as a MARKET order through the live risk gate.

    The intent ID is the order ID, so a retry after a crash or a timeout finds the first
    attempt instead of submitting twice. Returns None to leave the intent pending.
    """
    if await connection.scalar(select(func.count()).select_from(live_orders).where(
        live_orders.c.bot_id == bot["id"], live_orders.c.status.in_(("pending_submit", "unknown")),
    )):
        # An earlier order of this bot has no known outcome yet, so its position is not known either.
        return None
    real_money = bot["venue"] == "live"
    if real_money != (exchange.mode() == "live"):
        # A sandbox bot never trades real money and a real-money bot never trades the sandbox:
        # the bot's position belongs to the other account and is left as it is.
        return await reject("live_bots_disabled")
    rotation = bot["strategy"] == "rotation"
    action, symbol = intent["action"], intent["symbol"] if rotation else bot["symbol"]
    position = _position_qty(bot, symbol)
    target_notional = _target_notional(intent)
    if action == "BUY" and position > 0 and (not rotation or target_notional is None):
        await close("cancelled", "position_open")
        return 0
    if adapter is None and exchange.mode() != "paper":
        # This caller has no exchange client; the worker's minute tick executes the intent.
        return None
    adapter = await live._for_user(adapter, bot["username"])
    def floor(value):
        step = filters.step_size
        return (value / step).to_integral_value(ROUND_DOWN) * step if step else value

    try:
        adapter = live.require_adapter(adapter)
        filters = await adapter.filters(symbol)
        if action == "BUY":
            price = await trading._required_price(connection, symbol, now)
            order_price = price
            if rotation and target_notional is not None:
                budget = max(Decimal("0"), target_notional - position * price)
                if budget <= 0:
                    await close("cancelled", "rotation_up_to_date")
                    return 0
                risk_block = await _rotation_pre_submit_risk_block(
                    connection, bot, intent, position, symbol, now,
                )
                if risk_block:
                    return await reject(risk_block[:64])
            else:
                budget = await _risk_budget(connection, bot, intent)
                if budget is None:
                    return await reject("rotation_weight_missing" if rotation else "volatility_unavailable")
            if real_money:
                # A fixed entry, sized so that its worst fill inside the price band stays under it.
                budget = LIVE_BOT_ENTRY_NOTIONAL_USDT
                order_price = filters.round_price(
                    price * (1 + live.MAX_PRICE_DEVIATION_PCT / 100), up=False,
                )
            elif bot["strategy"] == "consensus":
                quote = (await adapter.balances()).get(market.QUOTE_ASSET) or {"free": Decimal("0")}
                budget = min(budget, _tier_budget(bot, quote["free"]))
            elif rotation and target_notional is not None:
                quote = (await adapter.balances()).get(market.QUOTE_ASSET) or {"free": Decimal("0")}
                budget = min(budget, quote["free"])
                # The sandbox MARKET order is sent as IOC at the rounded top of
                # the price band, so size the top-up against that protected cost.
                order_price = filters.round_price(
                    price * (1 + live.MAX_PRICE_DEVIATION_PCT / 100), up=False,
                )
            quantity = budget / order_price
        else:
            base = (await adapter.balances()).get(market.base_asset(symbol)) or {
                "free": Decimal("0"), "locked": Decimal("0"),
            }
            if base["free"] + base["locked"] < position:
                # The account holds less than was booked (a fee taken in the coin): the bot cannot own more.
                position = base["free"] + base["locked"]
                bot = await _record_position(connection, bot, symbol, position, now)
            if rotation and target_notional is not None:
                mark = await trading._required_price(connection, symbol, now)
                excess = position * mark - target_notional
                if excess <= 0:
                    await close("cancelled", "rotation_up_to_date")
                    return 0
                quantity = min(position, excess / mark, base["free"])
            else:
                quantity = min(position * _sell_share(intent), base["free"])
            if _sell_share(intent) < 1:
                # A half the exchange would refuse as too small is sold as the whole position.
                worst = await trading._required_price(connection, symbol, now) * (
                    1 - live.MAX_PRICE_DEVIATION_PCT / 100
                )
                if floor(quantity) * worst < filters.min_notional:
                    quantity = min(position, base["free"])
        quantity = floor(quantity)
        if quantity <= 0 or quantity < filters.min_quantity:
            if action == "BUY":
                return await reject("filter_lot_size")
            held = floor(min(position, base["free"] + base["locked"]))
            if held <= 0 or held < filters.min_quantity:
                # The account no longer holds a sellable lot: the position is closed for the bot.
                await _record_position(connection, bot, symbol, Decimal("0"), now)
                if bot["strategy"] == "consensus":
                    await _book_entry(connection, bot, intent, Decimal("0"), None, now)
                elif not rotation and bot["venue"] != "paper":
                    await _set_state(connection, bot, now, exiting=None)
                return await reject("filter_lot_size")
            # The holdings are reserved by another open order; the position stays.
            return await reject("insufficient_balance")
        order = await live.place_order(
            engine, adapter, bot["username"],
            LiveOrderRequest(symbol=symbol, side=action, type="MARKET", quantity=format(quantity, "f")),
            order_id=intent["id"], bot_id=bot["id"],
        )
    except (exchange.ExchangeError, exchange.ExchangeUnavailable):
        return None
    except HTTPException as error:
        if error.status_code >= 500 and error.detail != "exchange_credentials_missing":
            return None
        return await reject(str(error.detail)[:64])
    return await _settle_exchange(
        connection, intent, bot, order.model_dump(), now, close, reject, filters=filters,
    )


async def _latest_open(connection, symbol, interval):
    return (await connection.execute(
        select(candles.c.open_ts).where(
            candles.c.exchange == market.EXCHANGE, candles.c.market == market.MARKET,
            candles.c.symbol == symbol, candles.c.timeframe == interval,
            candles.c.is_closed.is_(True),
        ).order_by(candles.c.open_ts.desc()).limit(1)
    )).scalar_one_or_none()


def _floor_utc(now: datetime, interval: timedelta) -> datetime:
    interval_seconds = int(interval.total_seconds())
    floored_seconds = int(now.astimezone(timezone.utc).timestamp()) // interval_seconds * interval_seconds
    return datetime.fromtimestamp(floored_seconds, timezone.utc)


async def _baseline_open(connection, symbol, interval, now):
    latest_closed = await _latest_open(connection, symbol, interval)
    wall_clock_baseline = _floor_utc(now, INTERVALS[interval]) - INTERVALS[interval]
    return max(latest_closed, wall_clock_baseline) if latest_closed else wall_clock_baseline


async def _bot_models(connection, username, *, bot_id=None):
    live_count = select(func.count()).select_from(live_orders).where(
        live_orders.c.bot_id == paper_bots.c.id,
    ).scalar_subquery()
    report = select(backtests.c.result["walk_forward"]).where(
        backtests.c.id == paper_bots.c.research_run_id, backtests.c.status == "succeeded",
    ).scalar_subquery()
    research_history = select(backtests.c.result["history"]).where(
        backtests.c.id == paper_bots.c.research_run_id, backtests.c.status == "succeeded",
    ).scalar_subquery()
    research_robustness = select(backtests.c.result["robustness"]).where(
        backtests.c.id == paper_bots.c.research_run_id, backtests.c.status == "succeeded",
    ).scalar_subquery()
    research_request = select(backtests.c.request).where(
        backtests.c.id == paper_bots.c.research_run_id, backtests.c.status == "succeeded",
    ).scalar_subquery()
    research_created_at = select(backtests.c.created_at).where(
        backtests.c.id == paper_bots.c.research_run_id, backtests.c.status == "succeeded",
    ).scalar_subquery()
    query = select(
        paper_bots,
        (func.count(paper_trade_orders.c.id) + live_count).label("orders_count"),
        report.label("report"),
        research_history.label("research_history"),
        research_robustness.label("research_robustness"),
        research_request.label("research_request"),
        research_created_at.label("research_created_at"),
    ).outerjoin(paper_trade_orders, paper_trade_orders.c.bot_id == paper_bots.c.id)
    query = query.where(paper_bots.c.username == username)
    if bot_id:
        query = query.where(paper_bots.c.id == bot_id)
    rows = (await connection.execute(query.group_by(paper_bots.c.id).order_by(
        paper_bots.c.created_at.desc(),
    ))).mappings().all()
    return [PaperBot.model_validate({
        **{key: (format(value, "f") if key in ("order_notional_usdt", "position_qty")
                 else format(value.normalize(), "f") if key == "risk_pct" and value is not None else value)
           for key, value in row.items()
           if key not in (
               "orders_count", "report", "research_history", "research_robustness", "research_request",
               "research_created_at", "research_run_id",
           )},
        "orders_count": row["orders_count"],
        "research": _research(
            row["research_run_id"], row["report"], row["research_request"], row["research_created_at"],
            row["research_history"], row["research_robustness"],
        ),
    }) for row in rows]


def _research(run_id, report, request, created_at, history, robustness):
    if not report:
        return None
    run_row = {
        "request": request,
        "result": {"walk_forward": report, "history": history, "robustness": robustness},
        "created_at": created_at,
    }
    approval_reason = research_approval(run_row, datetime.now(timezone.utc))
    return {
        "run_id": run_id, "verdict": verdict(report), "folds": len(report["folds"]),
        "approved": approval_reason is None, "approval_reason": approval_reason,
        **{key: report[key] for key in ("out_of_sample_sharpe", "efficiency", "profitable_folds")},
    }


def _research_value(body, key):
    return body.get(key) if isinstance(body, Mapping) else getattr(body, key)


def _rotation_request(body):
    if isinstance(body, Mapping):
        return body.get("rotation") or body.get("rotation_spec")
    return body.rotation


def _rotation_params(run, spec):
    params = run["result"]["walk_forward"]["folds"][-1].get("params")
    # Step-2 portfolio runs also record the per-fold grid values
    # risk_aversion (5/15) and cvar_limit_pct (3/4); the fixed keys stay
    # mandatory and every value must be an int in its registered set.
    if (
        not isinstance(params, dict)
        or not {"period", "top_k", "rebalance_bars"} <= params.keys()
        <= {"period", "top_k", "rebalance_bars", "risk_aversion", "cvar_limit_pct"}
        or any(type(value) is not int for value in params.values())
        or ("risk_aversion" in params and params["risk_aversion"] not in (5, 15))
        or ("cvar_limit_pct" in params and params["cvar_limit_pct"] not in (3, 4))
    ):
        raise HTTPException(409, detail="research_mismatch")
    try:
        rotation_parameter_grid(spec, {key: [value] for key, value in params.items()})
    except ValueError as error:
        raise HTTPException(409, detail="research_mismatch") from error
    return params


def _rotation_research_provenance(run, params) -> dict:
    """Verify and extract typed rotation provenance when the run manifest has it."""
    result = run["result"] or {}
    manifest = result.get("manifest")
    if not manifest:
        return {}
    if not any(manifest.get(key) for key in (
        "data_fingerprint_v2", "policy_version", "freeze_sha256", "frozen_params_sha256",
    )):
        return {}
    data_sha256 = (result.get("summary") or {}).get("input_sha256") or "unknown"
    if verify_manifest(manifest, config=run["request"], data_sha256=data_sha256):
        raise HTTPException(409, detail="research_mismatch")
    frozen_params_sha256 = sha256(canonical_json_bytes(params)).hexdigest()
    if manifest.get("frozen_params_sha256") not in (None, frozen_params_sha256):
        raise HTTPException(409, detail="research_mismatch")
    return {
        "policy_version": manifest.get("policy_version"),
        "freeze_sha256": manifest.get("freeze_sha256"),
        "frozen_params_sha256": manifest.get("frozen_params_sha256") or frozen_params_sha256,
        "data_fingerprint_v2": manifest.get("data_fingerprint_v2"),
        "budget_semantics": "order_notional_total_budget",
    }


async def _check_research(connection, username, body):
    """Match the user's finished walk-forward to the bot's market and strategy."""
    run = (await connection.execute(select(
        backtests.c.request, backtests.c.result, backtests.c.created_at,
    ).where(
        backtests.c.id == _research_value(body, "research_run_id"), backtests.c.username == username,
        backtests.c.status == "succeeded",
    ))).mappings().first()
    request = run and (run["request"] or {})
    composite_bot = _research_value(body, "strategy") == "composite"
    rotation_bot = _research_value(body, "strategy") == "rotation"
    if run and (
        bool(request.get("rotation")) != rotation_bot
        or (not composite_bot and (request.get("composite") or request.get("logistic")))
        or (composite_bot and not request.get("composite"))
    ):
        raise HTTPException(409, detail="research_mismatch")
    report = run and (run["result"] or {}).get("walk_forward")
    if not report or not report["folds"]:
        raise HTTPException(409, detail="research_not_found")
    request = run["request"]
    if rotation_bot:
        try:
            requested = RotationRequest.model_validate(_rotation_request(body)).model_dump(mode="json")
            researched = RotationRequest.model_validate(request["rotation"]).model_dump(mode="json")
        except ValidationError as error:
            raise HTTPException(409, detail="research_mismatch") from error
        if requested != researched or any(
            request.get(key) != _research_value(body, key) for key in ("symbol", "interval")
        ):
            raise HTTPException(409, detail="research_mismatch")
        return run
    if composite_bot:
        if not (run["result"] or {}).get("composite"):
            raise HTTPException(409, detail="research_not_found")
        same = all(
            request.get(key) == _research_value(body, key)
            for key in ("symbol", "interval")
        )
        if not same:
            raise HTTPException(409, detail="research_mismatch")
        return run
    same = all(request.get(key) == _research_value(body, key) for key in ("symbol", "interval", "strategy"))
    sized = Decimal(request["risk_pct"]) if request.get("risk_pct") else None
    risk_pct = _research_value(body, "risk_pct")
    mine = Decimal(risk_pct) if risk_pct else None
    params = _research_value(body, "params")
    params = params.model_dump() if hasattr(params, "model_dump") else params
    if not same or sized != mine or report["folds"][-1]["params"] != params:
        raise HTTPException(409, detail="research_mismatch")
    return run


def _composite_signal_spec(run) -> CompositeSignalSpec:
    result = run["result"]
    request = run["request"]
    zscore_bars = result["walk_forward"]["folds"][-1]["params"]["zscore_bars"]
    return CompositeSignalSpec.model_validate({
        "components": request["composite"]["score"]["components"],
        "weights": result["composite"]["weights"],
        "zscore_bars": zscore_bars,
        "entry": request["composite"]["entry"],
        "exit": request["composite"]["exit"],
    })


async def list_bots(engine, username):
    async with engine.connect() as connection:
        return await _bot_models(connection, username)


async def create_bot(engine, username, body: PaperBotCreate, redis=None):
    now = datetime.now(timezone.utc)
    async with engine.begin() as connection:
        requires_research = body.venue in ("exchange", "live")
        if requires_research and body.research_run_id is None:
            raise HTTPException(409, detail="research_required")
        run = None
        if body.research_run_id is not None:
            run = await _check_research(connection, username, body)
        if requires_research:
            reason = research_approval(run, now)
            if reason:
                raise HTTPException(409, detail=reason)
        if body.venue == "live":
            await live._confirm_password(connection, redis, username, body.password)
        await trading._ensure_risk_settings(connection, username)
        settings = (await connection.execute(
            select(paper_risk_settings.c.halted)
            .where(paper_risk_settings.c.username == username)
            .with_for_update()
        )).scalar_one_or_none()
        if settings is True:
            raise HTTPException(409, detail="risk_halted")
        count = await connection.scalar(select(func.count()).select_from(paper_bots).where(
            paper_bots.c.username == username,
        ))
        if count >= 10:
            raise HTTPException(409, detail="bot_limit")
        if body.venue == "exchange" and exchange.mode() == "paper":
            raise HTTPException(409, detail="exchange_mode_paper")
        if (body.venue == "live") != (exchange.mode() == "live") and body.venue != "paper":
            # A sandbox bot cannot run on mainnet, and a real-money bot runs only there.
            raise HTTPException(409, detail="live_bots_disabled")
        values = body.model_dump(exclude={"password"})
        if body.strategy == "composite":
            signal_spec = _composite_signal_spec(run)
            values["params"] = {"zscore_bars": signal_spec.zscore_bars}
            values["signal_spec"] = signal_spec.model_dump(mode="json")
        elif body.strategy == "rotation":
            values["rotation_spec"] = body.rotation.model_dump(mode="json")
            del values["rotation"]
            values["params"] = _rotation_params(run, body.rotation)
            provenance = _rotation_research_provenance(run, values["params"])
            values["state"] = {
                **({"research_provenance": provenance} if provenance else {}),
                "budget_semantics": "order_notional_total_budget",
                "evidence_class": "operational_observation",
            }
        bot_id = uuid4()
        baseline_open = await _baseline_open(connection, body.symbol, body.interval, now)
        result = await connection.execute(insert(paper_bots).values(
            id=bot_id, username=username, **values, status="running",
            position_qty=Decimal("0"), capital_usdt=values["order_notional_usdt"],
            last_candle_open_ts=baseline_open,
            created_at=now, updated_at=now,
        ).returning(paper_bots.c.id))
        created_id = result.scalar_one()
        await _audit_bot_intervention(
            connection, username, "paper.bot.create", None,
            {
                **values,
                "id": created_id,
                "status": "running",
                "last_candle_open_ts": baseline_open,
            },
        )
        return (await _bot_models(connection, username, bot_id=created_id))[0]


async def set_bot_status(engine, username, bot_id, status, redis=None, password=None, research_run_id=None):
    now = datetime.now(timezone.utc)
    async with engine.begin() as connection:
        bot = (await connection.execute(select(paper_bots).where(
            paper_bots.c.id == bot_id, paper_bots.c.username == username,
        ).with_for_update())).mappings().first()
        if bot is None:
            raise HTTPException(404, detail="Not found")
        research_link = None
        if status == "running":
            if research_run_id is not None:
                research_request = {
                    "research_run_id": research_run_id,
                    "symbol": bot["symbol"],
                    "interval": bot["interval"],
                    "strategy": bot["strategy"],
                    "risk_pct": bot["risk_pct"],
                    "params": bot["params"],
                    "rotation": bot["rotation_spec"],
                }
                run = await _check_research(connection, username, research_request)
                if bot["strategy"] == "composite" and (
                    _composite_signal_spec(run).model_dump(mode="json") != bot["signal_spec"]
                ):
                    raise HTTPException(409, detail="research_mismatch")
                research_link = research_run_id
            elif bot["venue"] in ("exchange", "live"):
                if bot["research_run_id"] is None:
                    raise HTTPException(409, detail="research_required")
                run = await _check_research(connection, username, bot)
            else:
                run = None
            if bot["venue"] in ("exchange", "live"):
                reason = research_approval(run, now)
                if reason:
                    raise HTTPException(409, detail=reason)
            if bot["venue"] == "live":
                await live._confirm_password(connection, redis, username, password)
            halted = await connection.scalar(
                select(paper_risk_settings.c.halted)
                .where(paper_risk_settings.c.username == username)
                .with_for_update()
            )
            if halted:
                raise HTTPException(409, detail="risk_halted")
        status_changed = bot["status"] != status
        research_changed = research_link is not None and research_link != bot["research_run_id"]
        values = {"status": status, "updated_at": now}
        if research_link is not None:
            values["research_run_id"] = research_link
            if bot["strategy"] == "rotation":
                values["params"] = _rotation_params(run, RotationRequest.model_validate(bot["rotation_spec"]))
                provenance = _rotation_research_provenance(run, values["params"])
                values["state"] = {
                    **bot["state"],
                    **({"research_provenance": provenance} if provenance else {}),
                    "budget_semantics": "order_notional_total_budget",
                    "evidence_class": "operational_observation",
                }
        if status == "running":
            values["last_candle_open_ts"] = await _baseline_open(
                connection, bot["symbol"], bot["interval"], now,
            )
        if status_changed or status == "running":
            await connection.execute(update(paper_bots).where(paper_bots.c.id == bot_id).values(values))
        hedge_settled = False
        if status == "stopped" and bot["strategy"] == "rotation":
            # Design §4.3: a stopped bot must not leave an orphan short
            # behind. The close settles at the current price; without any
            # price it stays open in state and resumes on restart.
            hedge_settled = _hedge_is_open(_hedge_state(bot)) and await _settle_open_hedge(
                connection, bot, now, "bot_stopped",
            )
        # Decisions made before a stop or restart must not trade afterwards.
        cancelled = await connection.execute(update(paper_bot_intents).where(
            paper_bot_intents.c.bot_id == bot_id, paper_bot_intents.c.status == "pending",
            # An intent whose exchange order is already out stays pending until its outcome is booked.
            paper_bot_intents.c.id.not_in(select(live_orders.c.id).where(live_orders.c.bot_id == bot_id)),
        ).values(
            status="cancelled",
            detail="bot_stopped" if status == "stopped" else "bot_restarted",
            executed_at=now,
        ))
        cancelled_intents = cancelled.rowcount or 0
        effect_detail = {}
        if cancelled_intents:
            effect_detail["cancelled_intents"] = cancelled_intents
        if hedge_settled:
            effect_detail["hedge_settled"] = True
        restart_intervention = (
            status == "running" and bot["status"] == "running" and not research_changed
        )
        repeat_stop_effective = status == "stopped" and not status_changed and bool(effect_detail)
        if status_changed or restart_intervention or repeat_stop_effective:
            after = (await connection.execute(select(paper_bots).where(
                paper_bots.c.id == bot_id,
            ))).mappings().one()
            action = "paper.bot.start" if status == "running" else "paper.bot.stop"
            await _audit_bot_intervention(connection, username, action, bot, after, **effect_detail)
        if research_changed:
            after = (await connection.execute(select(paper_bots).where(
                paper_bots.c.id == bot_id,
            ))).mappings().one()
            await _audit_bot_intervention(
                connection, username, "paper.bot.relink", bot, after, **effect_detail,
            )
        return (await _bot_models(connection, username, bot_id=bot_id))[0]


async def _holds_position(bot, adapter) -> bool:
    """Whether the exchange account still holds a sellable lot of a real-money bot's coin."""
    if adapter is None or exchange.mode() != "live":
        return True
    try:
        base = (await adapter.balances()).get(market.base_asset(bot["symbol"]))
        minimum = (await adapter.filters(bot["symbol"])).min_quantity
    except (exchange.ExchangeError, exchange.ExchangeUnavailable):
        return True
    return base is not None and base["free"] + base["locked"] >= max(minimum, Decimal("0")) and (
        base["free"] + base["locked"] > 0
    )


async def remove_bot(engine, username, bot_id, adapter=None):
    now = datetime.now(timezone.utc)
    async with engine.begin() as connection:
        bot = (await connection.execute(select(paper_bots).where(
            paper_bots.c.id == bot_id, paper_bots.c.username == username,
        ).with_for_update())).mappings().first()
        if bot is None:
            raise HTTPException(404, detail="Not found")
        if bot["status"] == "running":
            raise HTTPException(409, detail="bot_running")
        if bot["strategy"] == "rotation" and _hedge_is_open(_hedge_state(bot)):
            # Deleting the row would strand the locked margin in the paper
            # account. Settle the short first; without any price the bot
            # cannot be deleted until it can be closed.
            if not await _settle_open_hedge(connection, bot, now, "bot_deleted"):
                raise HTTPException(409, detail="hedge_open")
        if bot["venue"] == "live" and Decimal(bot["position_qty"]) > 0 and await _holds_position(bot, adapter):
            # Its position counts toward the real-money ceiling until the bot sells it,
            # or until the account no longer holds the coin (sold by hand).
            raise HTTPException(409, detail="bot_position_open")
        await _audit_bot_intervention(connection, username, "paper.bot.delete", bot, None)
        await connection.execute(delete(paper_bots).where(paper_bots.c.id == bot_id))


async def list_events(engine, username, bot_id, limit):
    async with engine.connect() as connection:
        exists = await connection.scalar(select(paper_bots.c.id).where(
            paper_bots.c.id == bot_id, paper_bots.c.username == username,
        ))
        if exists is None:
            raise HTTPException(404, detail="Not found")
        rows = (await connection.execute(select(paper_bot_events).where(
            paper_bot_events.c.bot_id == bot_id,
        ).order_by(paper_bot_events.c.created_at.desc()).limit(limit))).mappings().all()
        return PaperBotEventList(events=[dict(row) for row in rows])
