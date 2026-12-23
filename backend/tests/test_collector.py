import asyncio
import json
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from os import environ
from subprocess import run
from sys import executable
from uuid import uuid4

import httpx
import pytest
from arq import create_pool
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import create_async_engine

from backend import collector, paper, runs, streams
from backend.candle_store import save_candle
from backend.database import (
    candle_dead_letters, candle_outbox, candles, market_series_state, processed_candle_events,
)

compose = pytest.mark.skipif(not environ.get("QT_TEST_API_URL"), reason="requires Compose TimescaleDB and Redis")
START = datetime(2024, 1, 1, tzinfo=timezone.utc)
STEP = timedelta(minutes=15)


def rest_row(index, step=STEP):
    opened = int((START + index * step).timestamp() * 1000)
    return [opened, "100", "110", "90", str(100 + index), "5", opened + int(step.total_seconds() * 1000) - 1]


def message(index, closed, *, timeframe="15m", step=STEP, symbol="BTCUSDT", taker="2"):
    opened = int((START + index * step).timestamp() * 1000)
    kline = {
        "t": opened, "T": opened + int(step.total_seconds() * 1000) - 1, "s": symbol, "i": timeframe,
        "o": "100", "h": "110", "l": "90", "c": str(100 + index), "v": "5", "x": closed,
    }
    if taker is not None:
        kline["V"] = taker
    return json.dumps({"stream": f"{symbol.lower()}@kline_{timeframe}", "data": {"e": "kline", "s": symbol, "k": kline}})


def test_only_the_exchange_flag_closes_a_stream_bar():
    symbols, timeframes = ("BTCUSDT",), ("15m",)
    stale = collector.parse_kline(message(0, False), symbols, timeframes)
    assert stale["open_ts"] == START and stale["is_closed"] is False
    closed = collector.parse_kline(message(0, True), symbols, timeframes)
    assert closed["is_closed"] is True
    assert closed["taker_buy_volume"] == Decimal("2")
    assert collector.parse_kline(message(0, True, taker=None), symbols, timeframes)["taker_buy_volume"] is None
    assert collector.parse_kline(message(0, True, taker="6"), symbols, timeframes)["taker_buy_volume"] is None
    assert collector.parse_kline(message(0, True, symbol="FAKEUSDT"), symbols, timeframes) is None
    assert collector.parse_kline(message(0, True).replace("true", '"true"'), symbols, timeframes) is None
    assert collector.parse_kline('{"result":null,"id":1}', symbols, timeframes) is None
    assert collector.parse_kline("not json", symbols, timeframes) is None


def test_stream_url_multiplexes_every_series_on_one_socket():
    url = collector.stream_url(collector.Config())
    assert url.startswith("wss://data-stream.binance.vision/stream?streams=btcusdt@kline_1m/")
    assert url.count("@kline_") == 60


def test_percentiles_use_nearest_rank():
    assert streams.percentiles([]) == {"p50": None, "p95": None, "p99": None, "samples": 0}
    assert streams.percentiles(range(1, 101)) == {"p50": 50, "p95": 95, "p99": 99, "samples": 100}
    assert streams.percentiles([4.0]) == {"p50": 4.0, "p95": 4.0, "p99": 4.0, "samples": 1}


