import asyncio
import json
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
TIMEFRAMES = ("1m", "15m", "1h", "4h", "1d", "1w")
LIVE_TTLS = {"depth": 2, "trades": 2, "ticker": 5}
LIVE_ENDPOINTS = {"depth": "depth", "trades": "trades", "ticker": "ticker/24hr"}
logger = logging.getLogger(__name__)


class MarketDataUnavailable(Exception):
    pass


def base_asset(symbol: str) -> str:
    return symbol.removesuffix(QUOTE_ASSET)


def parse_taker_buy_volume(value, volume: Decimal) -> Decimal | None:
    if value is None or not volume.is_finite() or volume < 0:
        return None
    try:
        taker_buy_volume = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    if (
        not taker_buy_volume.is_finite()
        or taker_buy_volume < 0
        or taker_buy_volume > volume
    ):
        return None
    return taker_buy_volume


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
            taker_buy_volume = parse_taker_buy_volume(row[9], volume) if len(row) >= 10 else None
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
                "taker_buy_volume": taker_buy_volume,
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
    start_ms: int | None = None,
    end_ms: int | None = None,
):
    root = (base_url or environ.get("QT_BINANCE_API_URL", DEFAULT_API_URL)).rstrip("/")
    params = {"symbol": symbol, "interval": interval, "limit": limit}
    if start_ms is not None:
        params["startTime"] = start_ms
    if end_ms is not None:
        params["endTime"] = end_ms
    response = await client.get(
        f"{root}/api/v3/klines",
        params=params,
        timeout=10.0,
    )
    response.raise_for_status()
    return response.json()


async def fetch_funding(
    client: httpx.AsyncClient,
    symbol: str,
    start_ms: int,
    end_ms: int | None = None,
    limit: int = 1000,
):
    params = {"symbol": symbol, "startTime": start_ms, "limit": limit}
    if end_ms is not None:
        params["endTime"] = end_ms
    response = await client.get(
        "https://fapi.binance.com/fapi/v1/fundingRate",
        params=params,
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
            update_fields = (
                "open", "high", "low", "close", "volume", "taker_buy_volume", "is_closed",
            )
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


def _plain_decimal(value) -> str:
    number = Decimal(str(value))
    if not number.is_finite():
        raise ValueError("invalid decimal")
    return format(number, "f")


def _normalize_live_data(kind: str, symbol: str, payload):
    if kind == "depth":
        bids = [[_plain_decimal(row[0]), _plain_decimal(row[1])] for row in payload["bids"]]
        asks = [[_plain_decimal(row[0]), _plain_decimal(row[1])] for row in payload["asks"]]
        return {"symbol": symbol, "last_update_id": int(payload["lastUpdateId"]), "bids": bids, "asks": asks}
    if kind == "trades":
        return {
            "symbol": symbol,
            "trades": [
                {
                    "id": int(row["id"]),
                    "price": _plain_decimal(row["price"]),
                    "qty": _plain_decimal(row["qty"]),
                    "time": int(row["time"]),
                    "side": "SELL" if row["isBuyerMaker"] else "BUY",
                }
                for row in payload
            ],
        }
    return {
        "symbol": symbol,
        "last_price": _plain_decimal(payload["lastPrice"]),
        "price_change": _plain_decimal(payload["priceChange"]),
        "price_change_pct": _plain_decimal(payload["priceChangePercent"]),
        "high": _plain_decimal(payload["highPrice"]),
        "low": _plain_decimal(payload["lowPrice"]),
        "volume": _plain_decimal(payload["volume"]),
        "quote_volume": _plain_decimal(payload["quoteVolume"]),
    }


async def _cached_market_data(redis, key: str):
    try:
        value = await redis.get(key)
        return json.loads(value) if value is not None else None
    except Exception:
        return None


async def live_market_data(client: httpx.AsyncClient, redis, kind: str, symbol: str, limit: int | None = None):
    key = f"qt:mkt:{kind}:{symbol}"
    cached = await _cached_market_data(redis, key)
    if cached is not None:
        data = cached
    else:
        root = environ.get("QT_BINANCE_API_URL", DEFAULT_API_URL).rstrip("/")
        params = {"symbol": symbol}
        if kind == "depth":
            params["limit"] = 50
        elif kind == "trades":
            params["limit"] = 100
        try:
            response = await client.get(f"{root}/api/v3/{LIVE_ENDPOINTS[kind]}", params=params)
            response.raise_for_status()
            data = _normalize_live_data(kind, symbol, response.json())
        except (httpx.HTTPError, InvalidOperation, KeyError, TypeError, ValueError, IndexError):
            cached = await _cached_market_data(redis, key)
            if cached is None:
                raise MarketDataUnavailable from None
            data = cached
        else:
            try:
                await redis.set(key, json.dumps(data, separators=(",", ":")), ex=LIVE_TTLS[kind])
            except Exception:
                pass
    if kind == "depth" and limit is not None:
        return {**data, "bids": data["bids"][:limit], "asks": data["asks"][:limit]}
    if kind == "trades" and limit is not None:
        return {**data, "trades": data["trades"][-limit:]}
    return data
