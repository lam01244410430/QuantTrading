from datetime import datetime, timedelta, timezone
from decimal import Decimal, localcontext
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import insert, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from quanttrading.constants import DEFAULT_FEE_RATE
from quanttrading.engine import ACCOUNTING

from .database import candles, paper_balances, paper_trade_orders
from .market import EXCHANGE, MARKET, QUOTE_ASSET, base_asset
from .schemas import (
    PaperAccount,
    PaperBalance,
    PaperOrderRequest,
    PaperTradeOrder,
    PaperTradeOrderList,
)

STARTING_USDT = Decimal("10000")
FEE_RATE = Decimal(DEFAULT_FEE_RATE)
MIN_NOTIONAL_USDT = Decimal("5")
QUANTUM = Decimal("0.00000001")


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
    for field in ("quantity", "limit_price", "stop_price", "reserved", "fill_price", "fee"):
        if data[field] is not None:
            data[field] = _text(Decimal(data[field]))
    return PaperTradeOrder.model_validate(data)


async def create_order(engine, username: str, body: PaperOrderRequest) -> PaperTradeOrder:
    base = base_asset(body.symbol)
    quantity = _quantize(Decimal(body.quantity))
    limit_price = _quantize(Decimal(body.limit_price)) if body.limit_price is not None else None
    stop_price = _quantize(Decimal(body.stop_price)) if body.stop_price is not None else None
    now = datetime.now(timezone.utc)
    async with engine.begin() as connection:
        fill_price = None
        if body.type == "MARKET":
            fill_price = await _required_price(connection, body.symbol, now)
            price = fill_price
        else:
            price = limit_price
            if price is None:
                raise HTTPException(422, detail="invalid_order")
        with localcontext(ACCOUNTING):
            notional = quantity * price
        if notional < MIN_NOTIONAL_USDT:
            raise HTTPException(422, detail="min_notional")
        with localcontext(ACCOUNTING):
            notional = _quantize(notional)

        await _ensure_balances(connection, username, {base})
        balances = await _lock_balances(connection, username)
        usdt = balances[QUOTE_ASSET]
        coin = balances[base]
        order_id = uuid4()
        reserved = Decimal("0")
        fee = None
        filled_at = None
        status = "open"
        if body.type == "MARKET":
            with localcontext(ACCOUNTING):
                fee = _quantize(notional * FEE_RATE)
                total = _quantize(notional + fee)
            if body.side == "BUY":
                if usdt["free"] < total:
                    raise HTTPException(409, detail="insufficient_balance")
                await _set_balance(
                    connection,
                    username,
                    QUOTE_ASSET,
                    usdt["free"] - total,
                    usdt["locked"],
                )
                await _set_balance(
                    connection,
                    username,
                    base,
                    coin["free"] + quantity,
                    coin["locked"],
                )
            else:
                if coin["free"] < quantity:
                    raise HTTPException(409, detail="insufficient_balance")
                await _set_balance(
                    connection,
                    username,
                    base,
                    coin["free"] - quantity,
                    coin["locked"],
                )
                await _set_balance(
                    connection,
                    username,
                    QUOTE_ASSET,
                    usdt["free"] + notional - fee,
                    usdt["locked"],
                )
            status = "filled"
            filled_at = now
        elif body.side == "BUY":
            with localcontext(ACCOUNTING):
                reserved_fee = _quantize(notional * FEE_RATE)
                reserved = _quantize(notional + reserved_fee)
            if usdt["free"] < reserved:
                raise HTTPException(409, detail="insufficient_balance")
            await _set_balance(
                connection,
                username,
                QUOTE_ASSET,
                usdt["free"] - reserved,
                usdt["locked"] + reserved,
            )
        else:
            reserved = quantity
            if coin["free"] < quantity:
                raise HTTPException(409, detail="insufficient_balance")
            await _set_balance(
                connection,
                username,
                base,
                coin["free"] - quantity,
                coin["locked"] + quantity,
            )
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
                status=status,
                created_at=now,
                updated_at=now,
                fill_price=fill_price,
                fee=fee,
                filled_at=filled_at,
            )
            .returning(*paper_trade_orders.c)
        )
        order = result.mappings().one()
    return _order_model(order)


