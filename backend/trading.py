from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from decimal import ROUND_DOWN, Decimal, localcontext
from os import environ
from uuid import UUID, uuid4

import httpx
from fastapi import HTTPException
from redis.asyncio import Redis
from sqlalchemy import distinct, func, insert, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from quanttrading.constants import DEFAULT_FEE_RATE
from quanttrading.engine import ACCOUNTING
from quanttrading.execution import TAKER, FeeModel, Fill, SlippageModel, resting_fill, totals, walk_book

from .database import (
    audit_log, candles, paper_account_movements, paper_balances, paper_bots, paper_equity_snapshots,
    paper_risk_settings, paper_trade_fills, paper_trade_orders, trading_controls,
)
from .market import EXCHANGE, MARKET, QUOTE_ASSET, MarketDataUnavailable, base_asset, live_market_data
from .schemas import (
    MIN_ORDER_NOTIONAL_USDT,
    PaperAccount,
    PaperBalance,
    PaperOrderRequest,
    PaperRiskHaltStatus,
    PaperRiskSettingsUpdate,
    PaperRiskStatus,
    PaperTradeFill,
    PaperTradeFillList,
    PaperTradeOrder,
    PaperTradeOrderList,
)

STARTING_USDT = Decimal("10000")
FEES = FeeModel(
    Decimal(environ.get("QT_PAPER_MAKER_FEE_RATE", DEFAULT_FEE_RATE)),
    Decimal(environ.get("QT_PAPER_TAKER_FEE_RATE", DEFAULT_FEE_RATE)),
)
# BUY reservations cover the more expensive of the two fee rates.
FEE_RATE = max(FEES.maker_rate, FEES.taker_rate)
SLIPPAGE_BPS = Decimal(environ.get("QT_PAPER_SLIPPAGE_BPS", "0"))
SLIPPAGE = SlippageModel("fixed_bps", SLIPPAGE_BPS) if SLIPPAGE_BPS else SlippageModel()
# Virtual orders do not consume real liquidity, so one pass uses only a share of each level.
PARTICIPATION = Decimal(environ.get("QT_PAPER_DEPTH_PARTICIPATION", "0.25"))
EXECUTION_MODEL = "depth"
MIN_NOTIONAL_USDT = MIN_ORDER_NOTIONAL_USDT
QUANTUM = Decimal("0.00000001")
ACTIVE = ("open", "partially_filled")
ROUNDING_DUST = QUANTUM * 100


class Books:
    """Order-book snapshots for one request or matching pass.

    A snapshot comes from the public depth endpoint through the 2 s Redis cache,
    so it is never older than that TTL; when it cannot be read the book is None.
    """

    def __init__(self, redis=None, client=None, books=None):
        self.redis, self.client = redis, client
        self.cache = dict(books or {})

    async def get(self, symbol: str):
        if symbol not in self.cache:
            try:
                data = await live_market_data(self.client, self.redis, "depth", symbol)
                book = {
                    side: [(Decimal(price), Decimal(quantity)) for price, quantity in data[side]]
                    for side in ("bids", "asks")
                }
                # A one-sided or empty snapshot is not a usable book.
                self.cache[symbol] = book if book["bids"] and book["asks"] else None
            except (MarketDataUnavailable, ArithmeticError, KeyError, TypeError, ValueError):
                self.cache[symbol] = None
        return self.cache[symbol]


@asynccontextmanager
async def open_books(books=None):
    if books is not None:
        yield books
        return
    redis = Redis.from_url(environ["QT_REDIS_URL"])
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            yield Books(redis, client)
    finally:
        await redis.aclose()


def _taker_fills(side: str, quantity: Decimal, book, limit: Decimal | None = None) -> list[Fill]:
    with localcontext(ACCOUNTING):
        fills = walk_book(
            side, quantity, book["asks" if side == "BUY" else "bids"],
            limit=limit, participation=PARTICIPATION, quantum=QUANTUM,
        )
        slipped = []
        for fill in fills:
            price = SLIPPAGE.price(side, fill.price)
            if limit is not None:
                price = min(price, limit) if side == "BUY" else max(price, limit)
            slipped.append(Fill(_quantize(price), fill.quantity, TAKER))
        return slipped


def buy_quantity_for(notional: Decimal, book) -> Decimal:
    """Largest MARKET BUY quantity whose walk of the asks costs at most `notional` before fees."""
    with localcontext(ACCOUNTING):
        quantity, budget = Decimal("0"), notional
        for level in _taker_fills("BUY", Decimal("Infinity"), book):
            taken = min(level.quantity, budget / level.price)
            quantity += taken
            budget -= taken * level.price
            if taken < level.quantity:
                break
        return quantity.quantize(QUANTUM, rounding=ROUND_DOWN)


def _maker_fills(side: str, quantity: Decimal, book, limit: Decimal) -> list[Fill]:
    with localcontext(ACCOUNTING):
        return resting_fill(
            side, quantity, limit, book["asks" if side == "BUY" else "bids"],
            participation=PARTICIPATION, quantum=QUANTUM,
        )


