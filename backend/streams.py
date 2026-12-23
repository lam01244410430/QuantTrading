"""Relay, retention and health for exchange candle streams (Redis Streams + PostgreSQL outbox)."""
import logging
from datetime import datetime, timedelta, timezone
from math import ceil

from redis.exceptions import ResponseError
from sqlalchemy import and_, bindparam, delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert

from . import paper
from .database import (
    candle_dead_letters, candle_identity, candle_outbox, candles, market_series_state, paper_orders,
    processed_candle_events,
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


def _group_flags(group):
    done = select(processed_candle_events.c.event_id).where(
        processed_candle_events.c.event_id == candle_outbox.c.id,
        processed_candle_events.c.consumer_group == group,
    ).exists()
    quarantined = select(candle_dead_letters.c.event_id).where(
        candle_dead_letters.c.event_id == candle_outbox.c.id,
        candle_dead_letters.c.consumer_group == group,
    ).exists()
    return done, quarantined


def _unprocessed(group):
    done, quarantined = _group_flags(group)
    return and_(~done, ~quarantined)


def _unprocessed_any(groups):
    return or_(*(_unprocessed(group) for group in groups))


async def _message_exists(redis, stream, message_id):
    return bool(await redis.xrange(stream, message_id, message_id, count=1))


async def _message_pending(redis, stream, group, message_id):
    try:
        return bool(await redis.xpending_range(stream, group, message_id, message_id, 1))
    except ResponseError as exc:
        if "NOGROUP" in str(exc):
            return False
        raise


async def _exact_group_loss(redis, stream, info, group, message_id):
    """True when an exact stream publication cannot still reach this group through retry."""
    if not await _message_exists(redis, stream, message_id):
        return True
    if info is None:
        # Groups are recreated at 0-0, so an existing entry is still deliverable.
        return False
    if stream_id(message_id) > stream_id(info["last-delivered-id"]):
        return False
    return not await _message_pending(redis, stream, group, message_id)


async def _event_needs_republish(redis, stream, event, groups, group_states, entries):
    message_id = event.get("stream_message_id")
    for index, group in enumerate(groups):
        if event[f"done_{index}"] or event[f"quarantined_{index}"]:
            continue
        info = group_states.get(group)
        if message_id:
            if await _exact_group_loss(redis, stream, info, group, message_id):
                return True
        elif entries == 0 or (info is not None and info.get("lag") is None):
            # Rows published before stream ids were recorded cannot be checked exactly.
            # Republish them only on positive loss evidence, not merely because consumers are slow.
            return True
    return False


async def _events_needing_republish(redis, stream, events, groups):
    if not events:
        return []
    entries = await redis.xlen(stream)
    group_states = {
        paper.redis_text(info["name"]): info
        for info in await group_info(redis, stream)
    }
    return [
        event for event in events
        if await _event_needs_republish(redis, stream, event, groups, group_states, entries)
    ]


async def _publish_batch(engine, redis, source, groups, limit, published_filter, max_entries=None,
                         exact_recovery=False):
    """Publish one batch of outbox rows in open_ts order, marking them in one transaction."""
    if limit < 1:
        raise ValueError("limit must be at least 1")
    if not groups:
        raise ValueError("groups must not be empty")
    stream = paper.stream_for(*source)
    if max_entries is not None:
        capacity = max_entries - await redis.xlen(stream)
        if capacity <= 0:
            return 0
        limit = min(limit, capacity)
    status_columns = []
    if exact_recovery:
        for index, group in enumerate(groups):
            done, quarantined = _group_flags(group)
            status_columns.extend((done.label(f"done_{index}"), quarantined.label(f"quarantined_{index}")))
    async with engine.begin() as connection:
        events = (await connection.execute(select(candle_outbox, *status_columns).where(
            of_source(candle_outbox, source), published_filter, _unprocessed_any(groups),
        ).order_by(candle_outbox.c.open_ts, candle_outbox.c.id).limit(limit)
        .with_for_update(skip_locked=True))).mappings().all()
        if exact_recovery:
            events = await _events_needing_republish(redis, stream, events, groups)
        if not events:
            return 0
        pipeline = redis.pipeline(transaction=False)
        for event in events:
            pipeline.xadd(stream, paper.event_fields(event))
        message_ids = await pipeline.execute()
        published_at = datetime.now(timezone.utc)
        mark_published = update(candle_outbox).where(candle_outbox.c.id == bindparam("row_id")).values(
            published_at=published_at, stream_message_id=bindparam("message_id"))
        await connection.execute(mark_published, [
            {"row_id": event["id"], "message_id": paper.redis_text(message_id)}
            for event, message_id in zip(events, message_ids)
        ])
    return len(events)


async def relay_pending(engine, redis, source=SOURCE, group=MONITOR_GROUP, limit=500, max_entries=None):
    """Publish new outbox rows as a batch; stale published rows belong to the recovery sweep."""
    return await _publish_batch(
        engine, redis, source, (group,), limit, candle_outbox.c.published_at.is_(None), max_entries,
    )


async def republish_stale(engine, redis, source=SOURCE, groups=(MONITOR_GROUP,), limit=100,
                          ack_timeout=paper.RELAY_ACK_TIMEOUT, as_of=None, max_entries=None):
    """Republish old rows only when exact stream/group evidence says delivery was lost.

    Redis consumer groups already retry pending entries, so a slow backlog must not be
    republished. Exact stream ids let recovery distinguish that state from a missing entry
    or a group cursor that passed the entry without a pending delivery. Rows published before
    stream ids existed fall back to positive loss evidence (an empty stream or unknown lag).
    """
    cutoff = (as_of or datetime.now(timezone.utc)) - timedelta(seconds=ack_timeout)
    return await _publish_batch(
        engine, redis, source, groups, limit, candle_outbox.c.published_at <= cutoff, max_entries,
        exact_recovery=True,
    )


async def _process_monitor_batch(engine, event_ids, group):
    """Validate and mark monitor events in one transaction; the monitor has no other side effect."""
    unique = list(dict.fromkeys(event_ids))
    if not unique:
        return set()
    join = and_(
        candle_dead_letters.c.event_id == candle_outbox.c.id,
        candle_dead_letters.c.consumer_group == group,
    )
    candle_join = and_(
        *(candles.c[name] == candle_outbox.c[name] for name in candle_identity),
        candles.c.is_closed.is_(True),
    )
    async with engine.begin() as connection:
        rows = (await connection.execute(select(
            candle_outbox.c.id, candles.c.signal, candle_dead_letters.c.message_id,
        ).select_from(candle_outbox.outerjoin(
            candles, candle_join,
        ).outerjoin(candle_dead_letters, join)).where(
            candle_outbox.c.id.in_(unique),
        ))).mappings().all()
        valid = [row.id for row in rows if row.signal is not None and row.message_id is None]
        if valid:
            await connection.execute(insert(processed_candle_events).values([
                {"event_id": event_id, "consumer_group": group} for event_id in valid
            ]).on_conflict_do_nothing())
    return set(valid)


async def _group_messages(redis, consumer, stream, group, reclaim_idle_ms, limit):
    messages, seen, start = [], 0, "0-0"
    while seen < limit:
        start, claimed, _ = await redis.xautoclaim(
            stream, group, consumer, reclaim_idle_ms, start_id=start, count=limit - seen,
        )
        for message_id, values in claimed:
            messages.append((message_id, values))
            seen += 1
        if start in ("0-0", b"0-0"):
            break
    if seen < limit:
        streams = await redis.xreadgroup(group, consumer, {stream: ">"}, count=limit - seen)
        for _, unread in streams:
            messages.extend(unread)
    return messages


async def consume_monitor(engine, redis, consumer, source=SOURCE, reclaim_idle_ms=30_000, limit=500,
                          max_deliveries=paper.MAX_DELIVERIES, **_):
    """Drain the side-effect-free monitor group in batches without weakening poison-message handling."""
    stream = paper.stream_for(*source)
    await paper.ensure_group(redis, stream, MONITOR_GROUP)
    messages = await _group_messages(redis, consumer, stream, MONITOR_GROUP, reclaim_idle_ms, limit)
    parsed = [paper.parse_message(values) for _, values in messages]
    valid = await _process_monitor_batch(
        engine, [event_id for event_id, error in parsed if event_id is not None], MONITOR_GROUP,
    )
    acked = 0
    for (message_id, values), (event_id, _) in zip(messages, parsed):
        if event_id in valid:
            acked += await redis.xack(stream, MONITOR_GROUP, message_id)
        else:
            acked += await paper.consume_message(
                engine, redis, stream, message_id, values, MONITOR_GROUP, monitor, max_deliveries,
            )
    return acked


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


async def trim_stream(redis, stream, retention_seconds, *, expected_groups=(), now_ms=None):
    """Drop old entries, never one an active group has pending or has not yet read.

    A missing active group is recreated at 0-0, so every existing entry is still unread
    for it. Trimming then would manufacture Redis loss; stop trimming until it exists.
    """
    groups = await group_info(redis, stream)
    if not groups:
        return 0
    present = {paper.redis_text(group["name"]) for group in groups}
    if any(group not in present for group in expected_groups):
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
        recent_dead_letters = [dict(row) for row in (await connection.execute(select(
            candle_dead_letters.c.consumer_group, candle_dead_letters.c.message_id, candle_dead_letters.c.event_id,
            candle_dead_letters.c.error_code, candle_dead_letters.c.deliveries, candle_dead_letters.c.recorded_at,
        ).where(candle_dead_letters.c.stream == stream).order_by(
            candle_dead_letters.c.recorded_at.desc(), candle_dead_letters.c.message_id.desc(),
        ).limit(20))).mappings()]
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
        "recent_dead_letters": recent_dead_letters,
    }
