"""Operational alerts: collector and worker heartbeats, candle freshness and bot decisions.

Whichever process is still running (the worker cron or the collector's maintenance
loop) sweeps the checks, so one of them records the other's death. A failing check
opens one alert per key; while it keeps failing the alert is only refreshed, and it
resolves when the check passes again. `GET /api/ops/alerts` also evaluates the checks
on read, so the dashboard shows a dead worker even when nothing is left to sweep.
"""
import logging
from datetime import datetime, timedelta, timezone
from os import environ

from sqlalchemy import func, select, text, update
from sqlalchemy.dialects.postgresql import insert

from . import market, paper, streams
from .database import candle_dead_letters, candle_outbox, candles, market_series_state, ops_alerts, paper_bots
from .streams import GRACE, SOURCE, STEPS, behind, of_source, stats_key

WORKER_HEARTBEAT_KEY = "qt:worker:heartbeat"
BACKUP_HEARTBEAT_KEY = "qt:backup:heartbeat"
# Collector heartbeat renews every 10 s and the worker cron every minute: three minutes
# is three missed sweeps, past one slow REST sync, before a process counts as dead.
HEARTBEAT_LIMIT = timedelta(minutes=3)
# Daily backup plus randomized delay gets a half-day margin before data protection is critical.
BACKUP_LIMIT = timedelta(hours=36)
# A check that fails again this soon after recovering reopens the same alert.
REOPEN_WINDOW = timedelta(minutes=15)
RESOLVED_SHOWN = timedelta(hours=24)
LOOKBACK = timedelta(days=15)
SWEEP_LOCK = 0x5174_0041
BOT_KEY = "bot.decision_overdue."
STREAM_CONSUMER_LAG_ALERT = 500
STREAM_PENDING_ALERT = 100
STREAM_OUTBOX_ALERT = 100
STREAM_OUTBOX_AGE_ALERT = timedelta(minutes=5)
logger = logging.getLogger(__name__)


def _ms(value):
    return datetime.fromtimestamp(int(paper.redis_text(value)) / 1000, timezone.utc) if value else None


def stream_group_metrics(info, entries):
    """Normalize XINFO group lag, fail-closed when Redis cannot calculate it.

    Redis reports lag=NULL when the group's entries-read cursor no longer
    overlaps the stream (for example after an operator XGROUP SETID mistake).
    Treating that unknown state as zero would hide a decision backlog; existing
    entries are the safe upper bound because every one may be undelivered.
    """
    if info is None:
        # Groups are created at 0-0: a missing group means every existing entry is undelivered.
        return {"lag": entries, "pending": 0, "lag_unknown": False}
    lag = info.get("lag")
    lag_unknown = lag is None
    return {
        "lag": entries if lag_unknown else max(int(lag or 0), 0),
        "pending": int(info.get("pending") or 0),
        "lag_unknown": lag_unknown,
    }


async def beat_worker(redis, now=None):
    """No TTL: an old timestamp says the worker died, a missing key says it never ran here."""
    now = now or datetime.now(timezone.utc)
    await redis.set(WORKER_HEARTBEAT_KEY, int(now.timestamp() * 1000))