def _quantize(value: Decimal) -> Decimal:
    with localcontext(ACCOUNTING):
        return value.quantize(QUANTUM)


def _text(value: Decimal) -> str:
    return format(value, "f")


async def _ensure_balances(connection, username: str, assets: set[str]) -> None:
    for asset in sorted(assets | {QUOTE_ASSET}):
        statement = pg_insert(paper_balances).values(
            username=username,
            asset=asset,
            free=STARTING_USDT if asset == QUOTE_ASSET else Decimal("0"),
            locked=Decimal("0"),
        ).on_conflict_do_nothing(index_elements=[paper_balances.c.username, paper_balances.c.asset])
        await connection.execute(statement)


async def _ensure_risk_settings(connection, username: str) -> None:
    await connection.execute(
        pg_insert(paper_risk_settings).values(username=username)
        .on_conflict_do_nothing(index_elements=[paper_risk_settings.c.username])
    )


async def _read_balances(connection, username: str) -> dict[str, dict]:
    rows = await connection.execute(
        select(paper_balances).where(paper_balances.c.username == username).order_by(paper_balances.c.asset)
    )
    return {row["asset"]: dict(row) for row in rows.mappings()}


async def _account_balances(connection, username: str) -> dict[str, dict]:
    await _ensure_balances(connection, username, set())
    return await _read_balances(connection, username)


async def _equity_usdt(connection, balances: dict[str, dict]) -> Decimal:
    equity = Decimal("0")
    for asset, balance in balances.items():
        holding = Decimal(balance["free"]) + Decimal(balance["locked"])
        if asset == QUOTE_ASSET:
            equity += holding
        elif holding:
            row = await _latest_candle(connection, f"{asset}{QUOTE_ASSET}")
            if row is not None:
                with localcontext(ACCOUNTING):
                    equity += holding * Decimal(row.close)
    return _quantize(equity)


async def _risk_equity_usdt(connection, balances: dict[str, dict], now: datetime) -> tuple[Decimal, tuple[str, ...]]:
    """Equity used by increase-exposure risk gates, plus positive holdings without a fresh usable mark."""
    equity = Decimal("0")
    missing = []
    fresh_cutoff = now - timedelta(minutes=5)
    for asset, balance in balances.items():
        holding = Decimal(balance["free"]) + Decimal(balance["locked"])
        if asset == QUOTE_ASSET:
            equity += holding
        elif holding:
            row = await _latest_candle(connection, f"{asset}{QUOTE_ASSET}")
            if row is not None and row.close > 0 and row.open_ts >= fresh_cutoff:
                with localcontext(ACCOUNTING):
                    equity += holding * Decimal(row.close)
            else:
                missing.append(asset)
    return _quantize(equity), tuple(sorted(missing))


def _state_open_hedge_margin(state) -> Decimal | None:
    """Open hedge margin in one bot state, or None when that state is unsafe to assess."""
    if not isinstance(state, dict):
        return Decimal("0")
    hedge = state.get("hedge")
    if not isinstance(hedge, dict):
        return Decimal("0")
    try:
        quantity = Decimal(str(hedge.get("qty", "0")))
        if hedge.get("status") != "open":
            return None if quantity > 0 else Decimal("0")
        if quantity <= 0:
            return None
        margin = Decimal(str(hedge.get("margin", hedge.get("notional"))))
    except (ArithmeticError, TypeError, ValueError):
        return None
    return margin if margin > 0 else None


async def _open_hedge_margin(connection, username: str) -> Decimal | None:
    """Total open paper hedge margin for one owner; None means fail closed."""
    rows = (await connection.execute(
        select(paper_bots.c.state).where(
            paper_bots.c.username == username,
            paper_bots.c.strategy == "rotation",
        )
    )).scalars().all()
    total = Decimal("0")
    for state in rows:
        margin = _state_open_hedge_margin(state)
        if margin is None:
            return None
        total += margin
    return total


async def ensure_day_snapshot(connection, username: str, now: datetime) -> Decimal:
    day = now.astimezone(timezone.utc).date()
    result = await connection.execute(
        select(paper_equity_snapshots.c.equity_usdt).where(
            paper_equity_snapshots.c.username == username,
            paper_equity_snapshots.c.day == day,
        )
    )
    existing = result.scalar_one_or_none()
    if existing is not None:
        return Decimal(existing)
    balances = await _account_balances(connection, username)
    equity = await _equity_usdt(connection, balances)
    await connection.execute(
        pg_insert(paper_equity_snapshots).values(
            username=username, day=day, equity_usdt=equity,
        ).on_conflict_do_nothing(
            index_elements=[paper_equity_snapshots.c.username, paper_equity_snapshots.c.day],
        )
    )
    result = await connection.execute(
        select(paper_equity_snapshots.c.equity_usdt).where(
            paper_equity_snapshots.c.username == username,
            paper_equity_snapshots.c.day == day,
        )
    )
    return Decimal(result.scalar_one())


async def snapshot_day_equity(engine, now: datetime | None = None) -> None:
    snapshot_time = now or datetime.now(timezone.utc)
    async with engine.begin() as connection:
        usernames = (await connection.execute(
            select(distinct(paper_balances.c.username))
        )).scalars().all()
        for username in usernames:
            await ensure_day_snapshot(connection, username, snapshot_time)