class Exchange:
    """REST klines keyed by timeframe; `missing` simulates a hole the exchange cannot fill."""

    def __init__(self):
        self.last = {"15m": 4, "1m": 4}
        self.missing = set()
        self.calls = []
        self.fail = False

    def handler(self, request):
        params = request.url.params
        timeframe, step = params["interval"], streams.STEPS[params["interval"]]
        self.calls.append(dict(params))
        if self.fail:
            return httpx.Response(503)
        first = 0
        if "startTime" in params:
            first = (int(params["startTime"]) // 1000 - int(START.timestamp())) // int(step.total_seconds())
        rows = [rest_row(index, step) for index in range(first, self.last[timeframe] + 1) if index not in self.missing]
        rows = rows[:int(params["limit"])] if "startTime" in params else rows[-int(params["limit"]):]
        return httpx.Response(200, json=rows)


async def no_sleep(_):
    await asyncio.sleep(0)


async def rows(engine, query):
    async with engine.connect() as connection:
        return (await connection.execute(query)).all()


async def outbox_bars(engine):
    return [int((row.open_ts - START) / STEP) for row in await rows(
        engine, select(candle_outbox.c.open_ts).where(candle_outbox.c.timeframe == "15m").order_by(candle_outbox.c.open_ts))]


async def state(engine, timeframe="15m"):
    row = (await rows(engine, select(market_series_state).where(market_series_state.c.timeframe == timeframe)))[0]
    return row.status, int((row.last_closed_open_ts - START) / streams.STEPS[timeframe])


async def exercise_collector(engine, redis):
    exchange = Exchange()
    config = collector.Config(symbols=("BTCUSDT",), timeframes=("1m", "15m"), open_bar_flush_ms=0)
    http = httpx.AsyncClient(transport=httpx.MockTransport(exchange.handler))
    sessions = []

    def connect(url):
        assert url.endswith("?streams=btcusdt@kline_1m/btcusdt@kline_15m")

        @asynccontextmanager
        async def opened():
            async def socket():
                for item in sessions.pop(0):
                    await service.wait_backfills()
                    if callable(item):
                        item()
                    else:
                        yield item
                await service.wait_backfills()
            yield socket()
        return opened()

    service = collector.Collector(engine, http, redis, config, connect=connect, sleep=no_sleep)
    service.stats = f"{service.stats}:test:{uuid4()}"
    minute = {"timeframe": "1m", "step": timedelta(minutes=1)}
    try:
        # Seeded history emits nothing. An old bar stays open until x=true, and a repeated close emits once.
        sessions.append([
            message(4, False), message(4, True), message(4, True), message(3, True),
            message(4, False, **minute), message(4, True, **minute),
        ])
        await service.run(max_sessions=1)
        assert "startTime" not in exchange.calls[0] and exchange.calls[0]["limit"] == "500"
        assert await outbox_bars(engine) == [4]
        assert await state(engine) == ("live", 4)
        assert await state(engine, "1m") == ("live", 4)
        closed = await rows(engine, select(candles.c.is_closed).where(candles.c.timeframe == "15m").order_by(candles.c.open_ts))
        assert [row.is_closed for row in closed] == [True] * 5
        assert not await rows(engine, select(candle_outbox.c.id).where(candle_outbox.c.timeframe == "1m"))

        # Open bars stay out of the websocket read path: `handle` only keeps the newest
        # mutable preview in memory, and the flusher persists it separately.
        await service.handle(message(5, False))
        series = service.series["BTCUSDT", "15m"]
        assert series.pending_open is not None
        assert not await rows(engine, select(candles.c.open_ts).where(
            candles.c.timeframe == "15m", candles.c.open_ts == START + 5 * STEP, candles.c.is_closed.is_(False)))
        assert await service.flush_open_bars() == 1
        assert series.pending_open is None
        assert len(await rows(engine, select(candles.c.open_ts).where(
            candles.c.timeframe == "15m", candles.c.open_ts == START + 5 * STEP, candles.c.is_closed.is_(False)))) == 1

        # Reconnect: bars 5-7 closed while offline are repaired over REST before bar 8 from the socket.
        exchange.last["15m"] = 8
        sessions.append([message(8, False), message(8, True)])
        await service.run(max_sessions=1)
        assert await outbox_bars(engine) == [4, 5, 6, 7, 8]
        assert int(await redis.hget(service.stats, "bars_repaired")) == 3
        assert int(await redis.hget(service.stats, "reconnects")) == 2

        # A skipped close inside one session pauses the series, repairs 9-10, then replays the buffered 11.
        def advance():
            exchange.last["15m"] = 11
        sessions.append([advance, message(11, True), message(12, False)])
        await service.run(max_sessions=1)
        assert await outbox_bars(engine) == list(range(4, 12))
        assert await state(engine) == ("live", 11)

        # A hole REST cannot fill leaves the series in `gap`: later bars are stored but never emitted.
        exchange.last["15m"], exchange.missing = 15, {13}
        sessions.append([message(15, True)])
        await service.run(max_sessions=1)
        assert await outbox_bars(engine) == list(range(4, 13))
        assert await state(engine) == ("gap", 12)
        stored = await rows(engine, select(func.max(candles.c.open_ts)).where(
            candles.c.timeframe == "15m", candles.c.is_closed.is_(True)))
        assert stored[0][0] == START + 14 * STEP
        health = await streams.stream_health(engine, redis)
        # The 1m cursor sits in 2024, so its `live` row is reported stale against the real clock.
        assert health["series"]["gap"] == 1 and health["series"]["stale"] == 1 and health["series"]["live"] == 0
        assert health["series"]["not_live"][0]["timeframe"] == "15m"

        # A retry that cannot reach REST keeps the series in `gap`, so orders and bots keep waiting.
        exchange.fail = True
        with pytest.raises(Exception):
            await service.backfill(service.series["BTCUSDT", "15m"])
        assert await state(engine) == ("gap", 12)
        exchange.fail = False

        assert await collector.accept_gaps(engine) == 1
        await service.load_state()
        assert service.series["BTCUSDT", "15m"].cursor == START + 14 * STEP
    finally:
        await redis.delete(service.stats)
        await http.aclose()


async def with_services(dsn, test):
    engine = create_async_engine(dsn)
    redis = await create_pool(runs.redis_settings())
    try:
        await test(engine, redis)
    finally:
        await redis.aclose()
        await engine.dispose()


@compose
def test_collector_closes_on_flag_backfills_and_flags_unrepaired_gaps(replay_database):
    asyncio.run(with_services(replay_database, exercise_collector))


@compose
def test_trim_keeps_pending_and_undelivered_entries():
    async def test():
        redis = await create_pool(runs.redis_settings())
        stream = f"qt:candles:test:{uuid4()}"
        try:
            for index in (1, 2, 3):
                await redis.xadd(stream, {"n": index}, id=f"{index}-0")
            assert await streams.trim_stream(redis, stream, 0) == 0
            await redis.xgroup_create(stream, "group", id="0-0")
            await redis.xreadgroup("group", "one", {stream: ">"}, count=2)
            await redis.xack(stream, "group", "1-0")
            # A missing active group would be recreated at 0-0, so every entry is still unread for it.
            assert await streams.trim_stream(redis, stream, 0, expected_groups=("group", "missing")) == 0
            assert len(await redis.xrange(stream)) == 3
            assert await streams.trim_stream(redis, stream, 0, expected_groups=("group",)) == 1
            assert [entry[0] for entry in await redis.xrange(stream)] == [b"2-0", b"3-0"]
            await redis.xack(stream, "group", "2-0")
            assert await streams.trim_stream(redis, stream, 0) == 0
            await redis.xreadgroup("group", "one", {stream: ">"}, count=2)
            await redis.xack(stream, "group", "3-0")
            assert await streams.trim_stream(redis, stream, 3600, now_ms=3_600_003) == 1
            assert [entry[0] for entry in await redis.xrange(stream)] == [b"3-0"]
        finally:
            await redis.delete(stream)
            await redis.aclose()

    asyncio.run(test())


async def exercise_delivery(engine, redis):
    source = ("binance", f"test-{uuid4().hex[:12]}")
    stream = paper.stream_for(*source)
    assert stream == f"qt:candles:binance:{source[1]}"
    now = datetime.now(timezone.utc)
    bar = {
        "exchange": source[0], "market": source[1], "symbol": "BTCUSDT", "timeframe": "15m",
        "open_ts": now - STEP - timedelta(seconds=2), "open": 1, "high": 2, "low": 1, "close": 2, "volume": 3,
        "is_closed": True, "signal": 0,
    }
    try:
        async with engine.begin() as connection:
            assert await save_candle(connection, bar) == 1
            assert await save_candle(connection, bar) == 0
        assert not await paper.relay_next(engine, redis, f"{paper.STREAM}:test:{uuid4()}")
        assert await streams.relay_pending(engine, redis, source) == 1
        assert await streams.relay_pending(engine, redis, source) == 0
        assert await redis.xlen(stream) == 1 and await redis.xlen(paper.STREAM + ":unused") == 0

        assert await streams.consume_monitor(engine, redis, "monitor", source) == 1
        assert await paper.consume(engine, redis, "other", stream, group="second", handler=streams.monitor) == 1
        assert await streams.consume_monitor(engine, redis, "monitor", source, reclaim_idle_ms=0) == 0
        assert await streams.consume_bots(engine, redis, "bots", source) == 1
        assert await streams.consume_bots(engine, redis, "bots", source, reclaim_idle_ms=0) == 0
        groups = await rows(engine, select(processed_candle_events.c.consumer_group).order_by(
            processed_candle_events.c.consumer_group))
        assert [row.consumer_group for row in groups] == [streams.MONITOR_GROUP, streams.BOTS_GROUP, "second"]

        health = await streams.stream_health(engine, redis, source, max_entries=0)
        lag = health["lag_seconds"]
        assert lag["relay"]["samples"] == lag["consumer"]["samples"] == lag["close_to_persisted"]["samples"] == 1
        assert 0 <= lag["relay"]["p99"] < 60 and 0 <= lag["consumer"]["p50"] < 60
        assert 1 <= lag["close_to_persisted"]["p95"] < 60
        assert health["outbox"] == {"unpublished": 0, "oldest_unpublished_age_seconds": None}
        assert health["redis"]["entries"] == 1 and health["redis"]["over_max_entries"] is True
        assert sorted((group["name"], group["pending"]) for group in health["redis"]["groups"]) == [
            (streams.MONITOR_GROUP, 0), (streams.BOTS_GROUP, 0), ("second", 0),
        ]
        assert health["dead_letters"] == 0 and health["collector"]["connected"] is False

        assert await streams.prune_outbox(engine, 30, source) == 0
        later = now + timedelta(days=31)
        assert await streams.prune_outbox(engine, 30, source, (streams.MONITOR_GROUP, "absent"), now=later) == 0
        assert await streams.prune_outbox(engine, 30, source, (streams.MONITOR_GROUP, "second"), now=later) == 1
        assert not await rows(engine, select(candle_outbox.c.id))
        assert len(await rows(engine, select(candles.c.symbol))) == 1
    finally:
        await redis.delete(stream)


@compose
def test_exchange_events_route_to_their_own_stream_with_per_group_dedupe(replay_database):
    asyncio.run(with_services(replay_database, exercise_delivery))


async def exercise_reconnect_backoff(engine, redis):
    sleeps = []

    async def remember(seconds):
        sleeps.append(seconds)

    def failing(_url):
        raise ConnectionError("boom")

    original = collector.random.uniform
    collector.random.uniform = lambda low, high: high
    service = collector.Collector(
        engine, None, redis,
        collector.Config(symbols=("BTCUSDT",), timeframes=("15m",), reconnect_stable_seconds=60),
        connect=failing, sleep=remember,
    )
    service.stats = f"{service.stats}:test:{uuid4()}"
    try:
        await service.run(max_sessions=6)
        assert sleeps == [1.0, 2.0, 4.0, 8.0, 16.0]
        assert int(await redis.hget(service.stats, "reconnects")) == 6

        sleeps.clear()
        stable = collector.Collector(
            engine, None, redis,
            collector.Config(symbols=("BTCUSDT",), timeframes=("15m",), reconnect_stable_seconds=0),
            connect=failing, sleep=remember,
        )
        stable.stats = service.stats
        await stable.run(max_sessions=3)
        assert sleeps == [1.0, 1.0]

        sleeps.clear()
        mixed = None
        calls = 0

        def sometimes_stable(_url):
            nonlocal calls
            calls += 1
            mixed.config.reconnect_stable_seconds = 0 if calls == 3 else 60
            raise ConnectionError("boom")

        mixed = collector.Collector(
            engine, None, redis,
            collector.Config(symbols=("BTCUSDT",), timeframes=("15m",), reconnect_stable_seconds=60),
            connect=sometimes_stable, sleep=remember,
        )
        mixed.stats = service.stats
        await mixed.run(max_sessions=6)
        assert sleeps == [1.0, 2.0, 1.0, 1.0, 2.0]
    finally:
        collector.random.uniform = original
        await redis.delete(service.stats)


@compose
def test_flapping_websocket_backoff_is_bounded_by_session_stability(replay_database):
    asyncio.run(with_services(replay_database, exercise_reconnect_backoff))


def backlog_bar(source, index, base):
    return {
        "exchange": source[0], "market": source[1], "symbol": "BTCUSDT", "timeframe": "15m",
        "open_ts": base + index * STEP, "open": 1, "high": 2, "low": 1, "close": 2, "volume": 3,
        "is_closed": True, "signal": 0,
    }


async def exercise_backlog_drain(engine, redis):
    source = ("binance", f"test-{uuid4().hex[:12]}")
    stream = paper.stream_for(*source)
    base = datetime.now(timezone.utc) - timedelta(days=2)
    try:
        async with engine.begin() as connection:
            for index in range(120):
                assert await save_candle(connection, backlog_bar(source, index, base)) == 1
        assert await streams.relay_pending(engine, redis, source) == 120
        assert await streams.relay_pending(engine, redis, source) == 0
        assert await redis.xlen(stream) == 120
        assert await streams.consume_monitor(engine, redis, "monitor", source, limit=120) == 120
        assert await streams.consume_monitor(engine, redis, "monitor", source, reclaim_idle_ms=0, limit=120) == 0
        processed = await rows(engine, select(func.count()).select_from(processed_candle_events).where(
            processed_candle_events.c.consumer_group == streams.MONITOR_GROUP))
        assert processed[0][0] == 120

        await redis.xadd(stream, {"type": paper.EVENT_TYPE, "event_id": "not-a-uuid"})
        outcomes = [
            await streams.consume_monitor(engine, redis, "monitor", source, reclaim_idle_ms=0, limit=10)
            for _ in range(paper.MAX_DELIVERIES)
        ]
        assert outcomes == [0, 0, 1]
        dead = await rows(engine, select(candle_dead_letters.c.error_code).where(
            candle_dead_letters.c.consumer_group == streams.MONITOR_GROUP))
        assert [row.error_code for row in dead] == ["invalid_event_payload"]
        health = await streams.stream_health(engine, redis, source)
        assert health["dead_letters"] == 1
        assert len(health["recent_dead_letters"]) == 1
        detail = health["recent_dead_letters"][0]
        assert detail["consumer_group"] == streams.MONITOR_GROUP
        assert detail["error_code"] == "invalid_event_payload"
        assert detail["deliveries"] == paper.MAX_DELIVERIES
        assert detail["message_id"] and detail["recorded_at"] is not None
    finally:
        await redis.delete(stream)


@compose
def test_outbox_backlog_relay_and_monitor_drain_in_batches_without_losing_poison_events(replay_database):
    asyncio.run(with_services(replay_database, exercise_backlog_drain))


async def exercise_stale_republish(engine, redis):
    source = ("binance", f"test-{uuid4().hex[:12]}")
    stream = paper.stream_for(*source)
    base = datetime.now(timezone.utc) - timedelta(hours=2)
    try:
        async with engine.begin() as connection:
            assert await save_candle(connection, backlog_bar(source, 0, base)) == 1
        assert await streams.relay_pending(engine, redis, source) == 1
        [(message_id, _)] = await redis.xrange(stream)
        [stored] = await rows(engine, select(candle_outbox.c.stream_message_id).where(
            candle_outbox.c.market == source[1]))
        assert stored[0] == paper.redis_text(message_id)
        await paper.ensure_group(redis, stream, streams.MONITOR_GROUP)
        async with engine.begin() as connection:
            await connection.execute(update(candle_outbox).where(
                candle_outbox.c.market == source[1],
            ).values(published_at=datetime.now(timezone.utc) - timedelta(seconds=901)))
        # An existing entry ahead of the group cursor is merely slow work, not Redis loss.
        assert await streams.republish_stale(engine, redis, source, ack_timeout=900) == 0
        assert await redis.xlen(stream) == 1
        assert await redis.xdel(stream, message_id) == 1
        # Consumer lag alone never republishes: Redis pending entries already provide retry.
        assert await streams.relay_pending(engine, redis, source) == 0
        assert await streams.republish_stale(engine, redis, source, ack_timeout=900) == 1
        assert await redis.xlen(stream) == 1
        [(republished_id, _)] = await redis.xrange(stream)
        assert republished_id != message_id
        [stored] = await rows(engine, select(candle_outbox.c.stream_message_id).where(
            candle_outbox.c.market == source[1]))
        assert stored[0] == paper.redis_text(republished_id)
        async with engine.begin() as connection:
            await connection.execute(update(candle_outbox).where(
                candle_outbox.c.market == source[1],
            ).values(published_at=datetime.now(timezone.utc) - timedelta(seconds=901)))
        assert await streams.republish_stale(engine, redis, source, ack_timeout=900) == 0
        assert await redis.xlen(stream) == 1
        assert await streams.consume_monitor(engine, redis, "monitor", source) == 1

        # At the configured entry ceiling relay applies backpressure instead of growing Redis;
        # the candle remains safe as an unpublished PostgreSQL outbox row until capacity returns.
        async with engine.begin() as connection:
            assert await save_candle(connection, backlog_bar(source, 1, base)) == 1
            assert await save_candle(connection, backlog_bar(source, 2, base)) == 1
        assert await streams.relay_pending(engine, redis, source, max_entries=1) == 0
        assert await streams.relay_pending(engine, redis, source, max_entries=2) == 1
        assert await redis.xlen(stream) == 2
        assert await streams.consume_monitor(engine, redis, "monitor", source) == 1
        unpublished = await rows(engine, select(func.count()).select_from(candle_outbox).where(
            candle_outbox.c.market == source[1], candle_outbox.c.published_at.is_(None)))
        assert unpublished[0][0] == 1
    finally:
        await redis.delete(stream)


@compose
def test_stale_republish_is_separate_from_hot_first_publish(replay_database):
    asyncio.run(with_services(replay_database, exercise_stale_republish))


async def exercise_multi_group_recovery(engine, redis):
    source = ("binance", f"test-{uuid4().hex[:12]}")
    stream = paper.stream_for(*source)
    base = datetime.now(timezone.utc) - timedelta(hours=2)
    groups = (streams.MONITOR_GROUP, streams.BOTS_GROUP)

    async def age_outbox():
        async with engine.begin() as connection:
            await connection.execute(update(candle_outbox).where(
                candle_outbox.c.market == source[1],
            ).values(published_at=datetime.now(timezone.utc) - timedelta(seconds=901)))

    try:
        async with engine.begin() as connection:
            assert await save_candle(connection, backlog_bar(source, 0, base)) == 1
        assert await streams.relay_pending(engine, redis, source) == 1
        [(message_id, _)] = await redis.xrange(stream)
        assert await streams.consume_monitor(engine, redis, "monitor", source) == 1
        await age_outbox()
        # The monitor is done, but the untouched bots group can still read the existing entry.
        assert await streams.republish_stale(engine, redis, source, groups=groups, ack_timeout=900) == 0

        assert await redis.xdel(stream, message_id) == 1
        # Selecting only the completed monitor group would hide the bots group's loss.
        assert await streams.republish_stale(
            engine, redis, source, groups=(streams.MONITOR_GROUP,), ack_timeout=900) == 0
        assert await streams.republish_stale(engine, redis, source, groups=groups, ack_timeout=900) == 1
        [(republished_id, _)] = await redis.xrange(stream)
        assert republished_id != message_id

        # A pending delivery is slow work with Redis retry evidence, so it must not duplicate.
        await paper.ensure_group(redis, stream, streams.BOTS_GROUP)
        assert await redis.xreadgroup(streams.BOTS_GROUP, "bots", {stream: ">"}, count=1)
        await age_outbox()
        assert await streams.republish_stale(engine, redis, source, groups=groups, ack_timeout=900) == 0
        assert await redis.xlen(stream) == 1
        # Once the group cursor passed the entry and no pending delivery remains, recovery is required.
        assert await redis.xack(stream, streams.BOTS_GROUP, republished_id) == 1
        await age_outbox()
        assert await streams.republish_stale(engine, redis, source, groups=groups, ack_timeout=900) == 1
        assert await redis.xlen(stream) == 2
    finally:
        await redis.delete(stream)


@compose
def test_republish_recovers_loss_for_any_active_consumer_group(replay_database):
    asyncio.run(with_services(replay_database, exercise_multi_group_recovery))


@compose
def test_market_streams_migration_downgrades_and_upgrades(replay_database):
    env = {**environ, "QT_DATABASE_URL": replay_database.render_as_string(hide_password=False)}
    for target in ("0009_knowledge", "head"):
        run([executable, "-m", "alembic", "-c", "backend/alembic.ini", "downgrade" if target != "head" else "upgrade",
             target], env=env, check=True)
