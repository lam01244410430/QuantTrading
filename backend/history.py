"""Deep candle history for research: paged REST backfill of older bars and holes.

Progress is read from the candles table, so an interrupted run resumes where it
stopped and repeating a page changes nothing.
"""
import logging
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

import httpx
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert

from . import market
from .candle_store import repair_taker_buy_volume, save_history
from .database import candles, funding_rates

logger = logging.getLogger(__name__)

STEPS = {
    "15m": timedelta(minutes=15), "1h": timedelta(hours=1),
    "4h": timedelta(hours=4), "1d": timedelta(days=1),
}
# Shortest series first, so every interval is usable early in a fresh backfill.
TARGET_DAYS = {"1d": 1825, "4h": 1095, "1h": 730, "15m": 365}
PAGE_BARS = 1000
PAGES_PER_TICK = 20
FUNDING_START = datetime(2019, 9, 1, tzinfo=timezone.utc)
FUNDING_GAP = timedelta(hours=8, minutes=1)
FUNDING_PAGE = 1000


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


async def repair_taker_page(engine, client, symbol, interval, target, done) -> int:
    """Repair one page of closed candles with missing taker volume."""
    key = (symbol, interval, "taker")
    if key in done:
        return 0
    async with engine.connect() as connection:
        oldest = await connection.scalar(select(func.min(candles.c.open_ts)).where(
            *_series(symbol, interval),
            candles.c.open_ts >= target,
            candles.c.is_closed.is_(True),
            candles.c.taker_buy_volume.is_(None),
        ))
    if oldest is None:
        return 0
    rows = await market.fetch_klines(
        client,
        symbol,
        interval,
        PAGE_BARS,
        start_ms=int(oldest.timestamp() * 1000),
    )
    parsed, _ = market.parse_klines(rows, symbol, interval)
    closed = [row for row in parsed if row["is_closed"]]
    async with engine.begin() as connection:
        repaired = await repair_taker_buy_volume(connection, closed)
    if not repaired:
        done.add(key)
    return 1


def _parse_funding(rows, symbol: str) -> list[dict]:
    if not isinstance(rows, list):
        raise ValueError("invalid funding response")
    parsed = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        try:
            timestamp = Decimal(str(row["fundingTime"]))
            rate = Decimal(str(row["fundingRate"]))
            if (
                not timestamp.is_finite()
                or timestamp < 0
                or timestamp != timestamp.to_integral_value()
                or not rate.is_finite()
            ):
                continue
            funding_time = datetime.fromtimestamp(int(timestamp) / 1000, timezone.utc)
        except (InvalidOperation, KeyError, OverflowError, OSError, TypeError, ValueError):
            continue
        parsed.append({"symbol": symbol, "funding_time": funding_time, "rate": rate})
    return sorted(parsed, key=lambda item: item["funding_time"])


async def funding_gaps(connection, symbol: str) -> list[tuple[datetime, datetime]]:
    """Consecutive funding prints more than eight hours and one minute apart."""
    previous = func.lag(funding_rates.c.funding_time).over(
        order_by=funding_rates.c.funding_time,
    ).label("previous")
    series = select(funding_rates.c.funding_time, previous).where(
        funding_rates.c.symbol == symbol,
    ).subquery()
    result = await connection.execute(
        select(series.c.previous, series.c.funding_time)
        .where(series.c.funding_time - series.c.previous > FUNDING_GAP)
        .order_by(series.c.funding_time)
    )
    return [(row.previous, row.funding_time) for row in result]


async def _save_funding(connection, rows) -> int:
    if not rows:
        return 0
    statement = insert(funding_rates).values(rows).on_conflict_do_nothing(
        index_elements=[funding_rates.c.symbol, funding_rates.c.funding_time],
    )
    result = await connection.execute(statement)
    return result.rowcount or 0


async def backfill_funding(engine, client: httpx.AsyncClient, done: set, *, pages=PAGES_PER_TICK) -> int:
    """Repair funding holes and extend each symbol forward within the page budget."""
    spent = 0
    for symbol in market.SYMBOLS:
        series_key = (symbol, "funding")
        if spent >= pages:
            return spent
        if series_key in done:
            continue
        try:
            async with engine.connect() as connection:
                holes = await funding_gaps(connection, symbol)
            for before, after in holes:
                if spent >= pages:
                    return spent
                gap_key = (symbol, "funding", before)
                if gap_key in done:
                    continue
                start_ms = int(before.timestamp() * 1000) + 1
                end_ms = int(after.timestamp() * 1000) - 1
                spent += 1
                response = await market.fetch_funding(
                    client, symbol, start_ms, end_ms=end_ms, limit=FUNDING_PAGE,
                )
                parsed = _parse_funding(response, symbol)
                if not parsed:
                    done.add(gap_key)
                    continue
                async with engine.begin() as connection:
                    await _save_funding(connection, parsed)

            while spent < pages and series_key not in done:
                async with engine.connect() as connection:
                    last = await connection.scalar(select(func.max(funding_rates.c.funding_time)).where(
                        funding_rates.c.symbol == symbol,
                    ))
                start_ms = (
                    int(last.timestamp() * 1000) + 1
                    if last is not None
                    else int(FUNDING_START.timestamp() * 1000)
                )
                spent += 1
                response = await market.fetch_funding(
                    client, symbol, start_ms, limit=FUNDING_PAGE,
                )
                parsed = _parse_funding(response, symbol)
                if not parsed:
                    if last is None and not response:
                        done.add(series_key)
                    break
                async with engine.begin() as connection:
                    await _save_funding(connection, parsed)
                async with engine.connect() as connection:
                    newest = await connection.scalar(select(func.max(funding_rates.c.funding_time)).where(
                        funding_rates.c.symbol == symbol,
                    ))
                if newest is None or (last is not None and newest <= last):
                    break
                if len(response) < FUNDING_PAGE:
                    break
        except Exception as error:
            logger.warning(
                "Funding backfill failed symbol=%s status=%s",
                symbol,
                market._failure_status(error),
            )
            if isinstance(error, httpx.HTTPStatusError) and error.response.status_code in (400, 404):
                done.add(series_key)
        if spent >= pages:
            return spent
    return spent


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
                if spent < pages:
                    spent += await repair_taker_page(
                        engine, client, symbol, interval, target, done,
                    )
            except Exception as error:
                logger.warning(
                    "History backfill failed symbol=%s interval=%s status=%s",
                    symbol, interval, market._failure_status(error),
                )
            if spent >= pages:
                return spent
    if spent < pages:
        spent += await backfill_funding(engine, client, done, pages=pages - spent)
    return spent