async def _risk_status(connection, username: str, now: datetime) -> PaperRiskStatus:
    await _ensure_risk_settings(connection, username)
    settings = (await connection.execute(
        select(paper_risk_settings).where(paper_risk_settings.c.username == username)
    )).mappings().one()
    balances = await _account_balances(connection, username)
    equity = await _equity_usdt(connection, balances)
    hedge_margin = await _open_hedge_margin(connection, username)
    hedge_margin_pct = (
        None if hedge_margin is None or equity <= 0
        else hedge_margin / equity * Decimal("100")
    )
    day_start = await ensure_day_snapshot(connection, username, now)
    daily_pnl = _quantize(equity - day_start)
    loss_used = max(Decimal("0"), day_start - equity)
    remaining = _quantize(max(Decimal("0"), Decimal(settings["daily_loss_limit_usdt"]) - loss_used))
    return PaperRiskStatus(
        max_order_notional_usdt=_text(Decimal(settings["max_order_notional_usdt"])),
        max_position_pct=_text(Decimal(settings["max_position_pct"])),
        daily_loss_limit_usdt=_text(Decimal(settings["daily_loss_limit_usdt"])),
        max_hedge_margin_pct=_text(Decimal(settings["max_hedge_margin_pct"])),
        hedge_margin_usdt=None if hedge_margin is None else _text(_quantize(hedge_margin)),
        hedge_margin_pct=None if hedge_margin_pct is None else _text(_quantize(hedge_margin_pct)),
        halted=settings["halted"], halted_at=settings["halted_at"],
        day_start_equity_usdt=_text(day_start), equity_usdt=_text(equity),
        daily_pnl_usdt=_text(daily_pnl), daily_loss_remaining_usdt=_text(remaining),
    )


async def get_risk_status(engine, username: str) -> PaperRiskStatus:
    async with engine.begin() as connection:
        return await _risk_status(connection, username, datetime.now(timezone.utc))


async def update_risk_settings(
    engine, username: str, body: PaperRiskSettingsUpdate,
) -> PaperRiskStatus:
    now = datetime.now(timezone.utc)
    async with engine.begin() as connection:
        await _ensure_risk_settings(connection, username)
        before = (await connection.execute(
            select(paper_risk_settings).where(
                paper_risk_settings.c.username == username,
            ).with_for_update()
        )).mappings().one()
        values = {
            "max_order_notional_usdt": Decimal(body.max_order_notional_usdt),
            "max_position_pct": Decimal(body.max_position_pct),
            "daily_loss_limit_usdt": Decimal(body.daily_loss_limit_usdt),
            "max_hedge_margin_pct": Decimal(body.max_hedge_margin_pct),
        }
        before_values = {field: Decimal(before[field]) for field in values}
        changed = [field for field, after in values.items() if after != before_values[field]]
        if changed:
            await connection.execute(
                update(paper_risk_settings).where(paper_risk_settings.c.username == username).values(
                    **values,
                    updated_at=now,
                )
            )
            await connection.execute(insert(audit_log).values(
                username=username,
                action="paper.risk.update",
                detail={
                    "operator_reason": "operator paper risk settings update",
                    "before": {field: _text(before_values[field]) for field in changed},
                    "after": {field: _text(values[field]) for field in changed},
                    "evidence_window": "split",
                },
            ))
        return await _risk_status(connection, username, now)


async def _lock_balances(connection, username: str) -> dict[str, dict]:
    result = await connection.execute(
        select(paper_balances)
        .where(paper_balances.c.username == username)
        .order_by(paper_balances.c.asset)
        .with_for_update()
    )
    return {row["asset"]: dict(row) for row in result.mappings()}


async def _set_balance(connection, username: str, asset: str, free: Decimal, locked: Decimal) -> None:
    await connection.execute(
        update(paper_balances)
        .where(paper_balances.c.username == username, paper_balances.c.asset == asset)
        .values(free=_quantize(free), locked=_quantize(locked))
    )


async def _latest_candle(connection, symbol: str):
    result = await connection.execute(
        select(candles.c.close, candles.c.open_ts)
        .where(
            candles.c.exchange == EXCHANGE,
            candles.c.market == MARKET,
            candles.c.symbol == symbol,
            candles.c.timeframe == "1m",
        )
        .order_by(candles.c.open_ts.desc())
        .limit(1)
    )
    return result.first()


async def _required_price(connection, symbol: str, now: datetime) -> Decimal:
    row = await _latest_candle(connection, symbol)
    if (
        row is None
        or row.open_ts < now - timedelta(minutes=5)
        or row.close <= 0
    ):
        raise HTTPException(503, detail="price_unavailable")
    return Decimal(row.close)


def _order_model(row) -> PaperTradeOrder:
    data = dict(row)
    data.pop("username", None)
    for field in ("quantity", "limit_price", "stop_price", "reserved", "filled_quantity", "fill_price", "fee"):
        if data[field] is not None:
            data[field] = _text(Decimal(data[field]))
    return PaperTradeOrder.model_validate(data)


