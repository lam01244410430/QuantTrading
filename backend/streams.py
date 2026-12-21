"""Relay, retention and health for exchange candle streams (Redis Streams + PostgreSQL outbox)."""
import logging
from datetime import datetime, timedelta, timezone
from math import ceil

from redis.exceptions import ResponseError
from sqlalchemy import and_, delete, func, select

from . import paper
from .database import (
    candle_dead_letters, candle_outbox, market_series_state, paper_orders, processed_candle_events,
)
from .market import EXCHANGE, MARKET

SOURCE = (EXCHANGE, MARKET)
MONITOR_GROUP = "candle-monitor"
BOTS_GROUP = "paper-bots"
STEPS = {
    "1m": timedelta(minutes=1), "15m": timedelta(minutes=15), "1h": timedelta(hours=1),
    "4h": timedelta(hours=4), "1d": timedelta(days=1), "1w": timedelta(weeks=1),
}
HEALTH_WINDOW = timedelta(hours=24)
# How long after a bar's close it may take to be stored before the series counts as stale:
# one missed one-minute REST sync or collector reconnect, wider for slower bars.
GRACE = {
    "1m": timedelta(minutes=3), "15m": timedelta(minutes=4), "1h": timedelta(minutes=5),
    "4h": timedelta(minutes=10), "1d": timedelta(minutes=15), "1w": timedelta(hours=1),
}
logger = logging.getLogger(__name__)


def stats_key(source=SOURCE):
    return f"qt:collector:{source[0]}:{source[1]}"


def behind(last_open, timeframe, now):
    """True when the bar after `last_open` closed more than the grace ago and is still missing."""
    return last_open is None or now > last_open + 2 * STEPS[timeframe] + GRACE[timeframe]


def of_source(table, source):
    return and_(table.c.exchange == source[0], table.c.market == source[1])


async def monitor(connection, event_id, current, signal):
    """The candle-monitor group only records that a closed candle arrived."""


async def relay_pending(engine, redis, source=SOURCE, group=MONITOR_GROUP, limit=500):
    count = 0
    as_of = datetime.now(timezone.utc)
    while count < limit and await paper.relay_next(engine, redis, source=source, group=group, as_of=as_of):
        count += 1
    return count


async def consume_monitor(engine, redis, consumer, source=SOURCE, **options):
    return await paper.consume(
        engine, redis, consumer, paper.stream_for(*source), group=MONITOR_GROUP, handler=monitor, **options,
    )


async def consume_bots(engine, redis, consumer, source=SOURCE, *, now=None, books=None, **options):
    """Run the paper-bots group, then place the orders its intents ask for."""
    from . import bots

    acked = await paper.consume(
        engine, redis, consumer, paper.stream_for(*source), group=BOTS_GROUP, handler=bots.on_candle, **options,
    )
    if acked:
        await bots.execute_intents(engine, now, books)
    return acked


def stream_id(value):
    left, _, right = paper.redis_text(value).partition("-")
    return int(left), int(right or 0)


async def group_info(redis, stream):
    try:
        return await redis.xinfo_groups(stream)
    except ResponseError:
        return []


async def trim_stream(redis, stream, retention_seconds, *, now_ms=None):
    """Drop entries older than the retention window, never one a group has pending or not yet read."""
    groups = await group_info(redis, stream)
    if not groups:
        return 0
    if now_ms is None:
        now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    floor = (max(now_ms - retention_seconds * 1000, 0), 0)
    for group in groups:
        floor = min(floor, stream_id(group["last-delivered-id"]))
        pending = await redis.xpending(stream, group["name"])
        if pending["pending"]:
            floor = min(floor, stream_id(pending["min"]))
    return await redis.xtrim(stream, minid=f"{floor[0]}-{floor[1]}", approximate=False)


async def prune_outbox(engine, retention_days, source=SOURCE, groups=(MONITOR_GROUP,), *, now=None, limit=5000):
    """Delete exchange outbox rows every group has processed and that no paper order references."""
    cutoff = (now or datetime.now(timezone.utc)) - timedelta(days=retention_days)
    processed = [select(processed_candle_events.c.event_id).where(
        processed_candle_events.c.event_id == candle_outbox.c.id,
        processed_candle_events.c.consumer_group == group,
    ).exists() for group in groups]
    referenced = select(paper_orders.c.event_id).where(paper_orders.c.event_id == candle_outbox.c.id).exists()
    async with engine.begin() as connection:
        ids = (await connection.scalars(select(candle_outbox.c.id).where(
            of_source(candle_outbox, source), candle_outbox.c.created_at < cutoff,
            candle_outbox.c.published_at.is_not(None), *processed, ~referenced,
        ).limit(limit).with_for_update(skip_locked=True))).all()
        if ids:
            await connection.execute(delete(processed_candle_events).where(
                processed_candle_events.c.event_id.in_(ids)))
            await connection.execute(delete(candle_outbox).where(candle_outbox.c.id.in_(ids)))
    return len(ids)


