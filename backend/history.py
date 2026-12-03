"""Deep candle history for research: paged REST backfill of older bars and holes.

Progress is read from the candles table, so an interrupted run resumes where it
stopped and repeating a page changes nothing.
"""
import logging
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import func, select

from . import market
from .candle_store import save_history
from .database import candles

logger = logging.getLogger(__name__)

STEPS = {
    "15m": timedelta(minutes=15), "1h": timedelta(hours=1),
    "4h": timedelta(hours=4), "1d": timedelta(days=1),
}
# Shortest series first, so every interval is usable early in a fresh backfill.
TARGET_DAYS = {"1d": 1825, "4h": 1095, "1h": 730, "15m": 365}
PAGE_BARS = 1000
PAGES_PER_TICK = 20


def _series(symbol: str, interval: str):
    return (
        candles.c.exchange == market.EXCHANGE,
        candles.c.market == market.MARKET,
        candles.c.symbol == symbol,
        candles.c.timeframe == interval,
        candles.c.is_closed.is_(True),
    )


async def coverage(connection, symbol: str, interval: str, start=None, end=None) -> dict | None:
    """Closed bars stored for a series and how many are missing between the first and the last."""
    conditions = [*_series(symbol, interval)]
    if start is not None:
        conditions.append(candles.c.open_ts >= start)
    if end is not None:
        conditions.append(candles.c.open_ts < end)
    first, last, bars = (await connection.execute(
        select(func.min(candles.c.open_ts), func.max(candles.c.open_ts), func.count()).where(*conditions)
    )).one()
    if not bars:
        return None
    return {
        "first_time": int(first.timestamp()),
        "last_time": int(last.timestamp()),
        "bars": bars,
        "missing_bars": (last - first) // STEPS[interval] + 1 - bars,
    }


async def gaps(connection, symbol: str, interval: str, since: datetime) -> list[tuple[datetime, datetime]]:
    """(bar before, bar after) for every hole in the stored closed series since `since`."""
    previous = func.lag(candles.c.open_ts).over(order_by=candles.c.open_ts).label("previous")
    rows = select(candles.c.open_ts, previous).where(
        *_series(symbol, interval), candles.c.open_ts >= since,
    ).subquery()
    return [(row.previous, row.open_ts) for row in await connection.execute(
        select(rows.c.previous, rows.c.open_ts)
        .where(rows.c.open_ts - rows.c.previous > STEPS[interval])
        .order_by(rows.c.open_ts)
    )]


async def _page(engine, client, symbol, interval, *, start=None, end=None) -> int:
    """Store one page of closed bars inside [start, end]; the number stored."""
    rows = await market.fetch_klines(
        client, symbol, interval, PAGE_BARS,
        start_ms=int(start.timestamp() * 1000) if start else None,
        end_ms=int(end.timestamp() * 1000) if end else None,
    )
    parsed, _ = market.parse_klines(rows, symbol, interval)
    closed = [row for row in parsed if row["is_closed"]]
    async with engine.begin() as connection:
        await save_history(connection, closed)
    return len(closed)


async def backfill(engine, client: httpx.AsyncClient, done: set, *, pages=PAGES_PER_TICK, now=None) -> int:
    """Spend up to `pages` requests extending and repairing history; the number spent.

    `done` remembers, for this process, what the exchange has nothing more for:
    series that reach back to their listing and holes it cannot fill.
    """
    now = now or datetime.now(timezone.utc)
    spent = 0
    for interval, days in TARGET_DAYS.items():
        step, target = STEPS[interval], now - timedelta(days=days)
        for symbol in market.SYMBOLS:
            try:
                while spent < pages and (symbol, interval) not in done:
                    async with engine.connect() as connection:
                        oldest = await connection.scalar(
                            select(func.min(candles.c.open_ts)).where(*_series(symbol, interval)))
                    if oldest is None or oldest - step < target:
                        break
                    spent += 1
                    if not await _page(engine, client, symbol, interval, end=oldest - step):
                        done.add((symbol, interval))
                async with engine.connect() as connection:
                    holes = await gaps(connection, symbol, interval, target)
                for before, after in holes:
                    if spent >= pages:
                        return spent
                    if (symbol, interval, before) in done:
                        continue
                    spent += 1
                    if not await _page(
                        engine, client, symbol, interval, start=before + step, end=after - step,
                    ):
                        done.add((symbol, interval, before))
            except Exception as error:
                logger.warning(
                    "History backfill failed symbol=%s interval=%s status=%s",
                    symbol, interval, market._failure_status(error),
                )
            if spent >= pages:
                return spent
    return spent