def _order_intervention_detail(order, operator_reason: str) -> dict:
    detail = {
        "order_id": str(order["id"]),
        "bot_id": str(order["bot_id"]) if order["bot_id"] is not None else None,
        "target_bot_order": order["bot_id"] is not None,
        "symbol": order["symbol"],
        "side": order["side"],
        "type": order["type"],
        "quantity": _text(Decimal(order["quantity"])),
        "operator_reason": operator_reason,
        "evidence_window": "split_or_invalidate_per_ADR039",
    }
    for field in ("limit_price", "stop_price"):
        if order[field] is not None:
            detail[field] = _text(Decimal(order[field]))
    return detail


async def _move(connection, username: str, balances, asset: str, free: Decimal, locked: Decimal) -> None:
    balance = balances[asset]
    balance["free"] = Decimal(balance["free"]) + free
    balance["locked"] = Decimal(balance["locked"]) + locked
    await _set_balance(connection, username, asset, balance["free"], balance["locked"])


async def _journal_movement(
    connection, *, event_key: str, username: str, bot_id, order_id, occurred_at: datetime,
    kind: str, free_delta: Decimal, locked_delta: Decimal, fee_usdt: Decimal, detail: dict,
) -> None:
    """Append one paper-account movement row in the caller's transaction.

    Observe-only: the journal records a balance move that already happened
    under the balance lock, so per-owner row order matches accounting order
    and a rollback leaves no row. The unique event_key makes a replayed
    settlement fail loudly instead of double-journaling. free_delta and
    locked_delta are the USDT cash deltas actually applied.
    """
    await connection.execute(insert(paper_account_movements).values(
        event_key=event_key,
        username=username,
        bot_id=bot_id,
        order_id=order_id,
        occurred_at=occurred_at,
        kind=kind,
        free_delta=free_delta,
        locked_delta=locked_delta,
        fee_usdt=fee_usdt,
        detail={"schema_version": 1, **detail},
    ))


async def _apply_fills(connection, order, fills: list[Fill], balances, now: datetime):
    """Settle `fills` on `order` and return the updated row, or None when the reservation cannot cover them."""
    username, base = order["username"], base_asset(order["symbol"])
    resting = order["type"] != "MARKET"
    with localcontext(ACCOUNTING):
        quantity, notional, _ = totals(fills, FEES)
        fees = [_quantize(fill.quantity * fill.price * FEES.rate(fill.liquidity)) for fill in fills]
        notional, fee = _quantize(notional), sum(fees, Decimal("0"))
        total = notional + fee
        filled_before = Decimal(order["filled_quantity"])
        remaining = Decimal(order["quantity"]) - filled_before
        filled = filled_before + quantity
        reserved = Decimal(order["reserved"])
        done = quantity >= remaining
        # USDT cash deltas for the movement journal, filled in per branch
        # below with exactly the amounts passed to _move.
        usdt_free_delta = usdt_locked_delta = Decimal("0")
        base_free_delta = base_locked_delta = Decimal("0")
        if order["side"] == "BUY":
            if resting:
                release = reserved if done else (reserved * quantity / remaining).quantize(
                    QUANTUM, rounding=ROUND_DOWN)
                if release < total:
                    release = total
                shortfall = release - reserved
                if Decimal("0") < shortfall <= ROUNDING_DUST:
                    # Fees are rounded per fill, so their sum can pass the reservation by a
                    # few quanta; waive that dust instead of leaving the order unfillable.
                    largest = max(range(len(fees)), key=fees.__getitem__)
                    if fees[largest] >= shortfall:
                        fees[largest] -= shortfall
                        fee, total, release = fee - shortfall, total - shortfall, reserved
                if release > reserved or balances[QUOTE_ASSET]["locked"] < release:
                    return None
                reserved -= release
                usdt_free_delta, usdt_locked_delta = release - total, -release
                await _move(connection, username, balances, QUOTE_ASSET, release - total, -release)
            else:
                if balances[QUOTE_ASSET]["free"] < total:
                    raise HTTPException(409, detail="insufficient_balance")
                usdt_free_delta = -total
                await _move(connection, username, balances, QUOTE_ASSET, -total, Decimal("0"))
            base_free_delta = quantity
            await _move(connection, username, balances, base, quantity, Decimal("0"))
        else:
            if resting:
                if balances[base]["locked"] < quantity:
                    return None
                reserved = remaining - quantity
                base_locked_delta = -quantity
                await _move(connection, username, balances, base, Decimal("0"), -quantity)
            else:
                if balances[base]["free"] < quantity:
                    raise HTTPException(409, detail="insufficient_balance")
                base_free_delta = -quantity
                await _move(connection, username, balances, base, -quantity, Decimal("0"))
            usdt_free_delta = notional - fee
            await _move(connection, username, balances, QUOTE_ASSET, notional - fee, Decimal("0"))
        average = _quantize(
            (Decimal(order["fill_price"] or 0) * filled_before + notional) / filled
        )
        total_fee = Decimal(order["fee"] or 0) + fee
    seq = await connection.scalar(
        select(func.coalesce(func.max(paper_trade_fills.c.seq), 0))
        .where(paper_trade_fills.c.order_id == order["id"])
    )
    await connection.execute(insert(paper_trade_fills), [
        {
            "order_id": order["id"], "seq": seq + index, "price": fill.price,
            "quantity": fill.quantity, "fee": fill_fee, "liquidity": fill.liquidity, "filled_at": now,
        }
        for index, (fill, fill_fee) in enumerate(zip(fills, fees), 1)
    ])
    await _journal_movement(
        connection,
        event_key=f"spot:{order['id']}:{seq + 1}-{seq + len(fills)}",
        username=username,
        bot_id=order["bot_id"],
        order_id=order["id"],
        occurred_at=now,
        kind="spot_settlement",
        free_delta=usdt_free_delta,
        locked_delta=usdt_locked_delta,
        fee_usdt=fee,
        detail={
            "symbol": order["symbol"], "side": order["side"], "type": order["type"],
            "base_asset": base, "quantity": _text(quantity), "notional": _text(notional),
            "first_fill_seq": seq + 1, "last_fill_seq": seq + len(fills),
            "base_free_delta": _text(base_free_delta),
            "base_locked_delta": _text(base_locked_delta),
        },
    )
    return (await connection.execute(
        update(paper_trade_orders)
        .where(paper_trade_orders.c.id == order["id"])
        .values(
            status="filled" if done else "partially_filled",
            filled_quantity=filled,
            reserved=reserved if resting and not done else Decimal("0"),
            fill_price=average,
            fee=total_fee,
            filled_at=now if done else None,
            updated_at=now,
        )
        .returning(*paper_trade_orders.c)
    )).mappings().one()


