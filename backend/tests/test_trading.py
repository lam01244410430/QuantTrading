import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from os import environ

import httpx
import pytest
from sqlalchemy import delete, insert, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from backend import auth, market, trading
from backend.database import (
    candles, create_engine, paper_balances, paper_equity_snapshots, paper_risk_settings,
    paper_trade_orders,
)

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
        await connection.execute(delete(paper_equity_snapshots).where(paper_equity_snapshots.c.username == username))
        await connection.execute(delete(paper_risk_settings).where(paper_risk_settings.c.username == username))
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
        risk = [
            dict(row) for row in (await connection.execute(
                select(paper_risk_settings).where(paper_risk_settings.c.username == username)
            )).mappings()
        ]
        snapshots = [
            dict(row) for row in (await connection.execute(
                select(paper_equity_snapshots).where(paper_equity_snapshots.c.username == username)
            )).mappings()
        ]
        btc_candles = [
            dict(row) for row in (await connection.execute(
                select(candles).where(*btc_filter)
            )).mappings()
        ]
        await clear(connection)
        return balances, orders, btc_candles, risk, snapshots

    balances, orders, btc_candles, risk, snapshots = database(snapshot_and_clear)
    try:
        yield
    finally:
        async def restore(connection):
            await clear(connection)
            if balances:
                await connection.execute(insert(paper_balances), balances)
            if orders:
                await connection.execute(insert(paper_trade_orders), orders)
            if risk:
                await connection.execute(insert(paper_risk_settings), risk)
            if snapshots:
                await connection.execute(insert(paper_equity_snapshots), snapshots)
            if btc_candles:
                await connection.execute(insert(candles), btc_candles)

        database(restore)