def percentiles(values):
    """Nearest-rank p50/p95/p99 in seconds; None when there are no samples."""
    ordered = sorted(values)
    if not ordered:
        return {"p50": None, "p95": None, "p99": None, "samples": 0}
    pick = lambda q: round(ordered[max(ceil(q * len(ordered)), 1) - 1], 3)
    return {"p50": pick(0.5), "p95": pick(0.95), "p99": pick(0.99), "samples": len(ordered)}


def seconds(later, earlier):
    return max((later - earlier).total_seconds(), 0.0)


async def stream_health(engine, redis, source=SOURCE, group=MONITOR_GROUP, *, now=None, max_entries=None):
    now = now or datetime.now(timezone.utc)
    stream = paper.stream_for(*source)
    processed = processed_candle_events
    async with engine.connect() as connection:
        events = (await connection.execute(select(
            candle_outbox.c.timeframe, candle_outbox.c.open_ts, candle_outbox.c.created_at,
            candle_outbox.c.published_at, processed.c.processed_at,
        ).select_from(candle_outbox.outerjoin(processed, and_(
            processed.c.event_id == candle_outbox.c.id, processed.c.consumer_group == group,
        ))).where(of_source(candle_outbox, source), candle_outbox.c.created_at >= now - HEALTH_WINDOW))).all()
        unpublished, oldest = (await connection.execute(select(
            func.count(), func.min(candle_outbox.c.created_at),
        ).where(of_source(candle_outbox, source), candle_outbox.c.published_at.is_(None)))).one()
        series = (await connection.execute(select(
            market_series_state.c.symbol, market_series_state.c.timeframe, market_series_state.c.status,
            market_series_state.c.last_closed_open_ts,
        ).where(of_source(market_series_state, source)).order_by(
            market_series_state.c.symbol, market_series_state.c.timeframe))).all()
        dead_letters = await connection.scalar(select(func.count()).select_from(candle_dead_letters).where(
            candle_dead_letters.c.stream == stream))
    # A `live` row whose cursor stopped advancing is stale: the collector that maintains it is gone.
    statuses = [
        "stale" if row.status == "live" and behind(row.last_closed_open_ts, row.timeframe, now) else row.status
        for row in series
    ]
    counts = {"live": 0, "backfilling": 0, "gap": 0, "stale": 0}
    for status in statuses:
        counts[status] += 1
    groups = []
    for info in await group_info(redis, stream):
        name = paper.redis_text(info["name"])
        pending = await redis.xpending(stream, name)
        age = None
        if pending["pending"]:
            age = round(max(now.timestamp() - stream_id(pending["min"])[0] / 1000, 0.0), 3)
        groups.append({
            "name": name, "pending": pending["pending"], "lag": info.get("lag"),
            "oldest_pending_age_seconds": age,
        })
    stats = {paper.redis_text(key): paper.redis_text(value)
             for key, value in (await redis.hgetall(stats_key(source))).items()}
    last_message = int(stats["last_message_ms"]) / 1000 if "last_message_ms" in stats else None
    heartbeat = int(stats["heartbeat_ms"]) / 1000 if "heartbeat_ms" in stats else None
    # The `connected` flag is cleared on a clean exit only; a killed collector leaves it set,
    # so it counts only while the heartbeat key (renewed every 10 s, 60 s TTL) exists.
    alive = bool(await redis.exists(f"{stats_key(source)}:alive"))
    entries = await redis.xlen(stream)
    return {
        "exchange": source[0], "market": source[1], "stream": stream, "window_seconds": int(HEALTH_WINDOW.total_seconds()),
        "collector": {
            "connected": alive and stats.get("connected") == "1",
            "alive": alive,
            "heartbeat_age_seconds": round(max(now.timestamp() - heartbeat, 0.0), 3) if heartbeat else None,
            "last_message_age_seconds": round(max(now.timestamp() - last_message, 0.0), 3) if last_message else None,
            "reconnects": int(stats.get("reconnects", 0)),
            "bars_repaired": int(stats.get("bars_repaired", 0)),
        },
        "series": {
            **counts,
            "not_live": [{
                "symbol": row.symbol, "timeframe": row.timeframe, "status": status,
                "last_closed_time": int(row.last_closed_open_ts.timestamp()) if row.last_closed_open_ts else None,
            } for row, status in zip(series, statuses) if status != "live"],
        },
        "lag_seconds": {
            "close_to_persisted": percentiles(
                seconds(row.created_at, row.open_ts + STEPS[row.timeframe]) for row in events if row.timeframe in STEPS),
            "relay": percentiles(seconds(row.published_at, row.created_at) for row in events if row.published_at),
            "consumer": percentiles(
                seconds(row.processed_at, row.published_at)
                for row in events if row.published_at and row.processed_at),
        },
        "outbox": {
            "unpublished": unpublished,
            "oldest_unpublished_age_seconds": round(seconds(now, oldest), 3) if oldest else None,
        },
        "redis": {
            "entries": entries,
            "over_max_entries": max_entries is not None and entries > max_entries,
            "groups": groups,
        },
        "dead_letters": dead_letters,
    }