async def _place_order(
    connection, username: str, body: PaperOrderRequest, now: datetime, *, bot_id=None, books: Books,
):
    book = await books.get(body.symbol)
    base = base_asset(body.symbol)
    quantity = _quantize(Decimal(body.quantity))
    limit_price = _quantize(Decimal(body.limit_price)) if body.limit_price is not None else None
    stop_price = _quantize(Decimal(body.stop_price)) if body.stop_price is not None else None
    # Take the kill-switch row before balance/order locks, the same order used by
    # matching, so concurrent transactions cannot wait on each other in a cycle.
    if await connection.scalar(
        select(trading_controls.c.global_halt).where(trading_controls.c.id == 1).with_for_update()
    ):
        raise HTTPException(409, detail="global_halt")
    await _ensure_balances(connection, username, {base})
    balances = await _lock_balances(connection, username)
    await _ensure_risk_settings(connection, username)
    settings = (await connection.execute(
        select(paper_risk_settings).where(
            paper_risk_settings.c.username == username,
        ).with_for_update()
    )).mappings().one()
    if settings["halted"]:
        raise HTTPException(409, detail="risk_halted")
    fill_price = None
    fills: list[Fill] = []
    if body.type == "MARKET":
        if book is None:
            raise HTTPException(503, detail="depth_unavailable")
        fills = _taker_fills(body.side, quantity, book)
        with localcontext(ACCOUNTING):
            walked, notional, _ = totals(fills)
            if walked < quantity:
                raise HTTPException(409, detail="insufficient_liquidity")
            fill_price = _quantize(notional / walked)
            notional = _quantize(notional)
    else:
        if limit_price is None:
            raise HTTPException(422, detail="invalid_order")
        with localcontext(ACCOUNTING):
            notional = _quantize(quantity * limit_price)
        if body.type == "LIMIT" and book is not None:
            fills = _taker_fills(body.side, quantity, book, limit_price)
    usdt = balances[QUOTE_ASSET]
    coin = balances[base]
    buy_reservation = Decimal("0")
    if body.side == "BUY":
        if notional > Decimal(settings["max_order_notional_usdt"]):
            raise HTTPException(409, detail="risk_order_notional")
        current_equity, missing_price_assets = await _risk_equity_usdt(connection, balances, now)
        if missing_price_assets:
            raise HTTPException(503, detail="price_unavailable")
        start_equity = await ensure_day_snapshot(connection, username, now)
        if start_equity - current_equity >= Decimal(settings["daily_loss_limit_usdt"]):
            raise HTTPException(409, detail="risk_daily_loss")
        if current_equity <= 0:
            raise HTTPException(409, detail="risk_position_limit")
        with localcontext(ACCOUNTING):
            buy_reservation = _quantize(notional * (Decimal("1") + FEE_RATE))
        if usdt["free"] < buy_reservation:
            raise HTTPException(409, detail="insufficient_balance")
        coin = balances[base]
        holding = Decimal(coin["free"]) + Decimal(coin["locked"])
        holding_value = Decimal("0")
        if holding:
            current_price = fill_price or await _required_price(connection, body.symbol, now)
            with localcontext(ACCOUNTING):
                holding_value = holding * current_price
        open_buys = (await connection.execute(
            select(
                (paper_trade_orders.c.quantity - paper_trade_orders.c.filled_quantity).label("quantity"),
                paper_trade_orders.c.limit_price,
            ).where(
                paper_trade_orders.c.username == username,
                paper_trade_orders.c.symbol == body.symbol,
                paper_trade_orders.c.side == "BUY",
                paper_trade_orders.c.type.in_(("LIMIT", "STOP_LIMIT")),
                paper_trade_orders.c.status.in_(ACTIVE),
            )
        )).mappings().all()
        open_buy_value = sum(
            (Decimal(order["quantity"]) * Decimal(order["limit_price"]) for order in open_buys),
            Decimal("0"),
        )
        fee = buy_reservation - notional
        position_equity = current_equity - fee
        if position_equity <= 0:
            raise HTTPException(409, detail="risk_position_limit")
        with localcontext(ACCOUNTING):
            position_pct = (holding_value + open_buy_value + notional) / position_equity * Decimal("100")
        if position_pct > Decimal(settings["max_position_pct"]):
            raise HTTPException(409, detail="risk_position_limit")
    if notional < MIN_NOTIONAL_USDT:
        raise HTTPException(422, detail="min_notional")
    order_id = uuid4()
    reserved = Decimal("0")
    if body.type == "MARKET":
        if body.side == "BUY":
            with localcontext(ACCOUNTING):
                if usdt["free"] < _quantize(notional * (Decimal("1") + FEES.taker_rate)):
                    raise HTTPException(409, detail="insufficient_balance")
        elif coin["free"] < quantity:
            raise HTTPException(409, detail="insufficient_balance")
    elif body.side == "BUY":
        reserved = buy_reservation
        if usdt["free"] < reserved:
            raise HTTPException(409, detail="insufficient_balance")
        await _move(connection, username, balances, QUOTE_ASSET, -reserved, reserved)
    else:
        reserved = quantity
        if coin["free"] < quantity:
            raise HTTPException(409, detail="insufficient_balance")
        await _move(connection, username, balances, base, -quantity, quantity)
    result = await connection.execute(
        insert(paper_trade_orders)
        .values(
            id=order_id,
            username=username,
            symbol=body.symbol,
            side=body.side,
            type=body.type,
            quantity=quantity,
            limit_price=limit_price,
            stop_price=stop_price,
            triggered_at=None,
            reserved=reserved,
            status="open",
            created_at=now,
            updated_at=now,
            bot_id=bot_id,
        )
        .returning(*paper_trade_orders.c)
    )
    order = result.mappings().one()
    if fills:
        order = await _apply_fills(connection, order, fills, balances, now) or order
    if bot_id is None:
        detail = _order_intervention_detail(order, "operator submitted manual paper order")
        detail["before_status"] = None
        detail["after_status"] = order["status"]
        detail["filled_quantity"] = _text(Decimal(order["filled_quantity"]))
        await connection.execute(insert(audit_log).values(
            username=username,
            action="paper.order.create",
            detail=detail,
        ))
    return order