async def observe(engine, redis, now):
    collector_heartbeat = _ms(await redis.hget(stats_key(), "heartbeat_ms"))
    worker_heartbeat = _ms(await redis.get(WORKER_HEARTBEAT_KEY))
    backup_heartbeat = _ms(await redis.get(BACKUP_HEARTBEAT_KEY))
    async with engine.connect() as connection:
        series = {(row.symbol, row.timeframe): row.status for row in await connection.execute(select(
            market_series_state.c.symbol, market_series_state.c.timeframe, market_series_state.c.status,
        ).where(of_source(market_series_state, SOURCE)))}
        latest = {(row.symbol, row.timeframe): row.open_ts for row in await connection.execute(select(
            candles.c.symbol, candles.c.timeframe, func.max(candles.c.open_ts).label("open_ts"),
        ).where(
            of_source(candles, SOURCE), candles.c.is_closed.is_(True), candles.c.open_ts >= now - LOOKBACK,
            candles.c.symbol.in_(market.SYMBOLS), candles.c.timeframe.in_(market.TIMEFRAMES),
        ).group_by(candles.c.symbol, candles.c.timeframe))}
        bots = [dict(row) for row in (await connection.execute(select(
            paper_bots.c.id, paper_bots.c.name, paper_bots.c.symbol, paper_bots.c.interval,
            paper_bots.c.last_candle_open_ts,
        ).where(paper_bots.c.status == "running").order_by(paper_bots.c.created_at))).mappings()]
        unpublished, oldest_unpublished = (await connection.execute(select(
            func.count(), func.min(candle_outbox.c.created_at),
        ).where(of_source(candle_outbox, SOURCE), candle_outbox.c.published_at.is_(None)))).one()
    stream = paper.stream_for(*SOURCE)
    async with engine.connect() as connection:
        dead_letters = {
            row["consumer_group"]: int(row["dead_count"]) for row in (await connection.execute(select(
                candle_dead_letters.c.consumer_group, func.count().label("dead_count"),
            ).where(candle_dead_letters.c.stream == stream).group_by(candle_dead_letters.c.consumer_group))).mappings()
        }
    entries = await redis.xlen(stream)
    groups = {
        paper.redis_text(info["name"]): info
        for info in await streams.group_info(redis, stream)
    }

    def group_metrics(name):
        return stream_group_metrics(groups.get(name), entries)

    monitor_metrics = group_metrics(streams.MONITOR_GROUP)
    bots_metrics = group_metrics(streams.BOTS_GROUP)
    bots_stream = environ.get("QT_BOTS_SOURCE", "cron") == "stream"
    consumer_group = streams.BOTS_GROUP if bots_stream else streams.MONITOR_GROUP
    primary_metrics = bots_metrics if bots_stream else monitor_metrics
    reconnects = await redis.hget(stats_key(), "reconnects")
    stream_state = {
        "entries": entries,
        "consumer_group": consumer_group,
        "consumer_lag": primary_metrics["lag"],
        "consumer_pending": primary_metrics["pending"],
        "consumer_lag_unknown": primary_metrics["lag_unknown"],
        "monitor_consumer_lag": monitor_metrics["lag"],
        "monitor_consumer_pending": monitor_metrics["pending"],
        "monitor_consumer_lag_unknown": monitor_metrics["lag_unknown"],
        "bots_consumer_lag": bots_metrics["lag"],
        "bots_consumer_pending": bots_metrics["pending"],
        "bots_consumer_lag_unknown": bots_metrics["lag_unknown"],
        "outbox_unpublished": int(unpublished),
        "oldest_unpublished": oldest_unpublished,
        "monitor_dead_letters": dead_letters.get(streams.MONITOR_GROUP, 0),
        "bots_dead_letters": dead_letters.get(streams.BOTS_GROUP, 0),
        "reconnects": int(paper.redis_text(reconnects) or 0) if reconnects else 0,
    }
    return {
        "collector_heartbeat": collector_heartbeat, "worker_heartbeat": worker_heartbeat,
        "backup_heartbeat": backup_heartbeat,
        "backup_configured": bool(environ.get("QT_BACKUP_S3_BUCKET", "").strip()),
        "series": series, "latest": latest, "bots": bots, "stream": stream_state,
        "market_sync": environ.get("QT_MARKET_SYNC_ENABLED", "1") != "0",
        "worker_cron": environ.get("QT_DISABLE_WORKER_CRON", "0") != "1",
        "bots_stream": bots_stream,
    }


def _age(now, then):
    return round((now - then).total_seconds(), 3) if then else None


def _iso(value):
    return value.isoformat() if value else None


