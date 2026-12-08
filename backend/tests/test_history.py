import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from os import environ

import httpx
import pytest
from pydantic import ValidationError
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import create_async_engine

from backend import history, market, worker
from backend.database import candles
from backend.schemas import RANGE_MAX_BARS, BacktestRequest

compose = pytest.mark.skipif(not environ.get("QT_TEST_API_URL"), reason="requires Compose database")
NOW = datetime(2001, 3, 1, tzinfo=timezone.utc)
HOUR = timedelta(hours=1)
LISTED = NOW - timedelta(hours=2600)


def request(**fields):
    return BacktestRequest.model_validate({"symbol": "BTCUSDT", "interval": "1h", "strategy": "sma_cross", **fields})


def test_date_range_needs_both_ends_and_a_bounded_number_of_bars():
    hour = 3600
    assert request(start_time=0, end_time=RANGE_MAX_BARS * hour).end_time == RANGE_MAX_BARS * hour
    assert request(start_time=1, end_time=RANGE_MAX_BARS * hour + 2)
    for fields, message in (
        ({"start_time": 0}, "both a start and an end"),
        ({"end_time": 10 * hour}, "both a start and an end"),
        ({"start_time": 5 * hour, "end_time": 5 * hour}, "at least two bars"),
        ({"start_time": 0, "end_time": (RANGE_MAX_BARS + 1) * hour}, "at most"),
        # Off-grid bounds: opens are counted, not elapsed intervals.
        ({"start_time": hour - 1, "end_time": RANGE_MAX_BARS * hour + hour + 1}, "at most"),
        ({"start_time": 1, "end_time": 2 * hour - 1}, "at least two bars"),
    ):
        with pytest.raises(ValidationError, match=message):
            request(**fields)
    with pytest.raises(ValidationError, match="SYNTH does not accept a date range"):
        BacktestRequest.model_validate({"symbol": "SYNTH", "start_time": 0, "end_time": 86400 * 5})


def test_walk_forward_limits_follow_the_date_range():
    search = {"train_bars": 900, "test_bars": 500, "grid": {"fast": [5], "slow": [25]}}
    with pytest.raises(ValidationError, match="at most 1000"):
        request(walk_forward=search)
    assert request(walk_forward=search, start_time=0, end_time=1400 * 3600).walk_forward.train_bars == 900
    with pytest.raises(ValidationError, match="fit in the date range"):
        request(walk_forward=search, start_time=0, end_time=1399 * 3600)
    # 9 sets on 300 train bars: 7 folds without a range, 97 folds on 10000 bars.
    wide = {"train_bars": 300, "test_bars": 100, "grid": {"fast": [5, 7, 10], "slow": [25, 40, 60]}}
    request(walk_forward=wide)
    with pytest.raises(ValidationError, match="too large"):
        request(walk_forward=wide, start_time=0, end_time=RANGE_MAX_BARS * 3600)


def bar(open_ts, close="10"):
    price = Decimal(close)
    return {
        "exchange": "binance", "market": "spot", "symbol": "LINKUSDT", "timeframe": "1h", "open_ts": open_ts,
        "open": price, "high": price, "low": price, "close": price, "volume": Decimal("1"),
        "is_closed": True, "signal": 0,
    }


def exchange(outage=()):
    """Klines for a series listed at LISTED, honouring startTime, endTime and limit."""
    seen = []

    def handle(http_request):
        query = http_request.url.params
        seen.append(dict(query))
        first = int(LISTED.timestamp() * 1000)
        last = int(NOW.timestamp() * 1000)
        low = max(int(query.get("startTime", first)), first)
        high = min(int(query.get("endTime", last)), last)
        low += -low % 3_600_000
        opens = [value for value in range(low, high + 1, 3_600_000) if value not in outage]
        opens = opens[:int(query["limit"])] if "startTime" in query else opens[-int(query["limit"]):]
        return httpx.Response(200, json=[
            [value, "10", "10", "10", "10", "1", value + 3_599_999, "0"] for value in opens
        ])

    return httpx.MockTransport(handle), seen


async def exercise_backfill(dsn, monkeypatch):
    monkeypatch.setattr(market, "SYMBOLS", ("LINKUSDT",))
    monkeypatch.setattr(history, "TARGET_DAYS", {"1h": 200})
    lost = NOW - 40 * HOUR
    transport, seen = exchange(outage={int(lost.timestamp() * 1000)})
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as connection:
            # Stored: the newest 10 bars, then a hole of 30 bars, then 5 older bars.
            await connection.execute(insert(candles), [
                bar(NOW - index * HOUR) for index in [*range(1, 11), *range(41, 46)]
            ])
        async with httpx.AsyncClient(transport=transport) as client:
            done = {("LINKUSDT", "funding")}
            assert await history.backfill(engine, client, done, pages=2, now=NOW) == 2
            async with engine.connect() as connection:
                partial = await history.coverage(connection, "LINKUSDT", "1h")
            assert partial["bars"] == 15 + 2000
            # A fresh process resumes from the table alone.
            done = {("LINKUSDT", "funding")}
            spent = await history.backfill(engine, client, done, pages=20, now=NOW)
            async with engine.connect() as connection:
                full = await history.coverage(connection, "LINKUSDT", "1h")
                holes = await history.gaps(connection, "LINKUSDT", "1h", LISTED)
                ranged = await history.coverage(connection, "LINKUSDT", "1h", NOW - 100 * HOUR, NOW)
            # Back to the listing bar; only the exchange's own missing bar is left.
            assert full == {
                "first_time": int(LISTED.timestamp()), "last_time": int((NOW - HOUR).timestamp()),
                "bars": 2599, "missing_bars": 1,
            }
            assert holes == [(lost - HOUR, lost + HOUR)]
            assert ranged["bars"] == 99 and ranged["missing_bars"] == 1
            assert ("LINKUSDT", "1h") in done and spent < 20
            # One more request learns the exchange has no bar for the hole; after that nothing is repeated.
            assert await history.backfill(engine, client, done, pages=20, now=NOW) == 1
            assert ("LINKUSDT", "1h", lost - HOUR) in done
            requests = len(seen)
            assert await history.backfill(engine, client, done, pages=20, now=NOW) == 0
            assert len(seen) == requests

            rows, covered = await load(engine, start_time=int((NOW - 100 * HOUR).timestamp()),
                                       end_time=int(NOW.timestamp()))
            assert len(rows) == 99 and covered.missing_bars == 1
            assert rows[0]["open_ts"] == NOW - 100 * HOUR and rows[-1]["open_ts"] == NOW - HOUR
            # Without a range: the newest stretch that has no hole.
            rows, covered = await load(engine)
            assert len(rows) == 39 and covered.missing_bars == 0
    finally:
        await engine.dispose()


async def load(engine, **fields):
    async with engine.connect() as connection:
        return await worker.load_bars(connection, request(symbol="LINKUSDT", **fields))


@compose
def test_backfill_resumes_repairs_holes_and_stops_at_the_listing(replay_database, monkeypatch):
    asyncio.run(exercise_backfill(replay_database, monkeypatch))
