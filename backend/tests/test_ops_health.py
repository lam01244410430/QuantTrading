import asyncio
from datetime import datetime, timedelta, timezone
from os import environ
from uuid import uuid4

import pytest
from arq import create_pool
from sqlalchemy import delete, insert, select, update
from sqlalchemy.ext.asyncio import create_async_engine

from backend import collector, events, market, ops_health, paper, runs, streams
from backend.database import admins, candle_dead_letters, market_series_state, ops_alerts, paper_bots

compose = pytest.mark.skipif(not environ.get("QT_TEST_API_URL"), reason="requires Compose TimescaleDB and Redis")
NOW = datetime(2026, 12, 21, 8, 6, 58, tzinfo=timezone.utc)


def last_closed(timeframe, now=NOW):
    """Open time of the newest bar that has closed at `now` (bars align to the epoch, weeks to Monday)."""
    step = streams.STEPS[timeframe]
    origin = datetime(1970, 1, 5, tzinfo=timezone.utc) if timeframe == "1w" else datetime(1970, 1, 1, tzinfo=timezone.utc)
    return origin + ((now - origin) // step) * step - step


def fresh_latest(now=NOW):
    return {(symbol, timeframe): last_closed(timeframe, now)
            for symbol in market.SYMBOLS for timeframe in market.TIMEFRAMES}


def bot(interval="4h", processed=None, symbol="BTCUSDT", now=NOW):
    return {"id": uuid4(), "name": f"J1 {interval}", "symbol": symbol, "interval": interval,
            "last_candle_open_ts": processed if processed is not None else last_closed(interval, now)}


def production_state(now=NOW, **changes):
    """What production showed on 2026-12-21: 60 series rows, a fresh Redis, REST-fresh candles."""
    observed = {
        "collector_heartbeat": None, "worker_heartbeat": now - timedelta(seconds=30),
        "series": {(symbol, timeframe): "live" for symbol in market.SYMBOLS for timeframe in market.TIMEFRAMES},
        "latest": fresh_latest(now), "bots": [bot("4h", now=now), bot("15m", symbol="TRXUSDT", now=now)],
        "market_sync": True,
    }
    return {**observed, **changes}


def keys(checks):
    return {check["key"]: (check["kind"], check["severity"]) for check in checks}


def test_behind_allows_one_bar_plus_grace_per_timeframe():
    for timeframe, grace in streams.GRACE.items():
        step = streams.STEPS[timeframe]
        opened = NOW - 2 * step - grace
        assert not streams.behind(opened, timeframe, NOW)
        assert streams.behind(opened - timedelta(seconds=1), timeframe, NOW)
    assert streams.behind(None, "1m", NOW)


def test_lost_collector_with_rest_fresh_candles_is_telemetry_not_data_loss():
    assert keys(ops_health.evaluate(production_state(), NOW)) == {"collector.heartbeat": ("telemetry", "warning")}
    alive = production_state(collector_heartbeat=NOW - timedelta(seconds=10))
    assert ops_health.evaluate(alive, NOW) == []
    expired = production_state(collector_heartbeat=NOW - ops_health.HEARTBEAT_LIMIT - timedelta(seconds=1))
    [check] = ops_health.evaluate(expired, NOW)
    assert check["detail"]["heartbeat_age_seconds"] == 181 and check["detail"]["candles_fresh"] is True
    # A deployment that never ran the collector has no series rows and no heartbeat: nothing to alert.
    assert ops_health.evaluate(production_state(series={}), NOW) == []


def test_stale_candles_alert_per_timeframe_and_escalate_the_collector_alert():
    # The 04:00 4h bar closed at 08:00; at 08:10 the 08:00 bar it follows should be stored too.
    at = datetime(2026, 12, 21, 12, 10, 1, tzinfo=timezone.utc)
    latest = fresh_latest(at)
    for symbol in ("BTCUSDT", "ETHUSDT"):
        latest[symbol, "4h"] -= timedelta(hours=4)
    checks = ops_health.evaluate(production_state(at, latest=latest), at)
    assert keys(checks) == {"candles.stale.4h": ("data", "critical"), "collector.heartbeat": ("data", "critical")}
    stale = checks[0]
    assert stale["detail"]["symbols"] == ["BTCUSDT", "ETHUSDT"] and stale["detail"]["grace_seconds"] == 600
    # The 4h bot waits on its own stale series: the data alert covers it, not a decision alert.
    behind = production_state(at, latest=latest, bots=[bot("4h", processed=latest["BTCUSDT", "4h"], now=at)])
    assert "bot." not in str(keys(ops_health.evaluate(behind, at)))
    # Inside the grace the late bar is not stale yet.
    early = at - timedelta(seconds=2)
    assert keys(ops_health.evaluate(production_state(early, latest=latest), early)) == {
        "collector.heartbeat": ("telemetry", "warning")}
    # With market sync off and no collector, an empty candle table is expected.
    assert ops_health.evaluate(production_state(series={}, latest={}, market_sync=False, bots=[]), NOW) == []


def test_worker_missing_heartbeat_warns_only_when_cron_is_enabled():
    alive = NOW - timedelta(seconds=10)
    dead = production_state(collector_heartbeat=alive, worker_heartbeat=NOW - timedelta(minutes=4))
    [expired] = ops_health.evaluate(dead, NOW)
    assert (expired["key"], expired["kind"], expired["severity"]) == ("worker.heartbeat", "process", "critical")
    assert expired["detail"]["heartbeat_missing"] is False

    missing = production_state(collector_heartbeat=alive, worker_heartbeat=None)
    [check] = ops_health.evaluate(missing, NOW)
    assert (check["key"], check["kind"], check["severity"]) == ("worker.heartbeat", "process", "warning")
    assert check["detail"]["heartbeat_missing"] is True and check["detail"]["heartbeat_age_seconds"] is None
    assert ops_health.evaluate({**missing, "worker_cron": False}, NOW) == []


def test_backup_heartbeat_alerts_only_when_backup_is_configured():
    alive = NOW - timedelta(seconds=10)
    base = production_state(collector_heartbeat=alive)
    assert ops_health.evaluate({**base, "backup_configured": False, "backup_heartbeat": None}, NOW) == []

    missing = ops_health.evaluate({**base, "backup_configured": True, "backup_heartbeat": None}, NOW)
    assert keys(missing) == {"backup.heartbeat": ("process", "warning")}
    assert missing[0]["detail"]["heartbeat_missing"] is True
    assert missing[0]["detail"]["limit_seconds"] == int(ops_health.BACKUP_LIMIT.total_seconds())

    recent = NOW - ops_health.BACKUP_LIMIT + timedelta(seconds=1)
    assert ops_health.evaluate({**base, "backup_configured": True, "backup_heartbeat": recent}, NOW) == []
    expired = NOW - ops_health.BACKUP_LIMIT - timedelta(seconds=1)
    [check] = ops_health.evaluate({**base, "backup_configured": True, "backup_heartbeat": expired}, NOW)
    assert (check["key"], check["kind"], check["severity"]) == ("backup.heartbeat", "process", "critical")
    assert check["detail"]["heartbeat_missing"] is False
    assert check["detail"]["heartbeat_age_seconds"] == int(ops_health.BACKUP_LIMIT.total_seconds()) + 1


def test_overdue_decision_on_fresh_candles_is_a_worker_failure():
    alive = NOW - timedelta(seconds=10)
    behind = bot("15m", processed=last_closed("15m") - timedelta(minutes=15))
    observed = production_state(collector_heartbeat=alive, bots=[behind])
    closed = last_closed("15m") + timedelta(minutes=15)
    assert ops_health.evaluate(observed, closed + streams.GRACE["15m"]) == []
    [check] = ops_health.evaluate(observed, closed + streams.GRACE["15m"] + timedelta(seconds=1))
    assert (check["key"], check["kind"]) == (f"bot.decision_overdue.{behind['id']}", "decisions")
    assert check["detail"]["newest_open"] == last_closed("15m").isoformat()
    gap = {**observed["series"], ("BTCUSDT", "15m"): "gap"}
    [check] = ops_health.evaluate({**observed, "series": gap}, NOW)
    assert check["kind"] == "data" and check["detail"]["series_gap"] is True


async def with_services(dsn, test):
    engine = create_async_engine(dsn)
    redis = await create_pool(runs.redis_settings())
    try:
        await test(engine, redis)
    finally:
        await redis.aclose()
        await engine.dispose()


async def exercise_telemetry(engine, redis):
    key = streams.stats_key()
    await redis.delete(key, f"{key}:alive")
    try:
        old = datetime.now(timezone.utc) - timedelta(days=3)
        async with engine.begin() as connection:
            await connection.execute(insert(market_series_state), [
                {"exchange": "binance", "market": "spot", "symbol": symbol, "timeframe": timeframe,
                 "status": "live", "last_closed_open_ts": old}
                for symbol in market.SYMBOLS for timeframe in ("15m", "1h", "4h", "1d", "1m", "1w")])
        # Production: a fresh Redis and series rows a collector left behind long ago.
        health = await streams.stream_health(engine, redis)
        assert health["collector"]["connected"] is False and health["collector"]["alive"] is False
        assert health["collector"]["heartbeat_age_seconds"] is None
        # Cursors three days old are stale for every timeframe except 1w, though the rows still say `live`.
        assert health["series"]["live"] == 10 and health["series"]["stale"] == 50
        assert {item["timeframe"] for item in health["series"]["not_live"]} == {"1m", "15m", "1h", "4h", "1d"}
        assert {item["status"] for item in health["series"]["not_live"]} == {"stale"}
        # A killed collector never runs its `finally`: the flag stays 1 after the heartbeat expired.
        await redis.hset(key, mapping={"connected": 1, "heartbeat_ms": int(old.timestamp() * 1000)})
        health = await streams.stream_health(engine, redis)
        assert health["collector"]["connected"] is False and health["collector"]["alive"] is False
        assert health["collector"]["heartbeat_age_seconds"] > 86_400
        await redis.set(f"{key}:alive", 1, ex=60)
        assert (await streams.stream_health(engine, redis))["collector"]["connected"] is True
        # A replacement that renews the heartbeat but cannot connect clears the stale flag first.

        def refuse(_url):
            raise OSError("unreachable")

        service = collector.Collector(engine, None, redis, collector.Config(symbols=("BTCUSDT",), timeframes=("15m",)),
                                      connect=refuse, sleep=lambda _: asyncio.sleep(0))
        await redis.hset(key, mapping={"connected": 1})
        await service.run(max_sessions=1)
        health = await streams.stream_health(engine, redis)
        assert health["collector"]["alive"] is True and health["collector"]["connected"] is False
    finally:
        await redis.delete(key, f"{key}:alive")


@compose
def test_stream_health_counts_heartbeat_and_stale_cursors(replay_database):
    asyncio.run(with_services(replay_database, exercise_telemetry))


async def exercise_lifecycle(engine, redis):
    start = datetime.now(timezone.utc)
    worker = {"key": "worker.heartbeat", "kind": "process", "severity": "critical", "detail": {"age": 200}}
    collector = {"key": "collector.heartbeat", "kind": "telemetry", "severity": "warning", "detail": {}}

    async def alert(key):
        async with engine.connect() as connection:
            return (await connection.execute(select(ops_alerts).where(ops_alerts.c.key == key))).one()

    assert await ops_health.record(engine, [worker, collector], start) == [
        ("opened", "worker.heartbeat", "critical"), ("opened", "collector.heartbeat", "warning")]
    # Repeated failures refresh the open alert without a new transition.
    later = start + timedelta(minutes=1)
    assert await ops_health.record(engine, [{**worker, "detail": {"age": 260}}, collector], later) == []
    row = await alert("worker.heartbeat")
    assert (row.status, row.opened_at, row.last_seen_at, row.detail) == ("open", start, later, {"age": 260})
    assert row.changed_at == start  # a refresh is not a state change
    # A kind/severity change is material even while the incident stays open; otherwise a
    # collector telemetry warning could become critical data loss without Telegram noticing.
    escalated_at = start + timedelta(seconds=90)
    collector = {**collector, "kind": "data", "severity": "critical"}
    assert await ops_health.record(engine, [worker, collector], escalated_at) == [
        ("changed", "collector.heartbeat", "critical")]
    row = await alert("collector.heartbeat")
    assert (row.kind, row.severity, row.opened_at, row.changed_at, row.last_seen_at) == (
        "data", "critical", start, escalated_at, escalated_at)
    assert await ops_health.record(engine, [worker, collector], escalated_at + timedelta(seconds=10)) == []
    # Recovery resolves only what passes.
    assert await ops_health.record(engine, [collector], start + timedelta(minutes=2)) == [
        ("resolved", "worker.heartbeat", "critical")]
    # A relapse inside the window reopens the same incident instead of opening a new one.
    assert await ops_health.record(engine, [worker, collector], start + timedelta(minutes=5)) == [
        ("reopened", "worker.heartbeat", "critical")]
    row = await alert("worker.heartbeat")
    assert (row.status, row.opened_at, row.resolved_at, row.reopen_count) == ("open", start, None, 1)
    assert row.changed_at == start + timedelta(minutes=5)
    await ops_health.record(engine, [], start + timedelta(minutes=6))
    relapse = start + timedelta(minutes=6) + ops_health.REOPEN_WINDOW
    assert await ops_health.record(engine, [worker], relapse) == [("opened", "worker.heartbeat", "critical")]
    row = await alert("worker.heartbeat")
    assert (row.opened_at, row.reopen_count) == (relapse, 0)
    assert (await alert("collector.heartbeat")).status == "resolved"

    # The worker tick beats first, then sweeps; the report re-evaluates on read.
    await redis.delete(ops_health.WORKER_HEARTBEAT_KEY)
    try:
        await ops_health.tick({"engine": engine, "redis": redis})
        report = await ops_health.report(engine, redis, "admin")
        assert "worker.heartbeat" not in {check["key"] for check in report["checks"]}
        assert (await alert("worker.heartbeat")).status == "resolved"
        await ops_health.beat_worker(redis, datetime.now(timezone.utc) - timedelta(minutes=10))
        report = await ops_health.report(engine, redis, "admin")
        assert "worker.heartbeat" in {check["key"] for check in report["checks"]}
        assert {item["key"] for item in report["alerts"]} >= {"worker.heartbeat", "collector.heartbeat"}
        # Bot alerts reach only the bot's owner.
        bot_id = uuid4()
        async with engine.begin() as connection:
            await connection.execute(insert(admins), [{"username": name, "password_hash": "x"} for name in ("old", "new")])
            await connection.execute(insert(paper_bots).values(
                id=bot_id, username="old", name="private", symbol="BTCUSDT", interval="15m",
                strategy="sma_cross", params={}, order_notional_usdt=10, status="stopped"))
        overdue = {"key": f"{ops_health.BOT_KEY}{bot_id}", "kind": "decisions", "severity": "critical",
                   "detail": {"bot": "private"}}
        await ops_health.record(engine, [overdue], datetime.now(timezone.utc))
        assert overdue["key"] in {item["key"] for item in (await ops_health.report(engine, redis, "old"))["alerts"]}
        assert overdue["key"] not in {item["key"] for item in (await ops_health.report(engine, redis, "new"))["alerts"]}
    finally:
        await redis.delete(ops_health.WORKER_HEARTBEAT_KEY)


@compose
def test_alerts_open_once_resolve_and_reopen(replay_database):
    asyncio.run(with_services(replay_database, exercise_lifecycle))


async def exercise_alert_event_snapshot(engine, _redis):
    key = f"ops-sse-test-{uuid4()}"
    opened = datetime.now(timezone.utc)
    escalated = opened + timedelta(minutes=1)
    try:
        async with engine.begin() as connection:
            await connection.execute(insert(ops_alerts).values(
                key=key, kind="telemetry", severity="warning", status="open", detail={},
                opened_at=opened, last_seen_at=opened, changed_at=opened))
        before = await events.snapshot(engine, "admin")
        async with engine.begin() as connection:
            await connection.execute(update(ops_alerts).where(ops_alerts.c.key == key).values(
                kind="data", severity="critical", last_seen_at=escalated, changed_at=escalated))
        after = await events.snapshot(engine, "admin")
        assert before["alerts"][0] == after["alerts"][0]
        assert before["alerts"][1] < after["alerts"][1]
        assert events.changes(before, {**before, "alerts": after["alerts"]}) == ["ops.alert"]
    finally:
        async with engine.begin() as connection:
            await connection.execute(delete(ops_alerts).where(ops_alerts.c.key == key))


@compose
def test_ops_alert_escalation_changes_sse_snapshot(replay_database):
    asyncio.run(with_services(replay_database, exercise_alert_event_snapshot))


def test_stalled_one_minute_bot_alerts_although_candles_keep_arriving():
    alive = NOW - timedelta(seconds=10)
    stalled_at = last_closed("1m") - timedelta(minutes=10)
    stalled = bot("1m", processed=stalled_at, symbol="TRXUSDT")
    [check] = ops_health.evaluate(production_state(collector_heartbeat=alive, bots=[stalled]), NOW)
    assert check["kind"] == "decisions" and check["detail"]["last_decision_open"] == stalled_at.isoformat()
    # One bar behind and still inside the grace is not an alert.
    late = bot("1m", processed=last_closed("1m") - timedelta(minutes=1), symbol="TRXUSDT")
    assert ops_health.evaluate(production_state(collector_heartbeat=alive, bots=[late]), NOW) == []


def test_unknown_redis_consumer_lag_counts_as_undelivered_entries():
    unknown = ops_health.stream_group_metrics({"lag": None, "pending": 2}, entries=7)
    assert unknown == {"lag": 7, "pending": 2, "lag_unknown": True}
    assert ops_health.stream_group_metrics({"lag": 3, "pending": 2}, entries=7) == {
        "lag": 3, "pending": 2, "lag_unknown": False}
    assert ops_health.stream_group_metrics(None, entries=7) == {
        "lag": 7, "pending": 0, "lag_unknown": False}


def test_stream_lag_and_outbox_backlog_alert_before_bots_depend_on_stream():
    alive = NOW - timedelta(seconds=10)
    stream = {
        "entries": 30_000, "consumer_group": streams.MONITOR_GROUP, "consumer_lag": 501, "consumer_pending": 0,
        "outbox_unpublished": 101, "oldest_unpublished": NOW - timedelta(minutes=8), "reconnects": 357,
    }
    checks = ops_health.evaluate(production_state(collector_heartbeat=alive, stream=stream), NOW)
    assert keys(checks) == {
        "stream.consumer_lag": ("telemetry", "warning"),
        "stream.outbox_backlog": ("telemetry", "warning"),
    }
    lag, outbox = checks
    assert lag["detail"]["reconnects"] == 357 and lag["detail"]["lag_threshold"] == 500
    assert lag["detail"]["consumer_group"] == streams.MONITOR_GROUP
    assert outbox["detail"]["oldest_unpublished_age_seconds"] == 480
    # Once bots consume the stream, the same backlog is a process outage rather than telemetry.
    checks = ops_health.evaluate(production_state(
        collector_heartbeat=alive, stream={**stream, "consumer_group": streams.BOTS_GROUP}, bots_stream=True), NOW)
    assert keys(checks) == {
        "stream.consumer_lag": ("process", "critical"),
        "stream.outbox_backlog": ("process", "critical"),
    }
    quiet = {**stream, "consumer_lag": 500, "outbox_unpublished": 100,
             "oldest_unpublished": NOW - timedelta(minutes=5)}
    assert ops_health.evaluate(production_state(collector_heartbeat=alive, stream=quiet), NOW) == []


def test_dead_letter_alerts_follow_the_active_decision_group():
    alive = NOW - timedelta(seconds=10)
    stream = {
        "entries": 10, "consumer_group": streams.MONITOR_GROUP, "consumer_lag": 0, "consumer_pending": 0,
        "outbox_unpublished": 0, "monitor_dead_letters": 1, "bots_dead_letters": 2,
    }
    checks = ops_health.evaluate(production_state(collector_heartbeat=alive, stream=stream), NOW)
    assert keys(checks) == {f"stream.dead_letters.{streams.MONITOR_GROUP}": ("telemetry", "warning")}
    assert checks[0]["detail"]["dead_letter_count"] == 1

    stream = {**stream, "consumer_group": streams.BOTS_GROUP}
    checks = ops_health.evaluate(production_state(
        collector_heartbeat=alive, stream=stream, bots_stream=True), NOW)
    assert keys(checks) == {
        f"stream.dead_letters.{streams.MONITOR_GROUP}": ("telemetry", "warning"),
        f"stream.dead_letters.{streams.BOTS_GROUP}": ("process", "critical"),
    }
    assert {check["detail"]["dead_letter_count"] for check in checks} == {1, 2}


async def exercise_stream_observation(engine, redis):
    stream = paper.stream_for(*streams.SOURCE)
    dead_ids = [f"ops-dead-{uuid4()}", f"ops-dead-{uuid4()}"]
    await redis.delete(stream)
    try:
        async with engine.begin() as connection:
            await connection.execute(insert(candle_dead_letters), [
                {"stream": stream, "consumer_group": streams.MONITOR_GROUP, "message_id": dead_ids[0],
                 "event_id": None, "error_code": "test", "deliveries": 3},
                {"stream": stream, "consumer_group": streams.BOTS_GROUP, "message_id": dead_ids[1],
                 "event_id": None, "error_code": "test", "deliveries": 3},
            ])
        await redis.xgroup_create(stream, streams.MONITOR_GROUP, id="0-0", mkstream=True)
        pipeline = redis.pipeline(transaction=False)
        for index in range(501):
            pipeline.xadd(stream, {"type": paper.EVENT_TYPE, "event_id": str(uuid4()), "seq": index})
        await pipeline.execute()
        observed = await ops_health.observe(engine, redis, datetime.now(timezone.utc))
        assert observed["worker_cron"] is False
        assert observed["backup_configured"] is False
        assert observed["stream"]["entries"] == 501
        assert observed["stream"]["consumer_group"] == streams.MONITOR_GROUP
        assert observed["stream"]["consumer_lag"] == 501
        assert observed["stream"]["bots_consumer_lag"] == 501  # a missing group has never consumed the entries
        assert observed["stream"]["monitor_dead_letters"] == 1
        assert observed["stream"]["bots_dead_letters"] == 1
        checks = ops_health.evaluate(observed, datetime.now(timezone.utc))
        assert "stream.consumer_lag" in keys(checks)
        assert keys(checks)[f"stream.dead_letters.{streams.MONITOR_GROUP}"] == ("telemetry", "warning")
        assert f"stream.dead_letters.{streams.BOTS_GROUP}" not in keys(checks)

        # Redis reports lag=NULL when the group cursor cannot be compared with the stream.
        # That unknown state must remain visible instead of being read as zero backlog.
        await redis.xgroup_setid(stream, streams.MONITOR_GROUP, "9999999999999-0")
        observed = await ops_health.observe(engine, redis, datetime.now(timezone.utc))
        assert observed["stream"]["consumer_lag"] == 501
        assert observed["stream"]["consumer_lag_unknown"] is True
        assert "stream.consumer_lag" in keys(ops_health.evaluate(observed, datetime.now(timezone.utc)))
        await redis.xgroup_setid(stream, streams.MONITOR_GROUP, "0-0")

        await redis.xgroup_create(stream, streams.BOTS_GROUP, id="0-0")
        unread = await redis.xreadgroup(streams.BOTS_GROUP, "ops-test", {stream: ">"}, count=501)
        for _, messages in unread:
            for message_id, _ in messages:
                await redis.xack(stream, streams.BOTS_GROUP, message_id)
        environ["QT_BOTS_SOURCE"] = "stream"
        try:
            observed = await ops_health.observe(engine, redis, datetime.now(timezone.utc))
            assert observed["stream"]["consumer_group"] == streams.BOTS_GROUP
            assert observed["stream"]["consumer_lag"] == 0
            assert observed["stream"]["monitor_consumer_lag"] == 501
            check_keys = keys(ops_health.evaluate(observed, datetime.now(timezone.utc)))
            assert "stream.consumer_lag" not in check_keys
            assert check_keys[f"stream.dead_letters.{streams.MONITOR_GROUP}"] == ("telemetry", "warning")
            assert check_keys[f"stream.dead_letters.{streams.BOTS_GROUP}"] == ("process", "critical")
            await redis.xgroup_destroy(stream, streams.BOTS_GROUP)
            observed = await ops_health.observe(engine, redis, datetime.now(timezone.utc))
            assert observed["stream"]["consumer_lag"] == 501
            assert keys(ops_health.evaluate(observed, datetime.now(timezone.utc)))["stream.consumer_lag"] == ("process", "critical")
        finally:
            environ.pop("QT_BOTS_SOURCE", None)

        backup_ms = int((datetime.now(timezone.utc) - timedelta(hours=2)).timestamp() * 1000)
        await redis.set(ops_health.BACKUP_HEARTBEAT_KEY, backup_ms)
        environ["QT_BACKUP_S3_BUCKET"] = "backup-bucket"
        try:
            observed = await ops_health.observe(engine, redis, datetime.now(timezone.utc))
            assert observed["backup_configured"] is True
            assert int(observed["backup_heartbeat"].timestamp() * 1000) == backup_ms
        finally:
            environ.pop("QT_BACKUP_S3_BUCKET", None)
            await redis.delete(ops_health.BACKUP_HEARTBEAT_KEY)
    finally:
        async with engine.begin() as connection:
            await connection.execute(delete(candle_dead_letters).where(
                candle_dead_letters.c.message_id.in_(dead_ids)))
        await redis.delete(stream)


@compose
def test_observe_reads_redis_stream_consumer_lag(replay_database):
    asyncio.run(with_services(replay_database, exercise_stream_observation))
