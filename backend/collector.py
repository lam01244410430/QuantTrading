"""Persistent Binance Spot kline collector.

One combined WebSocket carries every `<symbol>@kline_<timeframe>` stream. A bar
is closed only when the exchange says so (`k.x`); the local clock never closes
one. Each series keeps a cursor (the last closed bar that was emitted) and only
advances it one step at a time, so a missing bar pauses the series, repairs it
over REST and then replays the buffered WebSocket messages in order.
"""
import argparse
import asyncio
import json
import logging
import random
import signal
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from os import environ
from uuid import uuid4

import httpx
from arq import create_pool
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert

from . import market, ops_health, paper, runs, streams
from .candle_store import save_candle, save_history
from .database import candles, create_engine, market_series_state
from .streams import SOURCE, STEPS

DEFAULT_WS_URL = "wss://data-stream.binance.vision/stream"
SEED_BARS = 500
PAGE_BARS = 1000
BUFFER_BARS = 2000
ALIVE_TTL = 60
SOURCE_KEY = {"exchange": SOURCE[0], "market": SOURCE[1]}
logger = logging.getLogger(__name__)


def env_int(name, default):
    value = int(environ.get(name, default))
    if value < 0:
        raise ValueError(f"{name} must not be negative")
    return value


@dataclass
class Config:
    ws_url: str = DEFAULT_WS_URL
    symbols: tuple = market.SYMBOLS
    timeframes: tuple = market.TIMEFRAMES
    outbox_timeframes: frozenset = frozenset({"15m", "1h", "4h", "1d"})
    open_bar_flush_ms: int = 1000
    retention_hours: int = 72
    max_entries: int = 100_000
    outbox_retention_days: int = 30
    gap_retry_seconds: int = 300
    republish_seconds: int = 900
    reconnect_stable_seconds: int = 60
    bots_stream: bool = False

    @classmethod
    def from_env(cls):
        outbox = frozenset(
            name for name in environ.get("QT_STREAM_OUTBOX_TIMEFRAMES", "15m,1h,4h,1d").split(",") if name
        )
        if not outbox <= set(market.TIMEFRAMES):
            raise ValueError("QT_STREAM_OUTBOX_TIMEFRAMES has an unsupported timeframe")
        return cls(
            ws_url=environ.get("QT_BINANCE_WS_URL", DEFAULT_WS_URL),
            bots_stream=environ.get("QT_BOTS_SOURCE", "cron") == "stream",
            outbox_timeframes=outbox,
            open_bar_flush_ms=env_int("QT_COLLECTOR_OPEN_BAR_FLUSH_MS", 1000),
            retention_hours=env_int("QT_STREAM_RETENTION_HOURS", 72),
            max_entries=env_int("QT_STREAM_MAX_ENTRIES", 100_000),
            outbox_retention_days=env_int("QT_OUTBOX_RETENTION_DAYS", 30),
            gap_retry_seconds=env_int("QT_COLLECTOR_GAP_RETRY_SECONDS", 300),
            republish_seconds=env_int("QT_STREAM_REPUBLISH_SECONDS", 900),
            reconnect_stable_seconds=env_int("QT_COLLECTOR_RECONNECT_STABLE_SECONDS", 60),
        )


@dataclass
class Series:
    symbol: str
    timeframe: str
    status: str = "backfilling"
    cursor: datetime | None = None
    buffer: dict = field(default_factory=dict)
    pending_open: dict | None = None
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    task: asyncio.Task | None = None

    @property
    def key(self):
        return {**SOURCE_KEY, "symbol": self.symbol, "timeframe": self.timeframe}


def stream_url(config):
    names = "/".join(f"{symbol.lower()}@kline_{timeframe}" for symbol in config.symbols for timeframe in config.timeframes)
    return f"{config.ws_url}?streams={names}"