async def get_account(engine, username: str) -> PaperAccount:
    async with engine.begin() as connection:
        await _ensure_balances(connection, username, set())
        result = await connection.execute(
            select(paper_balances)
            .where(paper_balances.c.username == username)
            .order_by(paper_balances.c.asset)
        )
        balances = {row["asset"]: dict(row) for row in result.mappings()}
        equity = Decimal("0")
        for asset, balance in balances.items():
            holding = Decimal(balance["free"]) + Decimal(balance["locked"])
            if asset == QUOTE_ASSET:
                equity += holding
                continue
            if holding == 0:
                continue
            row = await _latest_candle(connection, f"{asset}{QUOTE_ASSET}")
            if row is not None:
                with localcontext(ACCOUNTING):
                    equity += holding * Decimal(row.close)
        equity = _quantize(equity)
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
    limit: int = 50,
) -> PaperTradeOrderList:
    async with engine.begin() as connection:
        await _ensure_balances(connection, username, set())
        query = select(paper_trade_orders).where(paper_trade_orders.c.username == username)
        if status is not None:
            query = query.where(paper_trade_orders.c.status == status)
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
        if order["status"] != "open":
            raise HTTPException(409, detail="order_not_open")
        base = base_asset(order["symbol"])
        await _ensure_balances(connection, username, {base})
        balances = await _lock_balances(connection, username)
        if order["side"] == "BUY":
            reserved = Decimal(order["reserved"])
            usdt = balances[QUOTE_ASSET]
            await _set_balance(
                connection,
                username,
                QUOTE_ASSET,
                usdt["free"] + reserved,
                usdt["locked"] - reserved,
            )
        else:
            quantity = Decimal(order["quantity"])
            coin = balances[base]
            await _set_balance(
                connection,
                username,
                base,
                coin["free"] + quantity,
                coin["locked"] - quantity,
            )
        result = await connection.execute(
            update(paper_trade_orders)
            .where(paper_trade_orders.c.id == order_id, paper_trade_orders.c.username == username)
            .values(status="cancelled", reserved=Decimal("0"), updated_at=now)
            .returning(*paper_trade_orders.c)
        )
        cancelled = result.mappings().one()
    return _order_model(cancelled)


async def match_limit_orders(engine) -> int:
    now = datetime.now(timezone.utc)
    matched = 0
    price_cache = {}
    async with engine.begin() as connection:
        result = await connection.execute(
            select(paper_trade_orders)
            .where(
                paper_trade_orders.c.status == "open",
                paper_trade_orders.c.type.in_(("LIMIT", "STOP_LIMIT")),
            )
            .order_by(paper_trade_orders.c.created_at, paper_trade_orders.c.id)
            .with_for_update(skip_locked=True)
        )
        orders = result.mappings().all()
        for order in orders:
            symbol = order["symbol"]
            if symbol not in price_cache:
                price_cache[symbol] = await _latest_candle(connection, symbol)
            candle = price_cache[symbol]
            if candle is None or candle.open_ts < now - timedelta(minutes=5) or candle.close <= 0:
                continue
            market_price = Decimal(candle.close)
            if order["type"] == "STOP_LIMIT" and order["triggered_at"] is None:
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
            limit_price = Decimal(order["limit_price"])
            if order["side"] == "BUY" and market_price > limit_price:
                continue
            if order["side"] == "SELL" and market_price < limit_price:
                continue
            base = base_asset(symbol)
            await _ensure_balances(connection, order["username"], {base})
            balances = await _lock_balances(connection, order["username"])
            quantity = Decimal(order["quantity"])
            with localcontext(ACCOUNTING):
                notional = _quantize(quantity * limit_price)
                fee = _quantize(notional * FEE_RATE)
                total = _quantize(notional + fee)
            if order["side"] == "BUY":
                reserved = Decimal(order["reserved"])
                refund = _quantize(reserved - total)
                usdt = balances[QUOTE_ASSET]
                coin = balances[base]
                if usdt["locked"] < reserved or refund < 0:
                    continue
                await _set_balance(
                    connection,
                    order["username"],
                    QUOTE_ASSET,
                    usdt["free"] + refund,
                    usdt["locked"] - reserved,
                )
                await _set_balance(
                    connection,
                    order["username"],
                    base,
                    coin["free"] + quantity,
                    coin["locked"],
                )
            else:
                coin = balances[base]
                usdt = balances[QUOTE_ASSET]
                if coin["locked"] < quantity:
                    continue
                await _set_balance(
                    connection,
                    order["username"],
                    base,
                    coin["free"],
                    coin["locked"] - quantity,
                )
                await _set_balance(
                    connection,
                    order["username"],
                    QUOTE_ASSET,
                    usdt["free"] + notional - fee,
                    usdt["locked"],
                )
            await connection.execute(
                update(paper_trade_orders)
                .where(paper_trade_orders.c.id == order["id"])
                .values(
                    status="filled",
                    reserved=Decimal("0"),
                    fill_price=limit_price,
                    fee=fee,
                    filled_at=now,
                    updated_at=now,
                )
            )
            matched += 1
    return matched
