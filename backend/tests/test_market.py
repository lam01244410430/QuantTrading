import asyncio

import httpx

from backend.market import DEFAULT_API_URL, fetch_klines, parse_klines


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