def parse_kline(raw, symbols, timeframes):
    """Return a candle row from a combined-stream kline message, or None for anything else."""
    try:
        data = json.loads(raw)["data"]
        if data["e"] != "kline":
            return None
        kline = data["k"]
        symbol, timeframe, closed = kline["s"], kline["i"], kline["x"]
        if symbol not in symbols or timeframe not in timeframes or not isinstance(closed, bool):
            return None
        open_, high, low, close, volume = (Decimal(str(kline[name])) for name in "ohlcv")
        if any(not value.is_finite() or value < 0 for value in (open_, high, low, close, volume)) or high < low:
            return None
        taker_buy_volume = market.parse_taker_buy_volume(kline.get("V"), volume)
        return {
            **SOURCE_KEY, "symbol": symbol, "timeframe": timeframe,
            "open_ts": datetime.fromtimestamp(int(kline["t"]) / 1000, timezone.utc),
            "open": open_, "high": high, "low": low, "close": close, "volume": volume,
            "taker_buy_volume": taker_buy_volume,
            "is_closed": closed, "signal": 0,
        }
    except (InvalidOperation, KeyError, OverflowError, OSError, TypeError, ValueError):
        return None


class Collector:
    def __init__(self, engine, http, redis, config=None, *, connect=None, sleep=asyncio.sleep):
        self.engine, self.http, self.redis = engine, http, redis
        self.config = config or Config()
        self.connect = connect
        self.sleep = sleep
        self.series = {
            (symbol, timeframe): Series(symbol, timeframe)
            for symbol in self.config.symbols for timeframe in self.config.timeframes
        }
        self.stats = streams.stats_key()
        self.last_message = 0.0
        self.rest = asyncio.Semaphore(5)

    async def load_state(self):
        """Resume each cursor from its state row, or from the newest closed candle already stored."""
        async with self.engine.connect() as connection:
            saved = {(row.symbol, row.timeframe): row.last_closed_open_ts for row in await connection.execute(
                select(market_series_state).where(streams.of_source(market_series_state, SOURCE)))}
            stored = {(row.symbol, row.timeframe): row.last for row in await connection.execute(select(
                candles.c.symbol, candles.c.timeframe, func.max(candles.c.open_ts).label("last"),
            ).where(streams.of_source(candles, SOURCE), candles.c.is_closed.is_(True))
                .group_by(candles.c.symbol, candles.c.timeframe))}
        for key, series in self.series.items():
            series.cursor = saved.get(key) or stored.get(key)

    async def set_state(self, connection, series, status):
        values = {"status": status, "last_closed_open_ts": series.cursor, "updated_at": func.now()}
        await connection.execute(insert(market_series_state).values(**series.key, **values).on_conflict_do_update(
            index_elements=["exchange", "market", "symbol", "timeframe"], set_=values,
        ))
        series.status = status

    async def close_bar(self, connection, series, candle):
        emit = series.timeframe in self.config.outbox_timeframes
        await save_candle(connection, candle, emit=emit)
        series.cursor = candle["open_ts"]

    async def apply(self, series, candle):
        """Apply one bar to a live series. Returns False when a gap paused the series."""
        cursor, step = series.cursor, STEPS[series.timeframe]
        if (candle["is_closed"] and series.pending_open is not None
                and series.pending_open["open_ts"] <= candle["open_ts"]):
            series.pending_open = None
        if cursor is not None and candle["open_ts"] <= cursor:
            return True
        if not candle["is_closed"]:
            # Open bars are mutable previews, not evidence. Keep only the newest one in memory
            # so websocket reads never wait on PostgreSQL; a separate loop persists them in batches.
            series.pending_open = candle
            return True
        if cursor is not None and candle["open_ts"] > cursor + step:
            series.status = "backfilling"
            self.buffer(series, candle)
            return False
        previous = series.cursor
        try:
            async with self.engine.begin() as connection:
                await self.close_bar(connection, series, candle)
                await self.set_state(connection, series, "live")
        except BaseException:
            series.cursor = previous
            raise
        return True

    def buffer(self, series, candle):
        series.buffer[candle["open_ts"]] = candle
        while len(series.buffer) > BUFFER_BARS:
            del series.buffer[min(series.buffer)]

    async def flush_open_bars(self):
        """Persist the newest pending open bar of every series in one transaction."""
        pending = []
        for series in self.series.values():
            async with series.lock:
                if series.pending_open is not None:
                    pending.append((series, series.pending_open))
                    series.pending_open = None
        if not pending:
            return 0
        try:
            async with self.engine.begin() as connection:
                for _, candle in pending:
                    await save_candle(connection, candle)
        except asyncio.CancelledError:
            raise
        except Exception:
            for series, candle in pending:
                async with series.lock:
                    if series.pending_open is None:
                        series.pending_open = candle
            raise
        return len(pending)

    async def flush_open_loop(self):
        interval = max(self.config.open_bar_flush_ms, 1) / 1000
        while True:
            try:
                await self.flush_open_bars()
            except asyncio.CancelledError:
                raise
            except Exception as error:
                logger.warning("Open-bar flush failed error=%s detail=%s", type(error).__name__, str(error))
            await self.sleep(interval)

    async def handle(self, raw):
        candle = parse_kline(raw, self.config.symbols, self.config.timeframes)
        if candle is None:
            return
        self.last_message = time.time()
        series = self.series[candle["symbol"], candle["timeframe"]]
        async with series.lock:
            if series.status != "live":
                self.buffer(series, candle)
            elif not await self.apply(series, candle):
                self.start_backfill(series)

    def start_backfill(self, series):
        if series.task is None or series.task.done():
            series.task = asyncio.create_task(self.backfill_until_live(series))

    async def backfill_until_live(self, series):
        delay = 1
        while True:
            try:
                if await self.backfill(series) or series.status == "gap":
                    return
            except asyncio.CancelledError:
                raise
            except Exception as error:
                logger.warning(
                    "Backfill failed symbol=%s interval=%s status=%s",
                    series.symbol, series.timeframe, market._failure_status(error),
                )
            await self.sleep(delay)
            delay = min(delay * 2, 60)

    async def fetch(self, series, limit, start=None):
        async with self.rest:
            rows = await market.fetch_klines(
                self.http, series.symbol, series.timeframe, limit,
                start_ms=int(start.timestamp() * 1000) if start is not None else None,
            )
        parsed, skipped = market.parse_klines(rows, series.symbol, series.timeframe, now_ms=0)
        if skipped:
            raise ValueError("invalid kline row")
        return sorted(parsed, key=lambda row: row["open_ts"])

    async def backfill(self, series):
        """Repair the series over REST, then replay buffered messages. True once the series is live.

        A REST bar counts as closed only when the exchange returned a later bar
        after it, so the newest bar of the last page stays open.
        """
        step = STEPS[series.timeframe]
        # A known gap stays `gap` until the repair page arrives, so orders and bots keep waiting.
        if series.status != "gap":
            async with self.engine.begin() as connection:
                await self.set_state(connection, series, "backfilling")
        if series.cursor is None:
            rows = await self.fetch(series, SEED_BARS)
            for row in rows[:-1]:
                row["is_closed"] = True
            try:
                async with self.engine.begin() as connection:
                    await save_history(connection, rows)
                    if len(rows) > 1:
                        series.cursor = rows[-2]["open_ts"]
                    await self.set_state(connection, series, "backfilling")
            except BaseException:
                series.cursor = None
                raise
        else:
            while True:
                rows = await self.fetch(series, PAGE_BARS, series.cursor + step)
                closed, newest = rows[:-1], rows[-1:]
                for row in closed:
                    row["is_closed"] = True
                previous, repaired, hole = series.cursor, 0, False
                try:
                    async with self.engine.begin() as connection:
                        for index, row in enumerate(closed):
                            if row["open_ts"] != series.cursor + step:
                                hole = True
                                await save_history(connection, closed[index:])
                                break
                            await self.close_bar(connection, series, row)
                            repaired += 1
                        await save_history(connection, newest)
                        await self.set_state(connection, series, "gap" if hole else "backfilling")
                except BaseException:
                    series.cursor = previous
                    raise
                if repaired:
                    await self.redis.hincrby(self.stats, "bars_repaired", repaired)
                if hole:
                    logger.error(
                        "Unrepaired gap symbol=%s interval=%s after=%s",
                        series.symbol, series.timeframe, series.cursor.isoformat(),
                    )
                    return False
                if len(rows) < PAGE_BARS:
                    break
        async with series.lock:
            if (series.pending_open is not None and series.cursor is not None
                    and series.pending_open["open_ts"] <= series.cursor):
                series.pending_open = None
            pending, series.buffer = sorted(series.buffer.items()), {}
            series.status = "live"
            for index, (_, candle) in enumerate(pending):
                if not await self.apply(series, candle):
                    for _, later in pending[index + 1:]:
                        self.buffer(series, later)
                    return False
            if series.status == "live":
                async with self.engine.begin() as connection:
                    await self.set_state(connection, series, "live")
        return True

    async def session(self, socket):
        """Backfill every series on a fresh connection while buffering its messages."""
        try:
            await self.redis.hset(self.stats, mapping={"connected": 1})
            for series in self.series.values():
                async with series.lock:
                    series.status = "backfilling"
                self.start_backfill(series)
            async for raw in socket:
                await self.handle(raw)
        finally:
            await self.stop_backfills()
            await self.redis.hset(self.stats, mapping={"connected": 0})

    async def stop_backfills(self):
        tasks = [series.task for series in self.series.values() if series.task and not series.task.done()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def wait_backfills(self):
        await asyncio.gather(*(series.task for series in self.series.values() if series.task))

    async def run(self, *, max_sessions=None):
        """Keep one connection open, reconnecting with jittered exponential backoff (1 s to 60 s)."""
        # A killed predecessor never cleared its flag; this process is not connected until `session` says so.
        await self.redis.hset(self.stats, mapping={"connected": 0})
        await self.load_state()
        connect = self.connect or default_connect
        delay, sessions = 1.0, 0
        while max_sessions is None or sessions < max_sessions:
            connected_at = time.monotonic()
            error_type, error_detail = "ConnectionClosed", "socket ended"
            try:
                async with connect(stream_url(self.config)) as socket:
                    await self.session(socket)
            except asyncio.CancelledError:
                raise
            except Exception as error:
                error_type, error_detail = type(error).__name__, str(error)
            uptime = time.monotonic() - connected_at
            sessions += 1
            await self.redis.hincrby(self.stats, "reconnects", 1)
            stable = uptime >= self.config.reconnect_stable_seconds
            sleep_delay = 1.0 if stable else delay
            if stable:
                delay = 1.0
            else:
                delay = min(delay * 2, 60.0)
            logger.warning(
                "Market stream disconnected error=%s detail=%s uptime=%.3f next_backoff=%.3f",
                error_type, error_detail, uptime, sleep_delay,
            )
            if max_sessions is None or sessions < max_sessions:
                await self.sleep(sleep_delay * random.uniform(0.5, 1.0))

    async def retry_gaps(self):
        for series in self.series.values():
            if series.status == "gap":
                self.start_backfill(series)

    async def maintain(self, *, interval=10):
        """Heartbeat, retention, the per-minute stream-health log line and ops alert sweep."""
        stream, tick = paper.stream_for(*SOURCE), 0
        while True:
            try:
                await self.redis.set(f"{self.stats}:alive", 1, ex=ALIVE_TTL)
                await self.redis.hset(self.stats, mapping={"heartbeat_ms": int(time.time() * 1000)})
                if self.last_message:
                    await self.redis.hset(self.stats, mapping={"last_message_ms": int(self.last_message * 1000)})
                if tick % 6 == 0:
                    await streams.trim_stream(
                        self.redis, stream, self.config.retention_hours * 3600, expected_groups=self.groups)
                    await streams.prune_outbox(
                        self.engine, self.config.outbox_retention_days, groups=self.groups)
                    health = await streams.stream_health(
                        self.engine, self.redis, max_entries=self.config.max_entries)
                    level = logging.WARNING if health["redis"]["over_max_entries"] or health["series"]["gap"] \
                        else logging.INFO
                    logger.log(level, "stream_health %s", json.dumps(health, separators=(",", ":")))
                    await ops_health.sweep(self.engine, self.redis)
                if tick and tick % max(self.config.gap_retry_seconds // interval, 1) == 0:
                    await self.retry_gaps()
            except asyncio.CancelledError:
                raise
            except Exception as error:
                logger.warning("Collector maintenance failed error=%s", type(error).__name__)
            tick += 1
            await self.sleep(interval)

    @property
    def groups(self):
        return (streams.MONITOR_GROUP, streams.BOTS_GROUP) if self.config.bots_stream else (streams.MONITOR_GROUP,)

    async def deliver(self, consumer):
        """Relay exchange outbox rows and run the consumer groups (monitor, and bots when enabled)."""
        republish_seconds = max(self.config.republish_seconds, 1)
        next_republish = time.monotonic() + republish_seconds
        while True:
            try:
                moved = await streams.relay_pending(
                    self.engine, self.redis, max_entries=self.config.max_entries)
                moved += await streams.consume_monitor(self.engine, self.redis, consumer)
                if self.config.bots_stream:
                    moved += await streams.consume_bots(self.engine, self.redis, consumer)
                now = time.monotonic()
                if now >= next_republish:
                    next_republish = now + republish_seconds
                    moved += await streams.republish_stale(
                        self.engine, self.redis, groups=self.groups, ack_timeout=republish_seconds,
                        max_entries=self.config.max_entries,
                    )
            except asyncio.CancelledError:
                raise
            except Exception as error:
                logger.warning("Stream delivery failed error=%s", type(error).__name__)
                moved = 0
            if not moved:
                await self.sleep(0.5)


def default_connect(url):
    from websockets.asyncio.client import connect

    return connect(url, open_timeout=10, close_timeout=2, max_size=2**20)


async def accept_gaps(engine):
    """Operator action: restart `gap` series from the newest stored closed candle."""
    async with engine.begin() as connection:
        result = await connection.execute(delete(market_series_state).where(
            streams.of_source(market_series_state, SOURCE), market_series_state.c.status == "gap"))
    return result.rowcount


async def main(args):
    redis = await create_pool(runs.redis_settings())
    try:
        if args.check:
            return 0 if await redis.exists(f"{streams.stats_key()}:alive") else 1
        engine = create_engine()
        try:
            if args.accept_gaps:
                print(json.dumps({"accepted_gap_series": await accept_gaps(engine)}))
                return 0
            async with httpx.AsyncClient(timeout=10.0) as http:
                collector = Collector(engine, http, redis, Config.from_env())
                tasks = [asyncio.ensure_future(job) for job in (
                    collector.run(), collector.maintain(), collector.flush_open_loop(),
                    collector.deliver(f"collector-{uuid4()}"),
                )]
                loop = asyncio.get_running_loop()
                for name in (signal.SIGTERM, signal.SIGINT):
                    loop.add_signal_handler(name, lambda: [task.cancel() for task in tasks])
                try:
                    await asyncio.gather(*tasks)
                except asyncio.CancelledError:
                    pass
                finally:
                    for task in tasks:
                        task.cancel()
                    await asyncio.gather(*tasks, return_exceptions=True)
                    await collector.stop_backfills()
            return 0
        finally:
            await engine.dispose()
    finally:
        await redis.aclose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Collect Binance Spot klines over one combined WebSocket.")
    parser.add_argument("--check", action="store_true", help="exit 0 when a collector heartbeat exists")
    parser.add_argument("--accept-gaps", action="store_true", help="restart series left in the gap state")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    raise SystemExit(asyncio.run(main(parser.parse_args())))