def insert_btc_bars(*, price="100", one_minute_price=None, age_minutes=0, include_day_open=False):
    current = datetime.now(timezone.utc) - timedelta(minutes=age_minutes)
    open_ts = current.replace(minute=(current.minute // 15) * 15, second=0, microsecond=0)
    rows = []
    for timeframe, timestamp, candle_price in (
        ("1m", current.replace(second=0, microsecond=0), one_minute_price or price),
        ("15m", open_ts, price),
    ):
        rows.append({
            "exchange": market.EXCHANGE,
            "market": market.MARKET,
            "symbol": "BTCUSDT",
            "timeframe": timeframe,
            "open_ts": timestamp,
            "open": candle_price,
            "high": str(Decimal(candle_price) + 2),
            "low": str(Decimal(candle_price) - 2),
            "close": candle_price,
            "volume": "10",
            "is_closed": age_minutes > 0,
            "signal": 0,
        })
    if include_day_open:
        rows.append({
            **rows[1],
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


def set_balance(username, asset, free):
    async def upsert(connection):
        statement = pg_insert(paper_balances).values(
            username=username, asset=asset, free=free, locked="0",
        ).on_conflict_do_update(
            index_elements=[paper_balances.c.username, paper_balances.c.asset],
            set_={"free": free, "locked": "0"},
        )
        await connection.execute(statement)
    database(upsert)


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
    insert_btc_bars(price="100", age_minutes=6)
    response = client.post("/paper/orders", headers=headers, json={
        "symbol": "BTCUSDT", "side": "BUY", "type": "MARKET", "quantity": "1",
    })
    assert response.status_code == 503
    assert response.json() == {"detail": "price_unavailable"}


def test_limit_matcher_does_not_use_a_stale_one_minute_price(client, headers):
    insert_btc_bars(price="100", age_minutes=6)
    response = client.post("/paper/orders", headers=headers, json={
        "symbol": "BTCUSDT", "side": "BUY", "type": "LIMIT", "quantity": "1", "limit_price": "100",
    })
    assert response.status_code == 201, response.text
    engine = create_engine()
    try:
        assert asyncio.run(trading.match_limit_orders(engine)) == 0
    finally:
        asyncio.run(engine.dispose())
    assert client.get("/paper/orders?status=open", headers=headers).json()["orders"][0]["status"] == "open"


def test_account_equity_uses_latest_one_minute_close(client, headers):
    insert_btc_bars(price="100", one_minute_price="123")
    balance(headers, client)
    username = auth.admin_username()

    async def add_bitcoin(connection):
        await connection.execute(pg_insert(paper_balances).values(
            username=username, asset="BTC", free="1", locked="0",
        ))

    database(add_bitcoin)
    account = client.get("/paper/account", headers=headers).json()
    assert account["equity_usdt"] == "10123.00000000"
    assert account["pnl_usdt"] == "123.00000000"


def test_stop_limit_triggers_without_fill_then_fills_after_price_reaches_limit(client, headers):
    insert_btc_bars(price="100")
    placed = client.post("/paper/orders", headers=headers, json={
        "symbol": "BTCUSDT", "side": "BUY", "type": "STOP_LIMIT",
        "quantity": "0.1", "stop_price": "110", "limit_price": "105",
    })
    assert placed.status_code == 201, placed.text
    order_id = placed.json()["id"]
    assert placed.json()["triggered_at"] is None

    engine = create_engine()
    try:
        assert asyncio.run(trading.match_limit_orders(engine)) == 0
    finally:
        asyncio.run(engine.dispose())
    pending = client.get("/paper/orders?status=open", headers=headers).json()["orders"][0]
    assert pending["triggered_at"] is None

    insert_btc_bars(price="110")
    engine = create_engine()
    try:
        assert asyncio.run(trading.match_limit_orders(engine)) == 0
    finally:
        asyncio.run(engine.dispose())
    triggered = client.get("/paper/orders?status=open", headers=headers).json()["orders"][0]
    assert triggered["triggered_at"] is not None

    insert_btc_bars(price="105")
    engine = create_engine()
    try:
        assert asyncio.run(trading.match_limit_orders(engine)) == 1
    finally:
        asyncio.run(engine.dispose())
    filled = next(
        row for row in client.get("/paper/orders?status=filled", headers=headers).json()["orders"]
        if row["id"] == order_id
    )
    assert filled["triggered_at"] is not None


def test_stop_limit_triggers_and_fills_in_same_match_pass(client, headers):
    insert_btc_bars(price="110")
    response = client.post("/paper/orders", headers=headers, json={
        "symbol": "BTCUSDT", "side": "BUY", "type": "STOP_LIMIT",
        "quantity": "0.1", "stop_price": "105", "limit_price": "110",
    })
    assert response.status_code == 201, response.text
    engine = create_engine()
    try:
        assert asyncio.run(trading.match_limit_orders(engine)) == 1
    finally:
        asyncio.run(engine.dispose())
    order = client.get("/paper/orders?status=filled", headers=headers).json()["orders"][0]
    assert order["triggered_at"] is not None


def test_stop_limit_cancel_releases_reservation_before_trigger(client, headers):
    order = client.post("/paper/orders", headers=headers, json={
        "symbol": "BTCUSDT", "side": "BUY", "type": "STOP_LIMIT",
        "quantity": "0.1", "stop_price": "110", "limit_price": "100",
    }).json()
    assert balance(headers, client)["USDT"] == ("9989.99000000", "10.01000000")
    assert client.post(f"/paper/orders/{order['id']}/cancel", headers=headers).status_code == 200
    assert balance(headers, client)["USDT"] == ("10000.00000000", "0.00000000")


@pytest.mark.parametrize("body", [
    {"symbol": "BTCUSDT", "side": "BUY", "type": "LIMIT", "quantity": "1"},
    {"symbol": "BTCUSDT", "side": "BUY", "type": "LIMIT", "quantity": "1", "limit_price": "100", "stop_price": "90"},
    {"symbol": "BTCUSDT", "side": "BUY", "type": "STOP_LIMIT", "quantity": "1", "limit_price": "100"},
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
    open_ts = insert_btc_bars(price="110", one_minute_price="120", include_day_open=True)
    markets_response = client.get("/markets", headers=headers)
    assert markets_response.status_code == 200, markets_response.text
    btc = next(row for row in markets_response.json()["markets"] if row["symbol"] == "BTCUSDT")
    assert btc["last_price"] == "120"
    assert btc["change_24h_pct"] == "33.33333333"
    assert btc["last_time"] == int(open_ts.timestamp())

    candles_response = client.get("/candles?symbol=BTCUSDT&interval=15m", headers=headers)
    assert candles_response.status_code == 200, candles_response.text
    candles_json = candles_response.json()["candles"]
    assert candles_json[-1]["time"] == int(open_ts.timestamp())


def test_markets_fall_back_to_15m_price_when_no_1m_bar_exists(client, headers):
    insert_btc_bars(price="110", include_day_open=True)

    async def remove_one_minute(connection):
        await connection.execute(delete(candles).where(
            candles.c.exchange == market.EXCHANGE,
            candles.c.market == market.MARKET,
            candles.c.symbol == "BTCUSDT",
            candles.c.timeframe == "1m",
        ))

    database(remove_one_minute)
    response = client.get("/markets", headers=headers)
    assert response.status_code == 200, response.text
    btc = next(row for row in response.json()["markets"] if row["symbol"] == "BTCUSDT")
    assert btc["last_price"] == "110"
    assert btc["change_24h_pct"] == "22.22222222"


def test_market_candles_support_six_intervals_but_synth_remains_backtest_only(client, headers):
    insert_btc_bars(price="100")
    now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    rows = [{
        "exchange": market.EXCHANGE,
        "market": market.MARKET,
        "symbol": "BTCUSDT",
        "timeframe": timeframe,
        "open_ts": now,
        "open": "100",
        "high": "102",
        "low": "99",
        "close": "101",
        "volume": "10",
        "is_closed": False,
        "signal": 0,
    } for timeframe in market.TIMEFRAMES if timeframe not in ("1m", "15m")]

    async def add(connection):
        await connection.execute(insert(candles), rows)

    database(add)
    for timeframe in market.TIMEFRAMES:
        response = client.get(f"/candles?symbol=BTCUSDT&interval={timeframe}", headers=headers)
        assert response.status_code == 200, (timeframe, response.text)
    assert client.get("/candles?symbol=SYNTH&interval=1m", headers=headers).status_code == 404


def risk_limits(client, headers, *, order="5000", position="50", loss="500"):
    response = client.put("/paper/risk", headers=headers, json={
        "max_order_notional_usdt": order,
        "max_position_pct": position,
        "daily_loss_limit_usdt": loss,
    })
    assert response.status_code == 200, response.text
    return response.json()


def test_paper_risk_defaults_and_update_validation(client, headers):
    status = client.get("/paper/risk", headers=headers)
    assert status.status_code == 200, status.text
    assert status.json()["max_order_notional_usdt"] == "5000"
    assert status.json()["max_position_pct"] == "50"
    assert status.json()["daily_loss_limit_usdt"] == "500"
    assert status.json()["halted"] is False
    base = {
        "max_order_notional_usdt": "5000",
        "max_position_pct": "50",
        "daily_loss_limit_usdt": "500",
    }
    for field, value in (("max_order_notional_usdt", "0"), ("daily_loss_limit_usdt", "-1"),
                         ("max_position_pct", "101")):
        invalid = {**base, field: value}
        assert client.put("/paper/risk", headers=headers, json=invalid).status_code == 422
    assert client.put("/paper/risk", headers=headers, json={**base, "unknown": "1"}).status_code == 422


@pytest.mark.parametrize("side", ["BUY", "SELL"])
def test_halted_account_rejects_both_order_sides(client, headers, side):
    assert client.post("/paper/risk/halt", headers=headers).status_code == 200
    response = client.post("/paper/orders", headers=headers, json={
        "symbol": "BTCUSDT", "side": side, "type": "LIMIT", "quantity": "1", "limit_price": "100",
    })
    assert response.status_code == 409
    assert response.json() == {"detail": "risk_halted"}


def test_halt_cancels_both_sides_and_resume_allows_orders(client, headers):
    balance(headers, client)
    username = auth.admin_username()
    set_balance(username, "BTC", "1")
    insert_btc_bars(price="100")
    buy_response = client.post("/paper/orders", headers=headers, json={
        "symbol": "BTCUSDT", "side": "BUY", "type": "LIMIT", "quantity": "1", "limit_price": "100",
    })
    sell_response = client.post("/paper/orders", headers=headers, json={
        "symbol": "BTCUSDT", "side": "SELL", "type": "LIMIT", "quantity": "0.5", "limit_price": "100",
    })
    assert buy_response.status_code == sell_response.status_code == 201
    buy, sell = buy_response.json(), sell_response.json()
    assert buy["status"] == sell["status"] == "open"
    assert balance(headers, client)["USDT"] == ("9899.90000000", "100.10000000")
    halted = client.post("/paper/risk/halt", headers=headers)
    assert halted.status_code == 200, halted.text
    assert halted.json()["cancelled_orders"] == 2
    assert balance(headers, client)["USDT"] == ("10000.00000000", "0.00000000")
    assert balance(headers, client)["BTC"] == ("1.00000000", "0.00000000")
    cancelled = client.get("/paper/orders?status=cancelled", headers=headers)
    assert cancelled.status_code == 200
    cancelled_ids = {order["id"] for order in cancelled.json()["orders"]}
    assert {buy["id"], sell["id"]} <= cancelled_ids
    assert client.post("/paper/risk/resume", headers=headers).status_code == 200
    insert_btc_bars(price="100")
    accepted = client.post("/paper/orders", headers=headers, json={
        "symbol": "BTCUSDT", "side": "BUY", "type": "LIMIT", "quantity": "1", "limit_price": "100",
    })
    assert accepted.status_code == 201, accepted.text


def test_order_notional_limit_can_be_raised(client, headers):
    risk_limits(client, headers, position="100")
    request = {"symbol": "BTCUSDT", "side": "BUY", "type": "LIMIT", "quantity": "1", "limit_price": "5001"}
    rejected = client.post("/paper/orders", headers=headers, json=request)
    assert rejected.status_code == 409 and rejected.json()["detail"] == "risk_order_notional"
    risk_limits(client, headers, order="6000", position="100")
    assert client.post("/paper/orders", headers=headers, json=request).status_code == 201


def test_buy_position_limit_and_order_check_order(client, headers):
    request = {"symbol": "BTCUSDT", "side": "BUY", "type": "LIMIT", "quantity": "1", "limit_price": "6000"}
    rejected = client.post("/paper/orders", headers=headers, json=request)
    assert rejected.status_code == 409 and rejected.json()["detail"] == "risk_order_notional"
    risk_limits(client, headers, order="10000")
    rejected = client.post("/paper/orders", headers=headers, json=request)
    assert rejected.status_code == 409 and rejected.json()["detail"] == "risk_position_limit"
    accepted = client.post("/paper/orders", headers=headers, json={**request, "limit_price": "4000"})
    assert accepted.status_code == 201, accepted.text


def test_open_buy_orders_count_toward_position_limit(client, headers):
    request = {"symbol": "BTCUSDT", "side": "BUY", "type": "LIMIT", "quantity": "1", "limit_price": "4000"}
    first = client.post("/paper/orders", headers=headers, json=request)
    assert first.status_code == 201, first.text
    second = client.post("/paper/orders", headers=headers, json=request)
    assert second.status_code == 409
    assert second.json()["detail"] == "risk_position_limit"


def test_market_buy_fee_counts_against_position_limit(client, headers):
    insert_btc_bars(price="100")
    response = client.post("/paper/orders", headers=headers, json={
        "symbol": "BTCUSDT", "side": "BUY", "type": "MARKET", "quantity": "50",
    })
    assert response.status_code == 409
    assert response.json()["detail"] == "risk_position_limit"


def test_daily_loss_blocks_buys_but_allows_sells(client, headers):
    insert_btc_bars(price="500", one_minute_price="500")
    balance(headers, client)
    username = auth.admin_username()
    today = datetime.now(timezone.utc).date()

    async def seed(connection):
        await connection.execute(update(paper_balances).where(
            paper_balances.c.username == username, paper_balances.c.asset == "USDT",
        ).values(free="9000", locked="0"))
        statement = pg_insert(paper_balances).values(
            username=username, asset="BTC", free="1", locked="0",
        ).on_conflict_do_update(
            index_elements=[paper_balances.c.username, paper_balances.c.asset],
            set_={"free": "1", "locked": "0"},
        )
        await connection.execute(statement)
        await connection.execute(insert(paper_equity_snapshots).values(
            username=username, day=today, equity_usdt="10000",
        ))
    database(seed)
    buy = client.post("/paper/orders", headers=headers, json={
        "symbol": "BTCUSDT", "side": "BUY", "type": "LIMIT", "quantity": "1", "limit_price": "100",
    })
    assert buy.status_code == 409 and buy.json()["detail"] == "risk_daily_loss"
    sell = client.post("/paper/orders", headers=headers, json={
        "symbol": "BTCUSDT", "side": "SELL", "type": "LIMIT", "quantity": "0.1", "limit_price": "500",
    })
    assert sell.status_code == 201, sell.text


def test_matcher_pauses_daily_loss_buys_but_fills_sells(client, headers):
    insert_btc_bars(price="100")
    balance(headers, client)
    username = auth.admin_username()
    set_balance(username, "BTC", "1")
    buy = client.post("/paper/orders", headers=headers, json={
        "symbol": "BTCUSDT", "side": "BUY", "type": "LIMIT", "quantity": "1", "limit_price": "100",
    })
    sell = client.post("/paper/orders", headers=headers, json={
        "symbol": "BTCUSDT", "side": "SELL", "type": "LIMIT", "quantity": "0.1", "limit_price": "100",
    })
    assert buy.status_code == sell.status_code == 201
    buy_id, sell_id = buy.json()["id"], sell.json()["id"]

    async def breach_daily_loss(connection):
        await connection.execute(update(paper_balances).where(
            paper_balances.c.username == username, paper_balances.c.asset == "USDT",
        ).values(free="9000"))
    database(breach_daily_loss)

    engine = create_engine()
    try:
        assert asyncio.run(trading.match_limit_orders(engine)) == 1
    finally:
        asyncio.run(engine.dispose())
    orders = {
        order["id"]: order["status"]
        for order in client.get("/paper/orders?limit=50", headers=headers).json()["orders"]
    }
    assert orders[buy_id] == "open"
    assert orders[sell_id] == "filled"


def test_matcher_snapshots_day_start_equity_before_first_fill(client, headers):
    insert_btc_bars(price="100")
    balance(headers, client)
    username = auth.admin_username()
    order = client.post("/paper/orders", headers=headers, json={
        "symbol": "BTCUSDT", "side": "BUY", "type": "LIMIT", "quantity": "0.1", "limit_price": "100",
    })
    assert order.status_code == 201, order.text
    today = datetime.now(timezone.utc).date()
    database(lambda connection: connection.execute(delete(paper_equity_snapshots).where(
        paper_equity_snapshots.c.username == username,
        paper_equity_snapshots.c.day == today,
    )))

    engine = create_engine()
    try:
        assert asyncio.run(trading.match_limit_orders(engine)) == 1
    finally:
        asyncio.run(engine.dispose())
    async def read_start_equity(connection):
        result = await connection.execute(
            select(paper_equity_snapshots.c.equity_usdt).where(
            paper_equity_snapshots.c.username == username,
            paper_equity_snapshots.c.day == today,
            )
        )
        return result.scalar_one()
    start_equity = database(read_start_equity)
    assert Decimal(start_equity) == Decimal("10000")


def test_day_snapshot_is_idempotent_and_matcher_skips_halted_users(client, headers):
    username = auth.admin_username()
    now = datetime.now(timezone.utc)

    async def check_snapshot(connection):
        first = await trading.ensure_day_snapshot(connection, username, now)
        await connection.execute(update(paper_balances).where(
            paper_balances.c.username == username, paper_balances.c.asset == "USDT",
        ).values(free="9000"))
        second = await trading.ensure_day_snapshot(connection, username, now)
        return first, second
    first, second = database(check_snapshot)
    assert first == second == Decimal("10000")

    async def reset_loss_state(connection):
        await connection.execute(update(paper_balances).where(
            paper_balances.c.username == username, paper_balances.c.asset == "USDT",
        ).values(free="10000", locked="0"))
        await connection.execute(delete(paper_equity_snapshots).where(
            paper_equity_snapshots.c.username == username,
        ))
    database(reset_loss_state)
    insert_btc_bars(price="90")
    order = client.post("/paper/orders", headers=headers, json={
        "symbol": "BTCUSDT", "side": "BUY", "type": "LIMIT", "quantity": "1", "limit_price": "100",
    })
    assert order.status_code == 201, order.text
    database(lambda connection: connection.execute(update(paper_risk_settings).where(
        paper_risk_settings.c.username == username,
    ).values(halted=True)))
    engine = create_engine()
    async def match():
        try:
            return await trading.match_limit_orders(engine)
        finally:
            await engine.dispose()
    assert asyncio.run(match()) == 0
    assert client.get("/paper/orders?status=open", headers=headers).json()["orders"][0]["status"] == "open"