def evaluate(observed, now):
    """Failing checks as {key, kind, severity, detail}; pure, so the thresholds are testable."""
    checks = []
    collector_expected = bool(observed["series"]) or observed["collector_heartbeat"] is not None
    stale = {}
    if observed["market_sync"] or collector_expected:
        for timeframe in market.TIMEFRAMES:
            symbols = [symbol for symbol in market.SYMBOLS
                       if behind(observed["latest"].get((symbol, timeframe)), timeframe, now)]
            if symbols:
                stale[timeframe] = symbols
    for timeframe, symbols in stale.items():
        newest = [observed["latest"].get((symbol, timeframe)) for symbol in symbols]
        checks.append({"key": f"candles.stale.{timeframe}", "kind": "data", "severity": "critical", "detail": {
            "timeframe": timeframe, "symbols": symbols,
            "newest_open": _iso(max((value for value in newest if value), default=None)),
            "grace_seconds": int(GRACE[timeframe].total_seconds()),
        }})
    stream = observed.get("stream") or {}
    stream_kind = "process" if observed.get("bots_stream") else "telemetry"
    stream_severity = "critical" if observed.get("bots_stream") else "warning"
    stream_detail = {
        "entries": stream.get("entries", 0),
        "consumer_group": stream.get("consumer_group", streams.MONITOR_GROUP),
        "consumer_lag": stream.get("consumer_lag", 0),
        "consumer_pending": stream.get("consumer_pending", 0),
        "consumer_lag_unknown": stream.get("consumer_lag_unknown", False),
        "monitor_consumer_lag": stream.get("monitor_consumer_lag", 0),
        "monitor_consumer_pending": stream.get("monitor_consumer_pending", 0),
        "monitor_consumer_lag_unknown": stream.get("monitor_consumer_lag_unknown", False),
        "bots_consumer_lag": stream.get("bots_consumer_lag", 0),
        "bots_consumer_pending": stream.get("bots_consumer_pending", 0),
        "bots_consumer_lag_unknown": stream.get("bots_consumer_lag_unknown", False),
        "outbox_unpublished": stream.get("outbox_unpublished", 0),
        "monitor_dead_letters": stream.get("monitor_dead_letters", 0),
        "bots_dead_letters": stream.get("bots_dead_letters", 0),
        "reconnects": stream.get("reconnects", 0),
        "backfilling_series": sum(status == "backfilling" for status in observed["series"].values()),
    }
    active_groups = (streams.MONITOR_GROUP, streams.BOTS_GROUP) if observed.get("bots_stream") else (streams.MONITOR_GROUP,)
    for group in active_groups:
        count = stream.get("bots_dead_letters" if group == streams.BOTS_GROUP else "monitor_dead_letters", 0)
        if count:
            decision = group == streams.BOTS_GROUP and observed.get("bots_stream")
            checks.append({"key": f"stream.dead_letters.{group}",
                           "kind": "process" if decision else "telemetry",
                           "severity": "critical" if decision else "warning",
                           "detail": {
                               **stream_detail,
                               "dead_letter_group": group,
                               "dead_letter_count": count,
                               "decision_critical": bool(decision),
                           }})
    if (stream.get("consumer_lag", 0) > STREAM_CONSUMER_LAG_ALERT
            or stream.get("consumer_pending", 0) > STREAM_PENDING_ALERT):
        checks.append({"key": "stream.consumer_lag", "kind": stream_kind, "severity": stream_severity, "detail": {
            **stream_detail,
            "lag_threshold": STREAM_CONSUMER_LAG_ALERT,
            "pending_threshold": STREAM_PENDING_ALERT,
        }})
    oldest = stream.get("oldest_unpublished")
    oldest_age = (now - oldest) if oldest else None
    if (stream.get("outbox_unpublished", 0) > STREAM_OUTBOX_ALERT
            or (oldest_age is not None and oldest_age > STREAM_OUTBOX_AGE_ALERT)):
        checks.append({"key": "stream.outbox_backlog", "kind": stream_kind, "severity": stream_severity, "detail": {
            **stream_detail,
            "oldest_unpublished": _iso(oldest),
            "oldest_unpublished_age_seconds": round(oldest_age.total_seconds(), 3) if oldest_age else None,
            "count_threshold": STREAM_OUTBOX_ALERT,
            "age_threshold_seconds": int(STREAM_OUTBOX_AGE_ALERT.total_seconds()),
        }})
    beat = observed["collector_heartbeat"]
    if collector_expected and (beat is None or now - beat > HEARTBEAT_LIMIT):
        # Lost heartbeat with fresh candles is the stream path only (REST still fills the
        # candles); with stale candles it is part of a real data outage.
        fresh = not stale
        checks.append({
            "key": "collector.heartbeat", "kind": "telemetry" if fresh else "data",
            "severity": "warning" if fresh else "critical",
            "detail": {"heartbeat_age_seconds": _age(now, beat), "candles_fresh": fresh,
                       "limit_seconds": int(HEARTBEAT_LIMIT.total_seconds())},
        })
    backup_beat = observed.get("backup_heartbeat")
    if observed.get("backup_configured"):
        if backup_beat is None:
            # A configured backup that never proved success is unverified, but the first timer may not be due yet.
            checks.append({"key": "backup.heartbeat", "kind": "process", "severity": "warning", "detail": {
                "heartbeat_age_seconds": None, "heartbeat_missing": True,
                "limit_seconds": int(BACKUP_LIMIT.total_seconds()),
            }})
        elif now - backup_beat > BACKUP_LIMIT:
            checks.append({"key": "backup.heartbeat", "kind": "process", "severity": "critical", "detail": {
                "heartbeat_age_seconds": _age(now, backup_beat), "heartbeat_missing": False,
                "limit_seconds": int(BACKUP_LIMIT.total_seconds()),
            }})
    beat = observed["worker_heartbeat"]
    worker_cron = observed.get("worker_cron", True)
    if worker_cron and beat is None:
        # A missing key means the worker never proved liveness on this Redis (fresh deploy,
        # never-started worker, or Redis data loss). Keep it a warning because the first cron
        # beat can be almost a minute after startup; expired beats below are critical.
        checks.append({"key": "worker.heartbeat", "kind": "process", "severity": "warning", "detail": {
            "heartbeat_age_seconds": None, "heartbeat_missing": True,
            "limit_seconds": int(HEARTBEAT_LIMIT.total_seconds()),
        }})
    elif beat is not None and now - beat > HEARTBEAT_LIMIT:
        checks.append({"key": "worker.heartbeat", "kind": "process", "severity": "critical", "detail": {
            "heartbeat_age_seconds": _age(now, beat), "heartbeat_missing": False,
            "limit_seconds": int(HEARTBEAT_LIMIT.total_seconds()),
        }})
    for bot in observed["bots"]:
        series = (bot["symbol"], bot["interval"])
        newest = observed["latest"].get(series)
        if newest is None or bot["symbol"] in stale.get(bot["interval"], ()):
            continue  # the candle check already reports missing data
        processed, step = bot["last_candle_open_ts"], STEPS[bot["interval"]]
        # Count from the first bar the bot has not processed, so fresh bars cannot keep resetting the clock.
        pending = newest if processed is None else processed + step
        if (processed is None or processed < newest) and now > pending + step + GRACE[bot["interval"]]:
            gap = observed["series"].get(series) == "gap"
            checks.append({
                "key": f"{BOT_KEY}{bot['id']}", "kind": "data" if gap else "decisions",
                "severity": "critical", "detail": {
                    "bot_id": str(bot["id"]), "bot": bot["name"], "symbol": bot["symbol"],
                    "interval": bot["interval"], "last_decision_open": _iso(processed), "newest_open": _iso(newest),
                    "series_gap": gap, "grace_seconds": int(GRACE[bot["interval"]].total_seconds()),
                },
            })
    return checks