async def create_order(engine, username: str, body: PaperOrderRequest, books: Books | None = None) -> PaperTradeOrder:
    now = datetime.now(timezone.utc)
    async with open_books(books) as books:
        await books.get(body.symbol)
        async with engine.begin() as connection:
            return _order_model(await _place_order(connection, username, body, now, books=books))


async def list_fills(engine, username: str, order_id: UUID) -> PaperTradeFillList:
    async with engine.begin() as connection:
        owned = await connection.scalar(select(paper_trade_orders.c.id).where(
            paper_trade_orders.c.username == username, paper_trade_orders.c.id == order_id,
        ))
        if owned is None:
            raise HTTPException(404, detail="Paper order not found")
        rows = (await connection.execute(
            select(paper_trade_fills).where(paper_trade_fills.c.order_id == order_id)
            .order_by(paper_trade_fills.c.seq)
        )).mappings().all()
    return PaperTradeFillList(fills=[
        PaperTradeFill(
            seq=row["seq"], liquidity=row["liquidity"], filled_at=row["filled_at"],
            **{field: _text(Decimal(row[field])) for field in ("price", "quantity", "fee")},
        )
        for row in rows
    ])


async def get_account(engine, username: str) -> PaperAccount:
    async with engine.begin() as connection:
        balances = await _account_balances(connection, username)
        equity = await _equity_usdt(connection, balances)
        pnl = _quantize(equity - STARTING_USDT)
        response = PaperAccount(
            balances=[
                PaperBalance(
                    asset=asset,
                    free=_text(_quantize(Decimal(balance["free"]))),
                    locked=_text(_quantize(Decimal(balance["locked"]))),
                )
                for asset, balance in balances.items()
            ],
            equity_usdt=_text(equity),
            starting_usdt=_text(STARTING_USDT),
            pnl_usdt=_text(pnl),
        )
    return response


