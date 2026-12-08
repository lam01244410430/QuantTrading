import asyncio
from decimal import Decimal

import httpx
import pytest

from backend.market import DEFAULT_API_URL, MarketDataUnavailable, fetch_klines, live_market_data, parse_klines


def _row(open_ms=1_000, close_ms=1_999, *, open_="1.0", high="2.0", low="0.5", close="1.5", volume="3"):
    return [open_ms, open_, high, low, close, volume, close_ms, "ignored"]


def test_parse_klines_marks_closed_and_open_rows_from_close_time():
    parsed, skipped = parse_klines(
        [_row(close_ms=1_999), _row(open_ms=500, close_ms=2_000)],
        "BTCUSDT",
        "15m",
        now_ms=2_000,
    )

    assert skipped == 0
    assert [row["is_closed"] for row in parsed] == [True, False]
    assert parsed[0]["open_ts"].isoformat() == "1970-01-01T00:00:01+00:00"
    assert parsed[0]["open"] == 1
    assert parsed[0]["close"] == 1.5
    assert parsed[0]["signal"] == 0
    assert parsed[0]["exchange"] == "binance"
    assert parsed[0]["market"] == "spot"


@pytest.mark.parametrize(
    ("row", "expected"),
    [
        (_row() + ["ignored", "1.25"], Decimal("1.25")),
        (_row(), None),
        (_row() + ["ignored", "-1"], None),
        (_row() + ["ignored", "NaN"], None),
        (_row() + ["ignored", "Infinity"], None),
        (_row() + ["ignored", "3.01"], None),
    ],
)
def test_parse_klines_keeps_invalid_taker_volume_as_null(row, expected):
    parsed, skipped = parse_klines([row], "BTCUSDT", "15m", now_ms=2_000)

    assert skipped == 0
    assert len(parsed) == 1
    assert parsed[0]["taker_buy_volume"] == expected


def test_parse_klines_skips_and_counts_malformed_rows():
    parsed, skipped = parse_klines(
        [
            _row(),
            ["short"],
            _row(high="not-a-number"),
            _row(high="1", low="2"),
            _row(volume="-1"),
            _row(close="NaN"),
        ],
        "BTCUSDT",
        "1d",
        now_ms=2_000,
    )

    assert len(parsed) == 1
    assert skipped == 5


def test_fetch_klines_uses_public_kline_endpoint_with_mock_transport():
    seen = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=[_row()])

    async def run():
        transport = httpx.MockTransport(handle)
        async with httpx.AsyncClient(transport=transport, timeout=10.0) as client:
            return await fetch_klines(
                client,
                "BTCUSDT",
                "15m",
                500,
                base_url=DEFAULT_API_URL,
            )

    rows = asyncio.run(run())
    assert rows == [_row()]
    assert len(seen) == 1
    assert str(seen[0].url) == (
        "https://data-api.binance.vision/api/v3/klines"
        "?symbol=BTCUSDT&interval=15m&limit=500"
    )


def test_live_market_data_normalizes_and_caches_public_payload():
    seen = []
    payload = {"lastUpdateId": 12, "bids": [["10.000", "2.50"]], "asks": [["11", "1"]]}

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=payload)

    class Redis:
        values = {}

        async def get(self, key):
            return self.values.get(key)

        async def set(self, key, value, ex=None):
            self.values[key] = value
            self.ttl = ex

    async def run():
        redis = Redis()
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle), timeout=5) as client:
            first = await live_market_data(client, redis, "depth", "BTCUSDT", 5)
            second = await live_market_data(client, redis, "depth", "BTCUSDT", 20)
        return redis, first, second

    redis, first, second = asyncio.run(run())
    assert first == {"symbol": "BTCUSDT", "last_update_id": 12, "bids": [["10.000", "2.50"]], "asks": [["11", "1"]]}
    assert second["bids"] == [["10.000", "2.50"]]
    assert len(seen) == 1
    assert redis.ttl == 2
    assert not any(name in seen[0].headers for name in ("authorization", "cookie", "x-forwarded-for"))


def test_live_market_data_uses_cached_payload_when_upstream_fails():
    class Redis:
        async def get(self, key):
            return b'{"symbol":"BTCUSDT","last_price":"10","price_change":"1","price_change_pct":"10","high":"11","low":"9","volume":"2","quote_volume":"20"}'

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(
            lambda _request: httpx.Response(503)
        ), timeout=5) as client:
            return await live_market_data(client, Redis(), "ticker", "BTCUSDT")

    assert asyncio.run(run())["last_price"] == "10"


def test_live_market_trades_map_buyer_maker_to_sell_and_keep_decimals_as_strings():
    class Redis:
        ttl = None

        async def get(self, _key):
            return None

        async def set(self, _key, _value, ex=None):
            self.ttl = ex

    payload = [
        {"id": 1, "price": "1.2500", "qty": "2.000", "time": 123, "isBuyerMaker": True},
        {"id": 2, "price": "1.5", "qty": "3", "time": 124, "isBuyerMaker": False},
    ]

    async def run():
        redis = Redis()
        async with httpx.AsyncClient(transport=httpx.MockTransport(
            lambda _request: httpx.Response(200, json=payload)
        ), timeout=5) as client:
            result = await live_market_data(client, redis, "trades", "BTCUSDT", 2)
        return redis, result

    redis, result = asyncio.run(run())
    assert [row["side"] for row in result["trades"]] == ["SELL", "BUY"]
    assert [row["price"] for row in result["trades"]] == ["1.2500", "1.5"]
    assert redis.ttl == 2


def test_live_market_data_returns_latest_requested_trades_from_oldest_first_payload():
    payload = [
        {"id": trade_id, "price": "1.25", "qty": "0.5", "time": trade_id, "isBuyerMaker": False}
        for trade_id in range(1, 101)
    ]

    class Redis:
        async def get(self, _key):
            return None

        async def set(self, _key, _value, ex=None):
            pass

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(
            lambda _request: httpx.Response(200, json=payload)
        ), timeout=5) as client:
            return await live_market_data(client, Redis(), "trades", "BTCUSDT", 30)

    trades = asyncio.run(run())["trades"]
    assert [trade["id"] for trade in trades] == list(range(71, 101))


def test_live_market_data_without_cache_reports_unavailable():
    class Redis:
        async def get(self, _key):
            return None

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(
            lambda _request: httpx.Response(503)
        ), timeout=5) as client:
            return await live_market_data(client, Redis(), "ticker", "BTCUSDT")

    with pytest.raises(MarketDataUnavailable):
        asyncio.run(run())