async def record(engine, checks, now):
    """Open, refresh, change, reopen or resolve alerts in one locked transaction; returns transitions."""
    failing = {check["key"]: check for check in checks}
    transitions = []
    async with engine.begin() as connection:
        await connection.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": SWEEP_LOCK})
        rows = {row.key: row for row in await connection.execute(select(ops_alerts).where(
            (ops_alerts.c.status == "open") | ops_alerts.c.key.in_(list(failing))))}
        for key, check in failing.items():
            fields = {name: check[name] for name in ("kind", "severity", "detail")}
            row = rows.get(key)
            if row is not None and row.status == "open":
                values = {**fields, "last_seen_at": now}
                material_change = row.kind != check["kind"] or row.severity != check["severity"]
                if material_change:
                    values["changed_at"] = now
                await connection.execute(update(ops_alerts).where(ops_alerts.c.key == key).values(**values))
                if material_change:
                    transitions.append(("changed", key, check["severity"]))
                continue
            reopen = row is not None and row.resolved_at and now - row.resolved_at < REOPEN_WINDOW
            values = {**fields, "status": "open", "last_seen_at": now, "changed_at": now, "resolved_at": None,
                      "opened_at": row.opened_at if reopen else now,
                      "reopen_count": row.reopen_count + 1 if reopen else 0}
            await connection.execute(insert(ops_alerts).values(key=key, **values).on_conflict_do_update(
                index_elements=["key"], set_=values))
            transitions.append(("reopened" if reopen else "opened", key, check["severity"]))
        for key, row in rows.items():
            if row.status == "open" and key not in failing:
                await connection.execute(update(ops_alerts).where(ops_alerts.c.key == key).values(
                    status="resolved", resolved_at=now, changed_at=now))
                transitions.append(("resolved", key, row.severity))
    for change, key, severity in transitions:
        level = logging.INFO if change == "resolved" else logging.WARNING
        logger.log(level, "ops_alert %s key=%s severity=%s", change, key, severity)
    return transitions


async def sweep(engine, redis, now=None):
    now = now or datetime.now(timezone.utc)
    return await record(engine, evaluate(await observe(engine, redis, now), now), now)


async def tick(ctx):
    """Worker cron: prove the cron loop is alive, then sweep."""
    try:
        await beat_worker(ctx["redis"])
        await sweep(ctx["engine"], ctx["redis"])
    except Exception:
        logger.exception("Ops alert sweep failed")


async def report(engine, redis, username, now=None):
    """Live checks (read only) and the alerts recorded in the last day; bot alerts only for `username`'s bots."""
    now = now or datetime.now(timezone.utc)
    checks = evaluate(await observe(engine, redis, now), now)
    async with engine.connect() as connection:
        alerts = [dict(row) for row in (await connection.execute(select(ops_alerts).where(
            (ops_alerts.c.status == "open") | (ops_alerts.c.resolved_at >= now - RESOLVED_SHOWN),
        ).order_by(ops_alerts.c.status, ops_alerts.c.opened_at.desc()))).mappings()]
        owned = {str(bot_id) for bot_id in (await connection.execute(
            select(paper_bots.c.id).where(paper_bots.c.username == username))).scalars()}

    def visible(item):
        return not item["key"].startswith(BOT_KEY) or item["key"].removeprefix(BOT_KEY) in owned

    return {"checked_at": now, "checks": list(filter(visible, checks)), "alerts": list(filter(visible, alerts))}
