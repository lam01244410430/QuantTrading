import asyncio
from datetime import datetime, timedelta, timezone
from os import environ
from time import monotonic, sleep
from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy import delete, insert, select

from backend.database import admins, candles, create_engine, studies as study_table

requires_compose = pytest.mark.skipif(not environ.get("QT_TEST_API_URL"), reason="requires the Compose backend")
SYMBOLS = ("BTCUSDT", "ETHUSDT")
BASE = datetime(2020, 1, 1, tzinfo=timezone.utc)


def database(operation):
    async def execute():
        engine = create_engine()
        try:
            async with engine.begin() as connection:
                return await operation(connection)
        finally:
            await engine.dispose()

    return asyncio.run(execute())


@pytest.fixture
def test_study_ids():
    ids = []
    yield ids
    if ids:
        async def remove(connection):
            await connection.execute(delete(study_table).where(study_table.c.id.in_(ids)))

        database(remove)


@pytest.fixture
def client():
    with httpx.Client(base_url=environ["QT_TEST_API_URL"] + "/api/v1", timeout=10) as api:
        yield api


def login(client):
    response = client.post("/auth/login", json={
        "username": environ["QT_ADMIN_USERNAME"],
        "password": environ["QT_ADMIN_PASSWORD"],
    })
    assert response.status_code == 200
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


@pytest.fixture
def seeded_candles():
    saved = []
    touched_symbols = set()
    touched_start = touched_end = None

    async def seed(rows):
        nonlocal saved, touched_symbols, touched_start, touched_end
        engine = create_engine()
        try:
            async with engine.begin() as connection:
                touched_symbols = {row["symbol"] for row in rows}
                touched_start = min(row["open_ts"] for row in rows)
                touched_end = max(row["open_ts"] for row in rows)
                existing = await connection.execute(select(candles).where(
                    candles.c.exchange == "binance",
                    candles.c.market == "spot",
                    candles.c.symbol.in_(touched_symbols),
                    candles.c.timeframe == "1d",
                    candles.c.open_ts >= touched_start,
                    candles.c.open_ts <= touched_end,
                ))
                saved = [dict(row) for row in existing.mappings()]
                await connection.execute(delete(candles).where(
                    candles.c.exchange == "binance",
                    candles.c.market == "spot",
                    candles.c.symbol.in_(touched_symbols),
                    candles.c.timeframe == "1d",
                    candles.c.open_ts >= touched_start,
                    candles.c.open_ts <= touched_end,
                ))
                await connection.execute(insert(candles), rows)
        finally:
            await engine.dispose()

    yield seed

    async def restore():
        engine = create_engine()
        try:
            async with engine.begin() as connection:
                if touched_symbols:
                    await connection.execute(delete(candles).where(
                        candles.c.exchange == "binance",
                        candles.c.market == "spot",
                        candles.c.symbol.in_(touched_symbols),
                        candles.c.timeframe == "1d",
                        candles.c.open_ts >= touched_start,
                        candles.c.open_ts <= touched_end,
                    ))
                if saved:
                    await connection.execute(insert(candles), saved)
        finally:
            await engine.dispose()

    asyncio.run(restore())


def candle_rows(symbol, count, *, skip=None):
    rows = []
    for index in range(count):
        if index == skip:
            continue
        price = 100 + index
        rows.append({
            "exchange": "binance",
            "market": "spot",
            "symbol": symbol,
            "timeframe": "1d",
            "open_ts": BASE + timedelta(days=index),
            "open": price,
            "high": price + 2,
            "low": price - 2,
            "close": price + 1,
            "volume": 1000 + index,
            "is_closed": True,
            "signal": 0,
        })
    return rows


def payload(symbols, count):
    return {
        "symbols": list(symbols),
        "interval": "1d",
        "start_time": int(BASE.timestamp()),
        "end_time": int((BASE + timedelta(days=count)).timestamp()),
        "features": [{"name": "momentum", "period": 2}],
        "horizons": [1],
    }


def wait_study(client, headers, study_id):
    deadline = monotonic() + 15
    while monotonic() < deadline:
        detail = client.get(f"/studies/{study_id}", headers=headers)
        assert detail.status_code == 200
        body = detail.json()
        if body["status"] in ("succeeded", "failed"):
            return body
        sleep(0.2)
    pytest.fail("Study worker did not finish within 15 seconds")


@requires_compose
def test_study_api_create_list_get_and_owner_scope(client, seeded_candles, test_study_ids):
    asyncio.run(seeded_candles(candle_rows("BTCUSDT", 200)))
    headers = login(client)
    try:
        created = client.post("/studies", headers=headers, json=payload(("BTCUSDT",), 200))
        assert created.status_code == 202
        study_id = created.json()["id"]
        test_study_ids.append(UUID(study_id))
        listed = client.get("/studies?limit=20", headers=headers)
        assert listed.status_code == 200
        assert any(item["id"] == study_id for item in listed.json()["studies"])

        detail = wait_study(client, headers, study_id)
        assert detail["status"] == "succeeded"
        assert detail["result"]["bars"] == 200
        assert detail["result"]["history"]["missing_bars"] == 0
        assert client.get(f"/studies/{study_id}", headers=headers).json()["result"] == detail["result"]

        another_id = uuid4()
        another_user = f"study_other_{another_id.hex}"

        async def insert_other_owner(connection):
            await connection.execute(insert(admins).values(username=another_user, password_hash="unused"))
            await connection.execute(insert(study_table).values(
                id=another_id,
                username=another_user,
                status="succeeded",
                request=payload(("BTCUSDT",), 200),
                result=None,
            ))

        async def remove_other_owner(connection):
            await connection.execute(delete(study_table).where(study_table.c.id == another_id))
            await connection.execute(delete(admins).where(admins.c.username == another_user))

        database(insert_other_owner)
        try:
            assert client.get(f"/studies/{another_id}", headers=headers).status_code == 404
        finally:
            database(remove_other_owner)
    finally:
        client.post("/auth/logout", headers=headers)


@requires_compose
@pytest.mark.parametrize(
    ("body", "expected_error"),
    [
        (payload(("BTCUSDT", "ETHUSDT"), 200), "data_gap"),
        (payload(("BTCUSDT",), 199), "insufficient_data"),
    ],
)
def test_study_worker_reports_data_gap_and_insufficient_data(
    client, seeded_candles, test_study_ids, body, expected_error,
):
    if expected_error == "data_gap":
        asyncio.run(seeded_candles([*candle_rows("BTCUSDT", 200, skip=100), *candle_rows("ETHUSDT", 200)]))
    else:
        asyncio.run(seeded_candles(candle_rows("BTCUSDT", 199)))
    headers = login(client)
    try:
        response = client.post("/studies", headers=headers, json=body)
        assert response.status_code == 202
        test_study_ids.append(UUID(response.json()["id"]))
        result = wait_study(client, headers, response.json()["id"])
        assert (result["status"], result["error"], result["result"]) == ("failed", expected_error, None)
    finally:
        client.post("/auth/logout", headers=headers)