async def list_orders(
    engine,
    username: str,
    *,
    status: str | None = None,
    symbol: str | None = None,
    limit: int = 50,
) -> PaperTradeOrderList:
    async with engine.begin() as connection:
        await _ensure_balances(connection, username, set())
        query = select(paper_trade_orders).where(paper_trade_orders.c.username == username)
        if symbol is not None:
            query = query.where(paper_trade_orders.c.symbol == symbol)
        if status is not None:
            # "open" lists every working order, including partially filled ones.
            query = query.where(
                paper_trade_orders.c.status.in_(ACTIVE) if status == "open"
                else paper_trade_orders.c.status == status
            )
        result = await connection.execute(
            query.order_by(paper_trade_orders.c.created_at.desc(), paper_trade_orders.c.id.desc()).limit(limit)
        )
        return PaperTradeOrderList(orders=[_order_model(row) for row in result.mappings()])


async def cancel_order(engine, username: str, order_id: UUID) -> PaperTradeOrder:
    now = datetime.now(timezone.utc)
    async with engine.begin() as connection:
        await _ensure_balances(connection, username, set())
        result = await connection.execute(
            select(paper_trade_orders)
            .where(paper_trade_orders.c.username == username, paper_trade_orders.c.id == order_id)
            .with_for_update()
        )
        order = result.mappings().one_or_none()
        if order is None:
            raise HTTPException(404, detail="Paper order not found")
        if order["status"] not in ACTIVE:
            raise HTTPException(409, detail="order_not_open")
        base = base_asset(order["symbol"])
        await _ensure_balances(connection, username, {base})
        balances = await _lock_balances(connection, username)
        await _release_order_reservation(connection, username, order, balances)
        result = await connection.execute(
            update(paper_trade_orders)
            .where(paper_trade_orders.c.id == order_id, paper_trade_orders.c.username == username)
            .values(status="cancelled", reserved=Decimal("0"), updated_at=now)
            .returning(*paper_trade_orders.c)
        )
        cancelled = result.mappings().one()
        detail = _order_intervention_detail(order, "operator cancelled paper order")
        detail["before_status"] = order["status"]
        detail["after_status"] = "cancelled"
        await connection.execute(insert(audit_log).values(
            username=username,
            action="paper.order.cancel",
            detail=detail,
        ))
    return _order_model(cancelled)


async def _release_order_reservation(connection, username: str, order, balances) -> None:
    base = base_asset(order["symbol"])
    asset = QUOTE_ASSET if order["side"] == "BUY" else base
    amount = Decimal(order["reserved"])
    balance = balances[asset]
    await _set_balance(
        connection, username, asset,
        Decimal(balance["free"]) + amount,
        Decimal(balance["locked"]) - amount,
    )
    balance["free"] = Decimal(balance["free"]) + amount
    balance["locked"] = Decimal(balance["locked"]) - amount


async def halt_paper_trading(engine, username: str) -> PaperRiskHaltStatus:
    now = datetime.now(timezone.utc)
    async with engine.begin() as connection:
        await connection.execute(
            select(paper_bots.c.id)
            .where(paper_bots.c.username == username)
            .order_by(paper_bots.c.id)
            .with_for_update()
        )
        pending = (await connection.execute(
            select(paper_trade_orders).where(
                paper_trade_orders.c.username == username,
                paper_trade_orders.c.status.in_(ACTIVE),
            ).order_by(paper_trade_orders.c.created_at, paper_trade_orders.c.id).with_for_update()
        )).mappings().all()
        await _ensure_balances(connection, username, {base_asset(order["symbol"]) for order in pending})
        balances = await _lock_balances(connection, username)
        await _ensure_risk_settings(connection, username)
        halted_before = await connection.scalar(
            select(paper_risk_settings.c.halted)
            .where(paper_risk_settings.c.username == username)
            .with_for_update()
        )
        if not halted_before:
            await connection.execute(
                update(paper_risk_settings).where(paper_risk_settings.c.username == username).values(
                    halted=True, halted_at=now, updated_at=now,
                )
            )
        stopped_result = await connection.execute(
            update(paper_bots).where(
                paper_bots.c.username == username,
                paper_bots.c.status != "stopped",
            ).values(
                status="stopped", updated_at=now,
            ).returning(paper_bots.c.id)
        )
        stopped_bot_ids = sorted(str(bot_id) for bot_id in stopped_result.scalars().all())
        orders = (await connection.execute(
            select(paper_trade_orders).where(
                paper_trade_orders.c.username == username,
                paper_trade_orders.c.status.in_(ACTIVE),
            ).order_by(paper_trade_orders.c.created_at, paper_trade_orders.c.id).with_for_update()
        )).mappings().all()
        for order in orders:
            await _release_order_reservation(connection, username, order, balances)
            await connection.execute(
                update(paper_trade_orders).where(paper_trade_orders.c.id == order["id"]).values(
                    status="cancelled", reserved=Decimal("0"), updated_at=now,
                )
            )
        if not halted_before or orders or stopped_bot_ids:
            await connection.execute(insert(audit_log).values(
                username=username,
                action="paper.halt",
                detail={
                    "before_halted": halted_before,
                    "after_halted": True,
                    "cancelled_orders": len(orders),
                    "stopped_bots": len(stopped_bot_ids),
                    "stopped_bot_ids": stopped_bot_ids,
                    "operator_reason": "operator requested halt",
                    "evidence_window": "split_or_invalidate_per_ADR039",
                },
            ))
        status = await _risk_status(connection, username, now)
        return PaperRiskHaltStatus(**status.model_dump(), cancelled_orders=len(orders))


