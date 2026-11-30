import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from os import environ

import httpx
import pytest
from sqlalchemy import delete, insert, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from backend import auth, market, trading
from backend.database import candles, create_engine, paper_balances, paper_trade_orders

pytestmark = pytest.mark.skipif(not environ.get("QT_TEST_API_URL"), reason="requires the Compose backend")


@pytest.fixture(scope="module")
def client():
    with httpx.Client(base_url=environ["QT_TEST_API_URL"] + "/api/v1", timeout=5) as api:
        yield api


def login(api):
    response = api.post("/auth/login", json={
        "username": environ["QT_ADMIN_USERNAME"],
        "password": environ["QT_ADMIN_PASSWORD"],
    })
    assert response.status_code == 200
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


@pytest.fixture(scope="module")
def headers(client):
    token = login(client)
    yield token
    assert client.post("/auth/logout", headers=token).status_code == 204


def database(operation):
    async def execute():
        engine = create_engine()
        try:
            async with engine.begin() as connection:
                return await operation(connection)
        finally:
            await engine.dispose()

    return asyncio.run(execute())


@pytest.fixture(autouse=True)
def reset_paper_data():
    username = auth.admin_username()
    btc_filter = (
        candles.c.exchange == market.EXCHANGE,
        candles.c.market == market.MARKET,
        candles.c.symbol == "BTCUSDT",
    )

    async def clear(connection):
        await connection.execute(delete(paper_trade_orders).where(paper_trade_orders.c.username == username))
        await connection.execute(delete(paper_balances).where(paper_balances.c.username == username))
        await connection.execute(delete(candles).where(*btc_filter))

    async def snapshot_and_clear(connection):
        balances = [
            dict(row) for row in (await connection.execute(
                select(paper_balances).where(paper_balances.c.username == username)
            )).mappings()
        ]
        orders = [
            dict(row) for row in (await connection.execute(
                select(paper_trade_orders).where(paper_trade_orders.c.username == username)
            )).mappings()
        ]
        btc_candles = [
            dict(row) for row in (await connection.execute(
                select(candles).where(*btc_filter)
            )).mappings()
        ]
        await clear(connection)
        return balances, orders, btc_candles

    balances, orders, btc_candles = database(snapshot_and_clear)
    try:
        yield
    finally:
        async def restore(connection):
            await clear(connection)
            if balances:
                await connection.execute(insert(paper_balances), balances)
            if orders:
                await connection.execute(insert(paper_trade_orders), orders)
            if btc_candles:
                await connection.execute(insert(candles), btc_candles)

        database(restore)


