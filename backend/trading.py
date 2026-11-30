from datetime import datetime, timedelta, timezone
from decimal import Decimal, localcontext
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import distinct, insert, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from quanttrading.constants import DEFAULT_FEE_RATE
from quanttrading.engine import ACCOUNTING

from .database import (
    candles, paper_balances, paper_equity_snapshots, paper_risk_settings, paper_trade_orders,
)
from .market import EXCHANGE, MARKET, QUOTE_ASSET, base_asset
from .schemas import (
    PaperAccount,
    PaperBalance,
    PaperOrderRequest,
    PaperRiskHaltStatus,
    PaperRiskSettingsUpdate,
    PaperRiskStatus,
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


async def _ensure_risk_settings(connection, username: str) -> None:
    await connection.execute(
        pg_insert(paper_risk_settings).values(username=username)
        .on_conflict_do_nothing(index_elements=[paper_risk_settings.c.username])
    )


async def _account_balances(connection, username: str) -> dict[str, dict]:
    await _ensure_balances(connection, username, set())
    rows = await connection.execute(
        select(paper_balances).where(paper_balances.c.username == username).order_by(paper_balances.c.asset)
    )
    return {row["asset"]: dict(row) for row in rows.mappings()}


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
    day_start = await ensure_day_snapshot(connection, username, now)
    daily_pnl = _quantize(equity - day_start)
    loss_used = max(Decimal("0"), day_start - equity)
    remaining = _quantize(max(Decimal("0"), Decimal(settings["daily_loss_limit_usdt"]) - loss_used))
    return PaperRiskStatus(
        max_order_notional_usdt=_text(Decimal(settings["max_order_notional_usdt"])),
        max_position_pct=_text(Decimal(settings["max_position_pct"])),
        daily_loss_limit_usdt=_text(Decimal(settings["daily_loss_limit_usdt"])),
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
        await connection.execute(
            update(paper_risk_settings).where(paper_risk_settings.c.username == username).values(
                max_order_notional_usdt=Decimal(body.max_order_notional_usdt),
                max_position_pct=Decimal(body.max_position_pct),
                daily_loss_limit_usdt=Decimal(body.daily_loss_limit_usdt),
                updated_at=now,
            )
        )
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
        if body.type == "MARKET":
            fill_price = await _required_price(connection, body.symbol, now)
            price = fill_price
        else:
            price = limit_price
            if price is None:
                raise HTTPException(422, detail="invalid_order")
        with localcontext(ACCOUNTING):
            notional = quantity * price
        with localcontext(ACCOUNTING):
            notional = _quantize(notional)
        usdt = balances[QUOTE_ASSET]
        coin = balances[base]
        buy_reservation = Decimal("0")
        if body.side == "BUY":
            if notional > Decimal(settings["max_order_notional_usdt"]):
                raise HTTPException(409, detail="risk_order_notional")
            current_equity = await _equity_usdt(connection, balances)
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
                select(paper_trade_orders.c.quantity, paper_trade_orders.c.limit_price).where(
                    paper_trade_orders.c.username == username,
                    paper_trade_orders.c.symbol == body.symbol,
                    paper_trade_orders.c.side == "BUY",
                    paper_trade_orders.c.type.in_(("LIMIT", "STOP_LIMIT")),
                    paper_trade_orders.c.status == "open",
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
            reserved = buy_reservation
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
        await _release_order_reservation(connection, username, order, balances)
        result = await connection.execute(
            update(paper_trade_orders)
            .where(paper_trade_orders.c.id == order_id, paper_trade_orders.c.username == username)
            .values(status="cancelled", reserved=Decimal("0"), updated_at=now)
            .returning(*paper_trade_orders.c)
        )
        cancelled = result.mappings().one()
    return _order_model(cancelled)


async def _release_order_reservation(connection, username: str, order, balances) -> None:
    base = base_asset(order["symbol"])
    asset = QUOTE_ASSET if order["side"] == "BUY" else base
    amount = Decimal(order["reserved"]) if order["side"] == "BUY" else Decimal(order["quantity"])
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
        pending = (await connection.execute(
            select(paper_trade_orders).where(
                paper_trade_orders.c.username == username,
                paper_trade_orders.c.status == "open",
            ).order_by(paper_trade_orders.c.created_at, paper_trade_orders.c.id).with_for_update()
        )).mappings().all()
        await _ensure_balances(connection, username, {base_asset(order["symbol"]) for order in pending})
        balances = await _lock_balances(connection, username)
        await _ensure_risk_settings(connection, username)
        await connection.execute(
            update(paper_risk_settings).where(paper_risk_settings.c.username == username).values(
                halted=True, halted_at=now, updated_at=now,
            )
        )
        orders = (await connection.execute(
            select(paper_trade_orders).where(
                paper_trade_orders.c.username == username,
                paper_trade_orders.c.status == "open",
            ).order_by(paper_trade_orders.c.created_at, paper_trade_orders.c.id).with_for_update()
        )).mappings().all()
        for order in orders:
            await _release_order_reservation(connection, username, order, balances)
            await connection.execute(
                update(paper_trade_orders).where(paper_trade_orders.c.id == order["id"]).values(
                    status="cancelled", reserved=Decimal("0"), updated_at=now,
                )
            )
        status = await _risk_status(connection, username, now)
        return PaperRiskHaltStatus(**status.model_dump(), cancelled_orders=len(orders))


async def resume_paper_trading(engine, username: str) -> PaperRiskStatus:
    now = datetime.now(timezone.utc)
    async with engine.begin() as connection:
        await _ensure_risk_settings(connection, username)
        await connection.execute(
            update(paper_risk_settings).where(paper_risk_settings.c.username == username).values(
                halted=False, halted_at=None, updated_at=now,
            )
        )
        return await _risk_status(connection, username, now)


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
                start_equity = await ensure_day_snapshot(connection, username, now)
                balances = await _account_balances(connection, username)
                current_equity = await _equity_usdt(connection, balances)
                if start_equity - current_equity >= Decimal(
                    risk_settings[username]["daily_loss_limit_usdt"]
                ):
                    daily_loss_breached.add(username)
        for order in orders:
            if order["username"] in halted:
                continue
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
            if order["side"] == "BUY" and order["username"] in daily_loss_breached:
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