async def resume_paper_trading(engine, username: str) -> PaperRiskStatus:
    now = datetime.now(timezone.utc)
    async with engine.begin() as connection:
        await _ensure_risk_settings(connection, username)
        halted_before = await connection.scalar(
            select(paper_risk_settings.c.halted)
            .where(paper_risk_settings.c.username == username)
            .with_for_update()
        )
        if halted_before:
            await connection.execute(
                update(paper_risk_settings).where(paper_risk_settings.c.username == username).values(
                    halted=False, halted_at=None, updated_at=now,
                )
            )
            await connection.execute(insert(audit_log).values(
                username=username,
                action="paper.resume",
                detail={
                    "before_halted": True,
                    "after_halted": False,
                    "operator_reason": "operator requested resume",
                    "evidence_window": "split_or_invalidate_per_ADR039",
                },
            ))
        return await _risk_status(connection, username, now)


async def match_limit_orders(engine, books: Books | None = None) -> int:
    async with open_books(books) as books:
        async with engine.connect() as connection:
            symbols = (await connection.execute(
                select(distinct(paper_trade_orders.c.symbol)).where(
                    paper_trade_orders.c.status.in_(ACTIVE),
                    paper_trade_orders.c.type.in_(("LIMIT", "STOP_LIMIT")),
                )
            )).scalars().all()
        for symbol in symbols:
            await books.get(symbol)
        return await _match_limit_orders(engine, books)


async def _match_limit_orders(engine, books: Books) -> int:
    now = datetime.now(timezone.utc)
    matched = 0
    price_cache = {}
    async with engine.begin() as connection:
        # Same serialization for fills: a halt committed first must not race into
        # this pass merely because its UPDATE was still in flight when the pass began.
        if await connection.scalar(
            select(trading_controls.c.global_halt).where(trading_controls.c.id == 1).with_for_update()
        ):
            return 0
        result = await connection.execute(
            select(paper_trade_orders)
            .where(
                paper_trade_orders.c.status.in_(ACTIVE),
                paper_trade_orders.c.type.in_(("LIMIT", "STOP_LIMIT")),
            )
            .order_by(paper_trade_orders.c.created_at, paper_trade_orders.c.id)
            .with_for_update(skip_locked=True)
        )
        orders = result.mappings().all()
        usernames = {order["username"] for order in orders}
        halted = set()
        daily_loss_breached = set()
        if usernames:
            for username in usernames:
                await _ensure_risk_settings(connection, username)
            risk_settings = {
                row["username"]: row
                for row in (await connection.execute(
                    select(paper_risk_settings).where(paper_risk_settings.c.username.in_(usernames))
                )).mappings().all()
            }
            halted = {
                username for username, settings in risk_settings.items()
                if settings["halted"]
            }
            for username in usernames:
                balances = await _account_balances(connection, username)
                current_equity, missing_price_assets = await _risk_equity_usdt(connection, balances, now)
                if missing_price_assets:
                    # A buy fill cannot know whether the daily-loss gate is breached.
                    daily_loss_breached.add(username)
                    continue
                start_equity = await ensure_day_snapshot(connection, username, now)
                if start_equity - current_equity >= Decimal(
                    risk_settings[username]["daily_loss_limit_usdt"]
                ):
                    daily_loss_breached.add(username)
        for order in orders:
            if order["username"] in halted:
                continue
            symbol = order["symbol"]
            arrived = False
            if order["type"] == "STOP_LIMIT" and order["triggered_at"] is None:
                # Stop triggers keep using the latest 1m price.
                if symbol not in price_cache:
                    price_cache[symbol] = await _latest_candle(connection, symbol)
                candle = price_cache[symbol]
                if candle is None or candle.open_ts < now - timedelta(minutes=5) or candle.close <= 0:
                    continue
                market_price = Decimal(candle.close)
                stop_price = Decimal(order["stop_price"])
                triggered = (
                    market_price >= stop_price
                    if order["side"] == "BUY"
                    else market_price <= stop_price
                )
                if not triggered:
                    continue
                await connection.execute(
                    update(paper_trade_orders)
                    .where(paper_trade_orders.c.id == order["id"])
                    .values(triggered_at=now, updated_at=now)
                )
                arrived = True
            book = await books.get(symbol)
            if book is None:
                continue
            if order["side"] == "BUY" and order["username"] in daily_loss_breached:
                continue
            limit_price = Decimal(order["limit_price"])
            remaining = Decimal(order["quantity"]) - Decimal(order["filled_quantity"])
            # A just-triggered stop reaches the book as a new order (taker); an order
            # already resting fills at its own price as maker once the market trades through it.
            fills = (
                _taker_fills(order["side"], remaining, book, limit_price) if arrived
                else _maker_fills(order["side"], remaining, book, limit_price)
            )
            if not fills:
                continue
            await _ensure_balances(connection, order["username"], {base_asset(symbol)})
            balances = await _lock_balances(connection, order["username"])
            if await _apply_fills(connection, order, fills, balances, now) is not None:
                matched += 1
    return matched
