import asyncio
import logging
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from os import environ

import httpx
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError

from .database import candle_identity, candles

SYMBOLS = (
    "BTCUSDT", "ETHUSDT", "BNBUSDT", "SOLUSDT", "XRPUSDT",
    "DOGEUSDT", "ADAUSDT", "TRXUSDT", "LINKUSDT", "AVAXUSDT",
)
QUOTE_ASSET = "USDT"
EXCHANGE = "binance"
MARKET = "spot"
DEFAULT_API_URL = "https://data-api.binance.vision"
TIMEFRAMES = ("15m", "1d")
logger = logging.getLogger(__name__)


def base_asset(symbol: str) -> str:
    return symbol.removesuffix(QUOTE_ASSET)


def parse_klines(rows, symbol: str, interval: str, *, now_ms: int | None = None) -> tuple[list[dict], int]:
    if not isinstance(rows, list):
        raise ValueError("invalid kline response")
    current_ms = now_ms if now_ms is not None else int(datetime.now(timezone.utc).timestamp() * 1000)
    parsed = []
    skipped = 0
    for row in rows:
        try:
            if not isinstance(row, (list, tuple)) or len(row) < 7:
                raise ValueError
            open_ms = int(row[0])
            close_ms = int(row[6])
            if open_ms < 0 or close_ms < open_ms:
                raise ValueError
            open_, high, low, close, volume = (Decimal(str(row[index])) for index in range(1, 6))
            values = (open_, high, low, close, volume)
            if any(not value.is_finite() or value < 0 for value in values) or high < low:
                raise ValueError
            parsed.append({
                "exchange": EXCHANGE,
                "market": MARKET,
                "symbol": symbol,
                "timeframe": interval,
                "open_ts": datetime.fromtimestamp(open_ms / 1000, timezone.utc),
                "open": open_,
                "high": high,
                "low": low,
                "close": close,
                "volume": volume,
                "is_closed": close_ms < current_ms,
                "signal": 0,
            })
        except (InvalidOperation, OverflowError, OSError, TypeError, ValueError):
            skipped += 1
    return parsed, skipped


async def fetch_klines(
    client: httpx.AsyncClient,
    symbol: str,
    interval: str,
    limit: int,
    *,
    base_url: str | None = None,
):
    root = (base_url or environ.get("QT_BINANCE_API_URL", DEFAULT_API_URL)).rstrip("/")
    response = await client.get(
        f"{root}/api/v3/klines",
        params={"symbol": symbol, "interval": interval, "limit": limit},
        timeout=10.0,
    )
    response.raise_for_status()
    return response.json()


def _failure_status(error: Exception) -> str:
    if isinstance(error, httpx.HTTPStatusError):
        return str(error.response.status_code)
    if isinstance(error, httpx.RequestError):
        return "unavailable"
    if isinstance(error, SQLAlchemyError):
        return "database_error"
    return "invalid_response"


async def _sync_series(engine, client: httpx.AsyncClient, symbol: str, interval: str, now_ms: int | None) -> int:
    try:
        async with engine.connect() as connection:
            count = await connection.scalar(select(func.count()).select_from(candles).where(
                candles.c.exchange == EXCHANGE,
                candles.c.market == MARKET,
                candles.c.symbol == symbol,
                candles.c.timeframe == interval,
            ))
        rows = await fetch_klines(client, symbol, interval, 500 if not count else 3)
        parsed, skipped = parse_klines(rows, symbol, interval, now_ms=now_ms)
        if skipped:
            logger.info("Market rows skipped symbol=%s interval=%s count=%s", symbol, interval, skipped)
        if parsed:
            statement = insert(candles).values(parsed)
            update_fields = ("open", "high", "low", "close", "volume", "is_closed")
            statement = statement.on_conflict_do_update(
                index_elements=[getattr(candles.c, name) for name in candle_identity],
                set_={name: getattr(statement.excluded, name) for name in update_fields},
                where=candles.c.is_closed.is_(False),
            )
            async with engine.begin() as connection:
                await connection.execute(statement)
        return skipped
    except Exception as error:
        logger.warning(
            "Market sync failed symbol=%s interval=%s status=%s",
            symbol,
            interval,
            _failure_status(error),
        )
        return 0


async def sync_market(engine, client: httpx.AsyncClient, *, now_ms: int | None = None) -> int:
    semaphore = asyncio.Semaphore(5)

    async def sync_one(symbol: str, interval: str) -> int:
        async with semaphore:
            return await _sync_series(engine, client, symbol, interval, now_ms)

    results = await asyncio.gather(*(
        sync_one(symbol, interval)
        for symbol in SYMBOLS
        for interval in TIMEFRAMES
    ))
    return sum(results)