def insert_btc_bars(*, price="100", age_minutes=0, include_day_open=False):
    current = datetime.now(timezone.utc) - timedelta(minutes=age_minutes)
    open_ts = current.replace(minute=(current.minute // 15) * 15, second=0, microsecond=0)
    rows = [{
        "exchange": market.EXCHANGE,
        "market": market.MARKET,
        "symbol": "BTCUSDT",
        "timeframe": "15m",
        "open_ts": open_ts,
        "open": price,
        "high": str(Decimal(price) + 2),
        "low": str(Decimal(price) - 2),
        "close": price,
        "volume": "10",
        "is_closed": age_minutes > 0,
        "signal": 0,
    }]
    if include_day_open:
        rows.append({
            **rows[0],
            "open_ts": open_ts - timedelta(hours=24),
            "open": "90",
            "high": "95",
            "low": "85",
            "close": "92",
            "is_closed": True,
        })

    async def add(connection):
        statement = pg_insert(candles).values(rows)
        statement = statement.on_conflict_do_update(
            index_elements=[
                candles.c.exchange,
                candles.c.market,
                candles.c.symbol,
                candles.c.timeframe,
                candles.c.open_ts,
            ],
            set_={name: getattr(statement.excluded, name) for name in (
                "open", "high", "low", "close", "volume", "is_closed", "signal",
            )},
        )
        await connection.execute(statement)

    database(add)
    return open_ts


def balance(headers, client):
    response = client.get("/paper/account", headers=headers)
    assert response.status_code == 200, response.text
    return {
        row["asset"]: (row["free"], row["locked"])
        for row in response.json()["balances"]
    }


def test_market_buy_and_sell_apply_usdt_fee_and_base_asset_balance(client, headers):
    insert_btc_bars(price="100")

    bought = client.post("/paper/orders", headers=headers, json={
        "symbol": "BTCUSDT", "side": "BUY", "type": "MARKET", "quantity": "1",
    })
    assert bought.status_code == 201, bought.text
    buy_order = bought.json()
    assert (buy_order["status"], buy_order["fill_price"], buy_order["fee"]) == ("filled", "100", "0.10000000")
    current = balance(headers, client)
    assert current["USDT"][0] == "9899.90000000"
    assert current["BTC"][0] == "1.00000000"

    sold = client.post("/paper/orders", headers=headers, json={
        "symbol": "BTCUSDT", "side": "SELL", "type": "MARKET", "quantity": "0.5",
    })
    assert sold.status_code == 201, sold.text
    assert sold.json()["fee"] == "0.05000000"
    current = balance(headers, client)
    assert current["USDT"][0] == "9949.85000000"
    assert current["BTC"][0] == "0.50000000"


def test_insufficient_balance_returns_conflict_without_changing_balances(client, headers):
    insert_btc_bars(price="100")
    balance(headers, client)
    username = auth.admin_username()

    async def reduce_balance(connection):
        await connection.execute(update(paper_balances).where(
            paper_balances.c.username == username,
            paper_balances.c.asset == "USDT",
        ).values(free="1", locked="0"))

    database(reduce_balance)
    before = balance(headers, client)
    response = client.post("/paper/orders", headers=headers, json={
        "symbol": "BTCUSDT", "side": "BUY", "type": "MARKET", "quantity": "1",
    })
    assert response.status_code == 409
    assert response.json() == {"detail": "insufficient_balance"}
    assert balance(headers, client) == before


def test_order_below_minimum_notional_returns_422_without_changing_balances(client, headers):
    insert_btc_bars(price="100")
    before = balance(headers, client)
    response = client.post("/paper/orders", headers=headers, json={
        "symbol": "BTCUSDT", "side": "BUY", "type": "MARKET", "quantity": "0.00000001",
    })
    assert response.status_code == 422
    assert response.json() == {"detail": "min_notional"}
    assert balance(headers, client) == before


def test_limit_buy_reserves_then_cancel_releases_exactly(client, headers):
    order_response = client.post("/paper/orders", headers=headers, json={
        "symbol": "BTCUSDT", "side": "BUY", "type": "LIMIT", "quantity": "1", "limit_price": "100",
    })
    assert order_response.status_code == 201, order_response.text
    order = order_response.json()
    assert order["reserved"] == "100.10000000"
    assert order["status"] == "open"
    assert balance(headers, client)["USDT"] == ("9899.90000000", "100.10000000")

    cancelled = client.post(f"/paper/orders/{order['id']}/cancel", headers=headers)
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["status"] == "cancelled"
    assert balance(headers, client)["USDT"] == ("10000.00000000", "0.00000000")


def test_limit_buy_matches_at_limit_when_latest_close_is_below_limit(client, headers):
    insert_btc_bars(price="90")
    order_response = client.post("/paper/orders", headers=headers, json={
        "symbol": "BTCUSDT", "side": "BUY", "type": "LIMIT", "quantity": "1", "limit_price": "100",
    })
    assert order_response.status_code == 201, order_response.text
    order = order_response.json()

    engine = create_engine()

    async def match():
        try:
            return await trading.match_limit_orders(engine)
        finally:
            await engine.dispose()

    assert asyncio.run(match()) == 1
    rows = client.get("/paper/orders?status=filled", headers=headers).json()["orders"]
    filled = next(row for row in rows if row["id"] == order["id"])
    assert (filled["status"], filled["fill_price"], filled["fee"], filled["reserved"]) == (
        "filled", "100.00000000", "0.10000000", "0",
    )
    current = balance(headers, client)
    assert current["USDT"] == ("9899.90000000", "0.00000000")
    assert current["BTC"][0] == "1.00000000"


def test_cancel_non_open_order_returns_conflict(client, headers):
    insert_btc_bars(price="100")
    order = client.post("/paper/orders", headers=headers, json={
        "symbol": "BTCUSDT", "side": "BUY", "type": "MARKET", "quantity": "1",
    }).json()
    response = client.post(f"/paper/orders/{order['id']}/cancel", headers=headers)
    assert response.status_code == 409
    assert response.json() == {"detail": "order_not_open"}


def test_market_order_rejects_stale_price(client, headers):
    insert_btc_bars(price="100", age_minutes=31)
    response = client.post("/paper/orders", headers=headers, json={
        "symbol": "BTCUSDT", "side": "BUY", "type": "MARKET", "quantity": "1",
    })
    assert response.status_code == 503
    assert response.json() == {"detail": "price_unavailable"}


@pytest.mark.parametrize("body", [
    {"symbol": "BTCUSDT", "side": "BUY", "type": "LIMIT", "quantity": "1"},
    {"symbol": "BTCUSDT", "side": "BUY", "type": "MARKET", "quantity": "1", "limit_price": "100"},
    {"symbol": "BTCUSDT", "side": "BUY", "type": "MARKET", "quantity": "1", "extra": "secret-key"},
    {"symbol": "FAKEUSDT", "side": "BUY", "type": "MARKET", "quantity": "1"},
])
def test_invalid_order_bodies_are_sanitized_422(client, headers, body):
    response = client.post("/paper/orders", headers=headers, json=body)
    assert response.status_code == 422
    assert "extra" not in response.text
    assert "secret-key" not in response.text


def test_markets_calculate_24h_change_and_candles_include_open_bar(client, headers):
    open_ts = insert_btc_bars(price="110", include_day_open=True)
    markets_response = client.get("/markets", headers=headers)
    assert markets_response.status_code == 200, markets_response.text
    btc = next(row for row in markets_response.json()["markets"] if row["symbol"] == "BTCUSDT")
    assert btc["last_price"] == "110"
    assert btc["change_24h_pct"] == "22.22222222"
    assert btc["last_time"] == int(open_ts.timestamp())

    candles_response = client.get("/candles?symbol=BTCUSDT&interval=15m", headers=headers)
    assert candles_response.status_code == 200, candles_response.text
    candles_json = candles_response.json()["candles"]
    assert candles_json[-1]["time"] == int(open_ts.timestamp())
