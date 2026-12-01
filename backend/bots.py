from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_DOWN
import logging
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import func, select, update, delete
from sqlalchemy.dialects.postgresql import insert

from . import market, trading
from .database import candles, market_series_state, paper_balances, paper_bot_events, paper_bots, paper_risk_settings, paper_trade_orders
from .schemas import PaperBot, PaperBotCreate, PaperBotEventList, PaperOrderRequest
from .strategies import signal

INTERVALS = {"15m": timedelta(minutes=15), "1h": timedelta(hours=1),
             "4h": timedelta(hours=4), "1d": timedelta(days=1)}
logger = logging.getLogger(__name__)


def _floor8(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.00000001"), rounding=ROUND_DOWN)


async def _event(connection, bot_id, candle_ts, action, *, order_id=None, detail=None, now):
    await connection.execute(insert(paper_bot_events).values(
        id=uuid4(), bot_id=bot_id, candle_open_ts=candle_ts, action=action,
        order_id=order_id, detail=detail, created_at=now,
    ))


async def run_paper_bots(engine, now: datetime | None = None, books=None) -> int:
    async with trading.open_books(books) as books:
        return await _run_paper_bots(engine, now or datetime.now(timezone.utc), books)


async def _run_paper_bots(engine, now: datetime, books) -> int:
    async with engine.begin() as connection:
        bot_ids = (await connection.execute(
            select(paper_bots.c.id).where(paper_bots.c.status == "running")
            .with_for_update(skip_locked=True)
        )).scalars().all()

    orders_placed = 0
    for bot_id in bot_ids:
        try:
            async with engine.begin() as connection:
                bot = (await connection.execute(
                    select(paper_bots).where(
                        paper_bots.c.id == bot_id, paper_bots.c.status == "running",
                    ).with_for_update(skip_locked=True)
                )).mappings().first()
                if bot is None:
                    continue
                base = market.base_asset(bot["symbol"])
                base_balance = (await connection.execute(
                    select(paper_balances.c.free, paper_balances.c.locked).where(
                        paper_balances.c.username == bot["username"],
                        paper_balances.c.asset == base,
                    )
                )).mappings().first()
                held_quantity = (
                    Decimal(base_balance["free"]) + Decimal(base_balance["locked"])
                    if base_balance else Decimal("0")
                )
                free_quantity = Decimal(base_balance["free"]) if base_balance else Decimal("0")
                position_qty = min(
                    Decimal(bot["position_qty"]),
                    held_quantity,
                )
                if position_qty != Decimal(bot["position_qty"]):
                    await connection.execute(update(paper_bots).where(
                        paper_bots.c.id == bot_id,
                    ).values(position_qty=position_qty, updated_at=now))
                interval = INTERVALS[bot["interval"]]
                rows = (await connection.execute(
                    select(candles).where(
                        candles.c.exchange == market.EXCHANGE,
                        candles.c.market == market.MARKET,
                        candles.c.symbol == bot["symbol"],
                        candles.c.timeframe == bot["interval"],
                        candles.c.is_closed.is_(True),
                    ).order_by(candles.c.open_ts.desc()).limit(500)
                )).mappings().all()
                rows = list(reversed(rows))
                if not rows:
                    continue
                latest = rows[-1]
                if bot["last_candle_open_ts"] and latest["open_ts"] <= bot["last_candle_open_ts"]:
                    continue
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
                    continue
                if latest["open_ts"] + interval < now - interval * 2:
                    logger.warning(
                        "Skipping paper bot with stale candles bot_id=%s symbol=%s interval=%s latest_open_ts=%s",
                        bot_id, bot["symbol"], bot["interval"], latest["open_ts"],
                    )
                    continue
                await connection.execute(update(paper_bots).where(
                    paper_bots.c.id == bot_id,
                ).values(last_candle_open_ts=latest["open_ts"], updated_at=now))
                action = signal(
                    bot["strategy"], bot["params"], [Decimal(row["close"]) for row in rows],
                    position_qty > 0,
                )
                if action is None:
                    continue
                if action == "BUY":
                    try:
                        price = await trading._required_price(connection, bot["symbol"], now)
                        quantity = _floor8(Decimal(bot["order_notional_usdt"]) / price)
                    except HTTPException as error:
                        await _event(connection, bot_id, latest["open_ts"], "REJECTED",
                                     detail=str(error.detail)[:64], now=now)
                        continue
                else:
                    quantity = _floor8(min(position_qty, free_quantity))
                    if quantity <= 0:
                        await _event(
                            connection, bot_id, latest["open_ts"], "REJECTED",
                            detail="insufficient_balance", now=now,
                        )
                        continue
                body = PaperOrderRequest(
                    symbol=bot["symbol"], side=action, type="MARKET",
                    quantity=format(quantity, "f"),
                )
                try:
                    async with connection.begin_nested():
                        order = await trading._place_order(
                            connection, bot["username"], body, now, bot_id=bot_id, books=books,
                        )
                except HTTPException as error:
                    await _event(connection, bot_id, latest["open_ts"], "REJECTED",
                                 detail=str(error.detail)[:64], now=now)
                    continue
                if action == "BUY":
                    position = position_qty + quantity
                else:
                    position = max(Decimal("0"), position_qty - quantity)
                await connection.execute(update(paper_bots).where(
                    paper_bots.c.id == bot_id,
                ).values(position_qty=position, updated_at=now))
                await _event(connection, bot_id, latest["open_ts"], action,
                             order_id=order["id"], now=now)
                orders_placed += 1
        except Exception:
            logger.exception("Paper bot failed bot_id=%s", bot_id)
            continue
    return orders_placed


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
    query = select(
        paper_bots,
        func.count(paper_trade_orders.c.id).label("orders_count"),
    ).outerjoin(paper_trade_orders, paper_trade_orders.c.bot_id == paper_bots.c.id)
    query = query.where(paper_bots.c.username == username)
    if bot_id:
        query = query.where(paper_bots.c.id == bot_id)
    rows = (await connection.execute(query.group_by(paper_bots.c.id).order_by(
        paper_bots.c.created_at.desc(),
    ))).mappings().all()
    return [PaperBot.model_validate({
        **{key: (format(value, "f") if key in ("order_notional_usdt", "position_qty") else value)
           for key, value in row.items() if key != "orders_count"},
        "orders_count": row["orders_count"],
    }) for row in rows]


async def list_bots(engine, username):
    async with engine.connect() as connection:
        return await _bot_models(connection, username)


async def create_bot(engine, username, body: PaperBotCreate):
    now = datetime.now(timezone.utc)
    async with engine.begin() as connection:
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
        values = body.model_dump()
        result = await connection.execute(insert(paper_bots).values(
            id=uuid4(), username=username, **values, status="running",
            position_qty=Decimal("0"),
            last_candle_open_ts=await _baseline_open(
                connection, body.symbol, body.interval, now,
            ),
            created_at=now, updated_at=now,
        ).returning(paper_bots.c.id))
        return (await _bot_models(connection, username, bot_id=result.scalar_one()))[0]


async def set_bot_status(engine, username, bot_id, status):
    now = datetime.now(timezone.utc)
    async with engine.begin() as connection:
        bot = (await connection.execute(select(paper_bots).where(
            paper_bots.c.id == bot_id, paper_bots.c.username == username,
        ).with_for_update())).mappings().first()
        if bot is None:
            raise HTTPException(404, detail="Not found")
        if status == "running":
            halted = await connection.scalar(
                select(paper_risk_settings.c.halted)
                .where(paper_risk_settings.c.username == username)
                .with_for_update()
            )
            if halted:
                raise HTTPException(409, detail="risk_halted")
        await connection.execute(update(paper_bots).where(paper_bots.c.id == bot_id).values(
            status=status, updated_at=now,
            **({"last_candle_open_ts": await _baseline_open(
                connection, bot["symbol"], bot["interval"], now,
            )}
               if status == "running" else {}),
        ))
        return (await _bot_models(connection, username, bot_id=bot_id))[0]


async def remove_bot(engine, username, bot_id):
    async with engine.begin() as connection:
        bot = (await connection.execute(select(paper_bots).where(
            paper_bots.c.id == bot_id, paper_bots.c.username == username,
        ).with_for_update())).mappings().first()
        if bot is None:
            raise HTTPException(404, detail="Not found")
        if bot["status"] == "running":
            raise HTTPException(409, detail="bot_running")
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
