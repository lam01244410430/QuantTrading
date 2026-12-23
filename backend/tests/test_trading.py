import asyncio
import random
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from os import environ
from uuid import UUID, uuid4

import json

import httpx
from fastapi import HTTPException
import pytest
from redis import Redis
from sqlalchemy import delete, insert, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from backend import auth, bots, market, trading
from backend.coin_backtest import simulate_coin
from backend.composite import _decision, component_features, time_series_component_zscores, time_series_scores
from backend.database import (
    admins, audit_log, backtests, candles, create_engine, market_series_state, paper_balances,
    paper_bot_events, paper_bots, paper_bot_intents, paper_equity_snapshots, paper_risk_settings,
    paper_trade_orders, trading_controls,
)
from backend.schemas import CompositeComponent, PaperOrderRequest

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


DEPTH_KEY = "qt:mkt:depth:BTCUSDT"


def set_book(price=None, *, bid=None, ask=None, quantity="1000000", bids=None, asks=None):
    """Seed the depth cache the API, worker and in-process matcher read.

    Without a price the snapshot is empty, which the matcher treats as an unavailable book.
    """
    with Redis.from_url(environ["QT_REDIS_URL"]) as redis:
        if price is None and bid is None and ask is None and bids is None and asks is None:
            bids = asks = []
        redis.set(DEPTH_KEY, json.dumps({
            "symbol": "BTCUSDT", "last_update_id": 1,
            "bids": bids if bids is not None else [[str(bid or price), quantity]],
            "asks": asks if asks is not None else [[str(ask or price), quantity]],
        }), ex=120)


def database(operation):
    async def execute():
        engine = create_engine()
        try:
            async with engine.begin() as connection:
                return await operation(connection)
        finally:
            await engine.dispose()

    return asyncio.run(execute())


def set_global_halt(value: bool):
    async def set_value(connection):
        await connection.execute(
            update(trading_controls).where(trading_controls.c.id == 1).values(global_halt=value)
        )

    database(set_value)


async def _wait_for_transaction_lock(connection, xid: int, done) -> bool:
    for _ in range(1000):
        if done():
            return False
        waiting = await connection.scalar(text(
            "SELECT 1 FROM pg_locks "
            "WHERE locktype = 'transactionid' "
            "AND transactionid::text = :xid "
            "AND NOT granted "
            "LIMIT 1"
        ), {"xid": str(xid)})
        if waiting:
            return True
        await asyncio.sleep(0.01)
    return False


async def _race_global_halt(engine, operation):
    """Run `operation` while an uncommitted global halt owns the control row."""
    locked = asyncio.Event()
    allow_commit = asyncio.Event()
    halt_xids = []

    async def halt():
        async with engine.connect() as connection:
            transaction = await connection.begin()
            await connection.execute(
                update(trading_controls).where(trading_controls.c.id == 1).values(global_halt=True)
            )
            halt_xids.append(await connection.scalar(text("SELECT txid_current()")))
            locked.set()
            await allow_commit.wait()
            await transaction.commit()

    halt_task = asyncio.create_task(halt())
    await asyncio.wait_for(locked.wait(), 5)
    operation_task = asyncio.create_task(operation())
    try:
        async with engine.connect() as monitor:
            lock_seen = await _wait_for_transaction_lock(
                monitor, halt_xids[0], operation_task.done
            )
    finally:
        allow_commit.set()
    result = await asyncio.wait_for(operation_task, 5)
    await asyncio.wait_for(halt_task, 5)
    return lock_seen, result


@pytest.fixture(autouse=True)
def reset_paper_data():
    username = auth.admin_username()
    btc_filter = (
        candles.c.exchange == market.EXCHANGE,
        candles.c.market == market.MARKET,
        candles.c.symbol == "BTCUSDT",
    )

    async def clear(connection):
        bot_ids = select(paper_bots.c.id).where(paper_bots.c.username == username)
        await connection.execute(delete(paper_bot_events).where(paper_bot_events.c.bot_id.in_(bot_ids)))
        await connection.execute(delete(paper_trade_orders).where(paper_trade_orders.c.username == username))
        await connection.execute(delete(paper_bots).where(paper_bots.c.username == username))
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
        bot_rows = [
            dict(row) for row in (await connection.execute(
                select(paper_bots).where(paper_bots.c.username == username)
            )).mappings()
        ]
        bot_events = [
            dict(row) for row in (await connection.execute(
                select(paper_bot_events).where(
                    paper_bot_events.c.bot_id.in_(
                        select(paper_bots.c.id).where(paper_bots.c.username == username)
                    )
                )
            )).mappings()
        ]
        btc_candles = [
            dict(row) for row in (await connection.execute(
                select(candles).where(*btc_filter)
            )).mappings()
        ]
        await clear(connection)
        return balances, orders, btc_candles, risk, snapshots, bot_rows, bot_events

    balances, orders, btc_candles, risk, snapshots, bot_rows, bot_events = database(snapshot_and_clear)
    set_book()
    try:
        yield
    finally:
        with Redis.from_url(environ["QT_REDIS_URL"]) as redis:
            redis.delete(DEPTH_KEY)

        async def restore(connection):
            await clear(connection)
            if bot_rows:
                await connection.execute(insert(paper_bots), bot_rows)
            if balances:
                await connection.execute(insert(paper_balances), balances)
            if orders:
                await connection.execute(insert(paper_trade_orders), orders)
            if bot_events:
                await connection.execute(insert(paper_bot_events), bot_events)
            if risk:
                await connection.execute(insert(paper_risk_settings), risk)
            if snapshots:
                await connection.execute(insert(paper_equity_snapshots), snapshots)
            if btc_candles:
                # The worker's REST sync may have re-added some of these rows meanwhile.
                await connection.execute(pg_insert(candles).on_conflict_do_nothing(), btc_candles)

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
    set_book(one_minute_price or price)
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


def _create_sma_bot(client, headers, *, name="Runner bot", order_notional_usdt="100", interval="15m"):
    response = client.post("/paper/bots", headers=headers, json={
        "name": name,
        "symbol": "BTCUSDT",
        "interval": interval,
        "strategy": "sma_cross",
        "params": {"fast": 2, "slow": 3},
        "order_notional_usdt": order_notional_usdt,
    })
    assert response.status_code == 201, response.text
    return response.json()


def _insert_bot_series(closes, *, latest_open=None, one_minute_price="100"):
    now = datetime.now(timezone.utc)
    if latest_open is None:
        boundary = now.replace(minute=(now.minute // 15) * 15, second=0, microsecond=0)
        latest_open = boundary - timedelta(minutes=15)
    interval = timedelta(minutes=15)
    rows = []
    for index, close in enumerate(closes):
        price = Decimal(str(close))
        open_ts = latest_open - interval * (len(closes) - index - 1)
        rows.append({
            "exchange": market.EXCHANGE,
            "market": market.MARKET,
            "symbol": "BTCUSDT",
            "timeframe": "15m",
            "open_ts": open_ts,
            "open": format(price, "f"),
            "high": format(price + Decimal("1"), "f"),
            "low": format(max(Decimal("0.00000001"), price - Decimal("1")), "f"),
            "close": format(price, "f"),
            "volume": "10",
            "is_closed": True,
            "signal": 0,
        })
    price = Decimal(one_minute_price)
    rows.append({
        "exchange": market.EXCHANGE,
        "market": market.MARKET,
        "symbol": "BTCUSDT",
        "timeframe": "1m",
        "open_ts": now.replace(second=0, microsecond=0),
        "open": format(price, "f"),
        "high": format(price + Decimal("1"), "f"),
        "low": format(max(Decimal("0.00000001"), price - Decimal("1")), "f"),
        "close": format(price, "f"),
        "volume": "10",
        "is_closed": False,
        "signal": 0,
    })

    async def add(connection):
        statement = pg_insert(candles).values(rows)
        await connection.execute(statement.on_conflict_do_update(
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
        ))

    database(add)
    set_book(one_minute_price)
    return latest_open


def _insert_one_minute_bot_series(closes, *, latest_open, missing_index=None):
    interval = timedelta(minutes=1)
    rows = []
    for index, close in enumerate(closes):
        if index == missing_index:
            continue
        price = Decimal(str(close))
        rows.append({
            "exchange": market.EXCHANGE,
            "market": market.MARKET,
            "symbol": "BTCUSDT",
            "timeframe": "1m",
            "open_ts": latest_open - interval * (len(closes) - index - 1),
            "open": format(price, "f"),
            "high": format(price + Decimal("1"), "f"),
            "low": format(max(Decimal("0.00000001"), price - Decimal("1")), "f"),
            "close": format(price, "f"),
            "volume": "10",
            "is_closed": True,
            "signal": 0,
        })

    async def add(connection):
        statement = pg_insert(candles).values(rows)
        await connection.execute(statement.on_conflict_do_update(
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
        ))

    database(add)
    set_book("100")


def _set_bot_candle_closed(open_ts, is_closed):
    async def update_candle(connection):
        await connection.execute(update(candles).where(
            candles.c.exchange == market.EXCHANGE,
            candles.c.market == market.MARKET,
            candles.c.symbol == "BTCUSDT",
            candles.c.timeframe == "15m",
            candles.c.open_ts == open_ts,
        ).values(is_closed=is_closed))
    database(update_candle)


def run_matcher():
    engine = create_engine()

    async def match():
        try:
            return await trading.match_limit_orders(engine)
        finally:
            await engine.dispose()

    return asyncio.run(match())


def order_fills(client, headers, order_id):
    response = client.get(f"/paper/orders/{order_id}/fills", headers=headers)
    assert response.status_code == 200, response.text
    return [(fill["price"], fill["quantity"], fill["fee"], fill["liquidity"]) for fill in response.json()["fills"]]


def _run_bot_cycle(now=None):
    engine = create_engine()

    async def run():
        try:
            return await bots.run_paper_bots(engine, now=now)
        finally:
            await engine.dispose()

    return asyncio.run(run())


def test_market_buy_and_sell_apply_usdt_fee_and_base_asset_balance(client, headers):
    insert_btc_bars(price="100")

    bought = client.post("/paper/orders", headers=headers, json={
        "symbol": "BTCUSDT", "side": "BUY", "type": "MARKET", "quantity": "1",
    })
    assert bought.status_code == 201, bought.text
    buy_order = bought.json()
    assert (buy_order["status"], buy_order["fill_price"], buy_order["fee"]) == ("filled", "100.00000000", "0.10000000")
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


def test_manual_order_create_and_cancel_write_intervention_audits(client, headers):
    username = auth.admin_username()

    async def latest_order_audit(connection):
        return (await connection.execute(
            select(audit_log.c.id).where(
                audit_log.c.username == username,
                audit_log.c.action.in_(("paper.order.create", "paper.order.cancel")),
            ).order_by(audit_log.c.id.desc()).limit(1)
        )).mappings().first()

    before = database(latest_order_audit)
    before_id = before["id"] if before else 0
    order_response = client.post("/paper/orders", headers=headers, json={
        "symbol": "BTCUSDT", "side": "BUY", "type": "LIMIT", "quantity": "1", "limit_price": "100",
    })
    assert order_response.status_code == 201, order_response.text
    order = order_response.json()
    assert client.post(f"/paper/orders/{order['id']}/cancel", headers=headers).status_code == 200

    async def new_order_audits(connection):
        return (await connection.execute(
            select(audit_log.c.action, audit_log.c.detail).where(
                audit_log.c.username == username,
                audit_log.c.action.in_(("paper.order.create", "paper.order.cancel")),
                audit_log.c.id > before_id,
            ).order_by(audit_log.c.id)
        )).mappings().all()

    audits = database(new_order_audits)
    assert [row["action"] for row in audits] == ["paper.order.create", "paper.order.cancel"]
    assert audits[0]["detail"] == {
        "order_id": order["id"],
        "bot_id": None,
        "target_bot_order": False,
        "symbol": "BTCUSDT",
        "side": "BUY",
        "type": "LIMIT",
        "quantity": "1.00000000",
        "operator_reason": "operator submitted manual paper order",
        "evidence_window": "split_or_invalidate_per_ADR039",
        "limit_price": "100.00000000",
        "before_status": None,
        "after_status": "open",
        "filled_quantity": "0",
    }
    assert audits[1]["detail"] == {
        "order_id": order["id"],
        "bot_id": None,
        "target_bot_order": False,
        "symbol": "BTCUSDT",
        "side": "BUY",
        "type": "LIMIT",
        "quantity": "1.00000000",
        "operator_reason": "operator cancelled paper order",
        "evidence_window": "split_or_invalidate_per_ADR039",
        "limit_price": "100.00000000",
        "before_status": "open",
        "after_status": "cancelled",
    }

    rejected = client.post("/paper/orders", headers=headers, json={
        "symbol": "BTCUSDT", "side": "BUY", "type": "LIMIT", "quantity": "0.00000001", "limit_price": "1",
    })
    assert rejected.status_code == 422
    assert len(database(new_order_audits)) == 2


def test_bot_order_create_is_not_manual_audit_but_operator_cancel_is(client, headers):
    username = auth.admin_username()
    bot = _create_sma_bot(client, headers)

    async def latest_order_audit(connection):
        return (await connection.execute(
            select(audit_log.c.id).where(
                audit_log.c.username == username,
                audit_log.c.action.in_(("paper.order.create", "paper.order.cancel")),
            ).order_by(audit_log.c.id.desc()).limit(1)
        )).mappings().first()

    before = database(latest_order_audit)
    before_id = before["id"] if before else 0

    async def place_bot_order(connection):
        order = await trading._place_order(
            connection,
            username,
            PaperOrderRequest(symbol="BTCUSDT", side="BUY", type="LIMIT", quantity="1", limit_price="100"),
            datetime.now(timezone.utc),
            bot_id=UUID(bot["id"]),
            books=trading.Books(books={"BTCUSDT": None}),
        )
        return dict(order)

    placed = database(place_bot_order)
    cancelled = client.post(f"/paper/orders/{placed['id']}/cancel", headers=headers)
    assert cancelled.status_code == 200, cancelled.text

    async def new_order_audits(connection):
        return (await connection.execute(
            select(audit_log.c.action, audit_log.c.detail).where(
                audit_log.c.username == username,
                audit_log.c.action.in_(("paper.order.create", "paper.order.cancel")),
                audit_log.c.id > before_id,
            ).order_by(audit_log.c.id)
        )).mappings().all()

    audits = database(new_order_audits)
    assert [row["action"] for row in audits] == ["paper.order.cancel"]
    assert audits[0]["detail"]["order_id"] == str(placed["id"])
    assert audits[0]["detail"]["bot_id"] == bot["id"]
    assert audits[0]["detail"]["target_bot_order"] is True
    assert audits[0]["detail"]["before_status"] == "open"
    assert audits[0]["detail"]["after_status"] == "cancelled"


def test_resting_limit_buy_fills_at_limit_as_maker_when_the_ask_trades_through(client, headers):
    insert_btc_bars(price="100")
    set_book(bid="99", ask="101")
    order_response = client.post("/paper/orders", headers=headers, json={
        "symbol": "BTCUSDT", "side": "BUY", "type": "LIMIT", "quantity": "1", "limit_price": "100",
    })
    assert order_response.status_code == 201, order_response.text
    order = order_response.json()
    assert (order["status"], order["reserved"], order["filled_quantity"]) == ("open", "100.10000000", "0")
    set_book(bid="99", ask="100")
    assert run_matcher() == 0
    set_book(bid="98", ask="99.5")
    assert run_matcher() == 1
    rows = client.get("/paper/orders?status=filled", headers=headers).json()["orders"]
    filled = next(row for row in rows if row["id"] == order["id"])
    assert (filled["status"], filled["fill_price"], filled["fee"], filled["reserved"]) == (
        "filled", "100.00000000", "0.10000000", "0",
    )
    assert order_fills(client, headers, order["id"]) == [
        ("100.00000000", "1.00000000", "0.10000000", "maker"),
    ]
    current = balance(headers, client)
    assert current["USDT"] == ("9899.90000000", "0.00000000")
    assert current["BTC"][0] == "1.00000000"


def test_marketable_limit_buy_takes_the_book_price_on_placement(client, headers):
    insert_btc_bars(price="90")
    order = client.post("/paper/orders", headers=headers, json={
        "symbol": "BTCUSDT", "side": "BUY", "type": "LIMIT", "quantity": "1", "limit_price": "100",
    }).json()
    assert (order["status"], order["fill_price"], order["fee"], order["reserved"]) == (
        "filled", "90.00000000", "0.09000000", "0",
    )
    assert order_fills(client, headers, order["id"]) == [("90.00000000", "1.00000000", "0.09000000", "taker")]
    assert balance(headers, client)["USDT"] == ("9909.91000000", "0.00000000")


def test_market_order_walks_levels_with_the_participation_cap(client, headers):
    insert_btc_bars(price="100")
    set_book(bids=[["99", "8"]], asks=[["100", "2"], ["101", "2"], ["102", "8"]])
    order = client.post("/paper/orders", headers=headers, json={
        "symbol": "BTCUSDT", "side": "BUY", "type": "MARKET", "quantity": "1.5",
    }).json()
    assert order_fills(client, headers, order["id"]) == [
        ("100.00000000", "0.50000000", "0.05000000", "taker"),
        ("101.00000000", "0.50000000", "0.05050000", "taker"),
        ("102.00000000", "0.50000000", "0.05100000", "taker"),
    ]
    assert (order["status"], order["fill_price"], order["fee"]) == ("filled", "101.00000000", "0.15150000")
    assert balance(headers, client)["USDT"][0] == "9848.34850000"
    too_big = client.post("/paper/orders", headers=headers, json={
        "symbol": "BTCUSDT", "side": "BUY", "type": "MARKET", "quantity": "4",
    })
    assert (too_big.status_code, too_big.json()) == (409, {"detail": "insufficient_liquidity"})


def test_limit_order_fills_partially_then_completes_and_cancel_releases_the_rest(client, headers):
    insert_btc_bars(price="100")
    set_book(bids=[["99", "8"]], asks=[["100", "2"], ["103", "8"]])
    order = client.post("/paper/orders", headers=headers, json={
        "symbol": "BTCUSDT", "side": "BUY", "type": "LIMIT", "quantity": "2", "limit_price": "101",
    }).json()
    assert (order["status"], order["filled_quantity"], order["fill_price"], order["reserved"]) == (
        "partially_filled", "0.50000000", "100.00000000", "151.65150000",
    )
    assert balance(headers, client)["USDT"] == ("9798.29850000", "151.65150000")
    listed = client.get("/paper/orders?status=open", headers=headers).json()["orders"]
    assert [row["id"] for row in listed] == [order["id"]]
    set_book(bids=[["99", "8"]], asks=[["100.5", "2"], ["103", "8"]])
    assert run_matcher() == 1
    assert order_fills(client, headers, order["id"]) == [
        ("100.00000000", "0.50000000", "0.05000000", "taker"),
        ("101.00000000", "0.50000000", "0.05050000", "maker"),
    ]
    cancelled = client.post(f"/paper/orders/{order['id']}/cancel", headers=headers).json()
    assert (cancelled["status"], cancelled["filled_quantity"], cancelled["reserved"]) == (
        "cancelled", "1.00000000", "0",
    )
    current = balance(headers, client)
    assert current["USDT"] == ("9899.39950000", "0.00000000")
    assert current["BTC"][0] == "1.00000000"


def test_order_symbol_filter_runs_before_limit(client, headers):
    now = datetime.now(timezone.utc)
    older, newer = uuid4(), uuid4()

    async def seed(connection):
        for id_, symbol, created_at in ((older, "BTCUSDT", now - timedelta(minutes=1)), (newer, "ETHUSDT", now)):
            await connection.execute(insert(paper_trade_orders).values(
                id=id_, username=auth.admin_username(), symbol=symbol, side="BUY", type="LIMIT",
                quantity=Decimal("1"), limit_price=Decimal("10"), status="cancelled", created_at=created_at,
            ))

    database(seed)
    for query, expected in (("limit=1", newer), ("limit=1&symbol=BTCUSDT", older)):
        response = client.get(f"/paper/orders?{query}", headers=headers)
        assert response.status_code == 200, response.text
        assert [row["id"] for row in response.json()["orders"]] == [str(expected)]


def test_cancel_non_open_order_returns_conflict(client, headers):
    insert_btc_bars(price="100")
    order = client.post("/paper/orders", headers=headers, json={
        "symbol": "BTCUSDT", "side": "BUY", "type": "MARKET", "quantity": "1",
    }).json()
    response = client.post(f"/paper/orders/{order['id']}/cancel", headers=headers)
    assert response.status_code == 409
    assert response.json() == {"detail": "order_not_open"}


def test_market_order_rejects_without_a_book(client, headers):
    insert_btc_bars(price="100")
    set_book()
    response = client.post("/paper/orders", headers=headers, json={
        "symbol": "BTCUSDT", "side": "BUY", "type": "MARKET", "quantity": "1",
    })
    assert response.status_code == 503
    assert response.json() == {"detail": "depth_unavailable"}


def test_limit_order_waits_without_a_book(client, headers):
    insert_btc_bars(price="100")
    set_book()
    response = client.post("/paper/orders", headers=headers, json={
        "symbol": "BTCUSDT", "side": "BUY", "type": "LIMIT", "quantity": "1", "limit_price": "100",
    })
    assert response.status_code == 201, response.text
    assert run_matcher() == 0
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
    set_book(bid="103", ask="104")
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


def test_order_placement_serializes_with_a_committing_global_halt():
    username = auth.admin_username()
    set_global_halt(False)
    engine = create_engine()

    async def scenario():
        try:
            books = trading.Books(books={"BTCUSDT": {
                "bids": [(Decimal("99"), Decimal("1000"))],
                "asks": [(Decimal("101"), Decimal("1000"))],
            }})

            async def place():
                try:
                    order = await trading.create_order(engine, username, PaperOrderRequest(
                        symbol="BTCUSDT", side="BUY", type="LIMIT",
                        quantity="0.1", limit_price="100",
                    ), books)
                    return 201, order.status
                except HTTPException as error:
                    return error.status_code, error.detail

            lock_seen, outcome = await _race_global_halt(engine, place)
            async with engine.connect() as connection:
                orders = (await connection.execute(
                    select(paper_trade_orders.c.id).where(paper_trade_orders.c.username == username)
                )).all()
            return lock_seen, outcome, len(orders)
        finally:
            await engine.dispose()

    try:
        assert asyncio.run(scenario()) == (True, (409, "global_halt"), 0)
    finally:
        set_global_halt(False)


def test_matching_serializes_with_a_committing_global_halt():
    username = auth.admin_username()
    set_global_halt(False)
    # Keep the worker's shared Redis book non-crossing while this test controls the injected book.
    set_book(bid="99", ask="120")
    engine = create_engine()

    async def scenario():
        try:
            book = {
                "bids": [(Decimal("99"), Decimal("1000"))],
                "asks": [(Decimal("120"), Decimal("1000"))],
            }
            books = trading.Books(books={"BTCUSDT": book})
            order = await trading.create_order(engine, username, PaperOrderRequest(
                symbol="BTCUSDT", side="BUY", type="LIMIT",
                quantity="0.1", limit_price="100",
            ), books)
            assert order.status == "open"
            book["asks"] = [(Decimal("99"), Decimal("1000"))]

            async def match():
                return await trading._match_limit_orders(engine, books)

            lock_seen, matched = await _race_global_halt(engine, match)
            async with engine.connect() as connection:
                status = await connection.scalar(
                    select(paper_trade_orders.c.status).where(paper_trade_orders.c.id == order.id)
                )
            return lock_seen, matched, status
        finally:
            await engine.dispose()

    try:
        assert asyncio.run(scenario()) == (True, 0, "open")
    finally:
        set_global_halt(False)


def test_global_halt_prevents_matching_and_stop_triggers(client, headers):
    def global_halt(value):
        async def set_value(connection):
            await connection.execute(
                update(trading_controls).where(trading_controls.c.id == 1).values(global_halt=value)
            )
        database(set_value)

    global_halt(False)
    insert_btc_bars(price="110")
    set_book(bid="119", ask="120")
    limit = client.post("/paper/orders", headers=headers, json={
        "symbol": "BTCUSDT", "side": "BUY", "type": "LIMIT", "quantity": "0.1", "limit_price": "110",
    })
    stop = client.post("/paper/orders", headers=headers, json={
        "symbol": "BTCUSDT", "side": "BUY", "type": "STOP_LIMIT",
        "quantity": "0.1", "stop_price": "105", "limit_price": "110",
    })
    assert limit.status_code == stop.status_code == 201, (limit.text, stop.text)
    limit_id, stop_id = limit.json()["id"], stop.json()["id"]

    global_halt(True)
    try:
        assert run_matcher() == 0
        opened = client.get("/paper/orders?status=open", headers=headers).json()["orders"]
        states = {order["id"]: (order["status"], order["triggered_at"]) for order in opened}
        assert states[limit_id] == ("open", None)
        assert states[stop_id] == ("open", None)
        assert order_fills(client, headers, limit_id) == []
        assert order_fills(client, headers, stop_id) == []
    finally:
        global_halt(False)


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


def test_candles_end_filters_to_closed_bars_at_or_before_timestamp(client, headers):
    base = datetime(2000, 1, 1, tzinfo=timezone.utc)
    rows = [
        {
            "exchange": market.EXCHANGE,
            "market": market.MARKET,
            "symbol": "BTCUSDT",
            "timeframe": "1h",
            "open_ts": base + timedelta(hours=offset),
            "open": "100",
            "high": "101",
            "low": "99",
            "close": "100",
            "volume": "1",
            "is_closed": is_closed,
            "signal": 0,
        }
        for offset, is_closed in ((-1, False), (0, True), (1, True), (2, True))
    ]

    async def seed(connection):
        await connection.execute(insert(candles), rows)

    database(seed)
    end = int((base + timedelta(hours=1)).timestamp())
    response = client.get(
        f"/candles?symbol=BTCUSDT&interval=1h&end={end}",
        headers=headers,
    )
    assert response.status_code == 200, response.text
    assert [row["time"] for row in response.json()["candles"]] == [
        int(base.timestamp()),
        int((base + timedelta(hours=1)).timestamp()),
    ]
    invalid_responses = [
        client.get("/candles?symbol=BTCUSDT&interval=1h&end=-1", headers=headers),
        client.get(f"/candles?symbol=BTCUSDT&interval=1h&end={end}.5", headers=headers),
        client.get(
            "/candles?symbol=BTCUSDT&interval=1h&end=253402300800",
            headers=headers,
        ),
    ]
    assert [response.status_code for response in invalid_responses] == [422, 422, 422]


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


def risk_limits(client, headers, *, order="5000", position="50", loss="500", hedge="25"):
    response = client.put("/paper/risk", headers=headers, json={
        "max_order_notional_usdt": order,
        "max_position_pct": position,
        "daily_loss_limit_usdt": loss,
        "max_hedge_margin_pct": hedge,
    })
    assert response.status_code == 200, response.text
    return response.json()


def test_paper_risk_defaults_and_update_validation(client, headers):
    status = client.get("/paper/risk", headers=headers)
    assert status.status_code == 200, status.text
    assert status.json()["max_order_notional_usdt"] == "5000"
    assert status.json()["max_position_pct"] == "50"
    assert status.json()["daily_loss_limit_usdt"] == "500"
    assert status.json()["max_hedge_margin_pct"] == "25"
    assert status.json()["hedge_margin_usdt"] == "0.00000000"
    assert status.json()["hedge_margin_pct"] == "0.00000000"
    assert status.json()["halted"] is False
    base = {
        "max_order_notional_usdt": "5000",
        "max_position_pct": "50",
        "daily_loss_limit_usdt": "500",
        "max_hedge_margin_pct": "25",
    }
    for field, value in (("max_order_notional_usdt", "0"), ("daily_loss_limit_usdt", "-1"),
                         ("max_position_pct", "101"), ("max_hedge_margin_pct", "0"),
                         ("max_hedge_margin_pct", "101")):
        invalid = {**base, field: value}
        assert client.put("/paper/risk", headers=headers, json=invalid).status_code == 422
    assert client.put("/paper/risk", headers=headers, json={**base, "unknown": "1"}).status_code == 422


def test_paper_risk_updates_are_audited(client, headers):
    username = auth.admin_username()

    async def new_risk_audits(connection, after_id=0):
        return (await connection.execute(
            select(audit_log.c.id, audit_log.c.detail).where(
                audit_log.c.username == username,
                audit_log.c.action == "paper.risk.update",
                audit_log.c.id > after_id,
            ).order_by(audit_log.c.id)
        )).mappings().all()

    assert client.get("/paper/risk", headers=headers).status_code == 200
    initial = database(new_risk_audits)
    initial_id = initial[-1]["id"] if initial else 0
    base = {
        "max_order_notional_usdt": "5000",
        "max_position_pct": "50",
        "daily_loss_limit_usdt": "500",
        "max_hedge_margin_pct": "25",
    }

    response = client.put("/paper/risk", headers=headers, json={**base, "max_hedge_margin_pct": "30"})
    assert response.status_code == 200, response.text
    assert response.json()["max_hedge_margin_pct"] == "30"
    audits = database(lambda connection: new_risk_audits(connection, initial_id))
    assert len(audits) == 1
    assert audits[0]["detail"] == {
        "operator_reason": "operator paper risk settings update",
        "before": {"max_hedge_margin_pct": "25"},
        "after": {"max_hedge_margin_pct": "30"},
        "evidence_window": "split",
    }

    old_updated_at = datetime.now(timezone.utc) - timedelta(days=1)
    database(lambda connection: connection.execute(update(paper_risk_settings).where(
        paper_risk_settings.c.username == username,
    ).values(updated_at=old_updated_at)))
    unchanged = client.put("/paper/risk", headers=headers, json={**base, "max_hedge_margin_pct": "30"})
    assert unchanged.status_code == 200, unchanged.text
    assert len(database(lambda connection: new_risk_audits(connection, initial_id))) == 1
    async def risk_updated_at(connection):
        return (await connection.execute(
            select(paper_risk_settings.c.updated_at).where(paper_risk_settings.c.username == username)
        )).scalar_one()

    assert database(risk_updated_at) == old_updated_at

    response = client.put("/paper/risk", headers=headers, json={
        **base,
        "daily_loss_limit_usdt": "400",
        "max_hedge_margin_pct": "30",
    })
    assert response.status_code == 200, response.text
    audits = database(lambda connection: new_risk_audits(connection, initial_id))
    assert len(audits) == 2
    assert audits[1]["detail"]["before"] == {"daily_loss_limit_usdt": "500"}
    assert audits[1]["detail"]["after"] == {"daily_loss_limit_usdt": "400"}
    assert audits[1]["detail"]["evidence_window"] == "split"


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

    async def latest_control_audit(connection):
        return (await connection.execute(
            select(audit_log.c.id).where(
                audit_log.c.username == username,
                audit_log.c.action.in_(("paper.halt", "paper.resume")),
            ).order_by(audit_log.c.id.desc()).limit(1)
        )).mappings().first()

    before = database(latest_control_audit)
    before_id = before["id"] if before else 0
    set_balance(username, "BTC", "1")
    insert_btc_bars(price="100")
    set_book(bid="99", ask="101")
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
    repeated_halt = client.post("/paper/risk/halt", headers=headers)
    assert repeated_halt.status_code == 200, repeated_halt.text
    assert repeated_halt.json()["cancelled_orders"] == 0
    assert repeated_halt.json()["halted_at"] == halted.json()["halted_at"]
    assert client.post("/paper/risk/resume", headers=headers).status_code == 200
    assert client.post("/paper/risk/resume", headers=headers).status_code == 200

    async def new_control_audits(connection):
        return (await connection.execute(
            select(audit_log.c.action, audit_log.c.detail).where(
                audit_log.c.username == username,
                audit_log.c.action.in_(("paper.halt", "paper.resume")),
                audit_log.c.id > before_id,
            ).order_by(audit_log.c.id)
        )).mappings().all()

    audits = database(new_control_audits)
    assert [row["action"] for row in audits] == ["paper.halt", "paper.resume"]
    assert audits[0]["detail"]["before_halted"] is False
    assert audits[0]["detail"]["after_halted"] is True
    assert audits[0]["detail"]["cancelled_orders"] == 2
    assert audits[1]["detail"] == {
        "before_halted": True,
        "after_halted": False,
        "operator_reason": "operator requested resume",
        "evidence_window": "split_or_invalidate_per_ADR039",
    }
    insert_btc_bars(price="100")
    accepted = client.post("/paper/orders", headers=headers, json={
        "symbol": "BTCUSDT", "side": "BUY", "type": "LIMIT", "quantity": "1", "limit_price": "100",
    })
    assert accepted.status_code == 201, accepted.text


def test_repeated_paper_resume_does_not_touch_settings_row(client, headers):
    username = auth.admin_username()
    assert client.post("/paper/risk/resume", headers=headers).status_code == 200
    old_updated_at = datetime.now(timezone.utc) - timedelta(days=1)
    database(lambda connection: connection.execute(update(paper_risk_settings).where(
        paper_risk_settings.c.username == username,
    ).values(updated_at=old_updated_at)))

    async def row_state(connection):
        return (await connection.execute(
            select(
                paper_risk_settings.c.halted,
                paper_risk_settings.c.halted_at,
                paper_risk_settings.c.updated_at,
            ).where(paper_risk_settings.c.username == username)
        )).one()

    before = database(row_state)
    assert client.post("/paper/risk/resume", headers=headers).status_code == 200
    assert database(row_state) == before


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


def test_buy_requires_marks_for_all_existing_holdings(client, headers):
    insert_btc_bars(price="100", one_minute_price="100")
    balance(headers, client)
    username = auth.admin_username()
    set_balance(username, "DOGE", "1")

    response = client.post("/paper/orders", headers=headers, json={
        "symbol": "BTCUSDT", "side": "BUY", "type": "LIMIT", "quantity": "1", "limit_price": "100",
    })

    assert response.status_code == 503, response.text
    assert response.json()["detail"] == "price_unavailable"

    async def snapshot_rows(connection):
        return (await connection.execute(
            select(paper_equity_snapshots.c.day).where(paper_equity_snapshots.c.username == username)
        )).all()
    assert database(snapshot_rows) == []


def test_risk_equity_flags_a_stale_holding_mark():
    now = datetime.now(timezone.utc)
    stale_open = (now - timedelta(minutes=10)).replace(second=0, microsecond=0)

    async def measure(connection):
        await connection.execute(delete(candles).where(
            candles.c.exchange == market.EXCHANGE,
            candles.c.market == market.MARKET,
            candles.c.symbol == "QTSTALEUSDT",
        ))
        await connection.execute(insert(candles).values(
            exchange=market.EXCHANGE,
            market=market.MARKET,
            symbol="QTSTALEUSDT",
            timeframe="1m",
            open_ts=stale_open,
            open="0.1", high="0.1", low="0.1", close="0.1",
            volume="10", is_closed=True, signal=0,
        ))
        balances = {
            "USDT": {"free": Decimal("10000"), "locked": Decimal("0")},
            "QTSTALE": {"free": Decimal("1"), "locked": Decimal("0")},
        }
        return await trading._risk_equity_usdt(connection, balances, now)

    try:
        equity, missing = database(measure)
        assert equity == Decimal("10000.00000000")
        assert missing == ("QTSTALE",)
    finally:
        database(lambda connection: connection.execute(delete(candles).where(
            candles.c.exchange == market.EXCHANGE,
            candles.c.market == market.MARKET,
            candles.c.symbol == "QTSTALEUSDT",
        )))


def test_matcher_pauses_buy_when_any_holding_mark_is_missing(client, headers):
    insert_btc_bars(price="100")
    set_book(bid="99", ask="101")
    balance(headers, client)
    username = auth.admin_username()
    order = client.post("/paper/orders", headers=headers, json={
        "symbol": "BTCUSDT", "side": "BUY", "type": "LIMIT", "quantity": "1", "limit_price": "100",
    })
    assert order.status_code == 201, order.text
    order_id = order.json()["id"]
    database(lambda connection: connection.execute(delete(paper_equity_snapshots).where(
        paper_equity_snapshots.c.username == username,
    )))
    set_balance(username, "DOGE", "1")
    set_book(bid="100.5", ask="99.5")

    engine = create_engine()
    try:
        assert asyncio.run(trading.match_limit_orders(engine)) == 0
    finally:
        asyncio.run(engine.dispose())

    orders = client.get("/paper/orders?limit=50", headers=headers).json()["orders"]
    assert {row["id"]: row["status"] for row in orders}[order_id] == "open"

    async def snapshot_rows(connection):
        return (await connection.execute(
            select(paper_equity_snapshots.c.day).where(paper_equity_snapshots.c.username == username)
        )).all()
    assert database(snapshot_rows) == []


def test_matcher_pauses_daily_loss_buys_but_fills_sells(client, headers):
    insert_btc_bars(price="100")
    set_book(bid="99", ask="101")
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
    # Crossed on purpose: both resting orders are traded through, only the sell may fill.
    set_book(bid="100.5", ask="99.5")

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
    set_book(bid="99", ask="101")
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
    set_book(bid="98", ask="99.5")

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
    set_book(bid="99", ask="101")
    order = client.post("/paper/orders", headers=headers, json={
        "symbol": "BTCUSDT", "side": "BUY", "type": "LIMIT", "quantity": "1", "limit_price": "100",
    })
    assert order.status_code == 201, order.text
    database(lambda connection: connection.execute(update(paper_risk_settings).where(
        paper_risk_settings.c.username == username,
    ).values(halted=True)))
    set_book("90")
    engine = create_engine()
    async def match():
        try:
            return await trading.match_limit_orders(engine)
        finally:
            await engine.dispose()
    assert asyncio.run(match()) == 0
    assert client.get("/paper/orders?status=open", headers=headers).json()["orders"][0]["status"] == "open"


def test_new_bot_does_not_trade_candles_that_predate_its_start(client, headers):
    latest_open = _insert_bot_series([3, 2, 1, 3])
    bot = _create_sma_bot(client, headers)
    assert bot["status"] == "running"
    assert datetime.fromisoformat(bot["last_candle_open_ts"].replace("Z", "+00:00")) >= latest_open

    assert client.post(f"/paper/bots/{bot['id']}/stop", headers=headers).status_code == 200
    latest_after_start = latest_open + timedelta(minutes=15)
    _insert_bot_series([3, 2, 1, 3, 4], latest_open=latest_after_start)
    started = client.post(f"/paper/bots/{bot['id']}/start", headers=headers)
    assert started.status_code == 200, started.text
    assert datetime.fromisoformat(
        started.json()["last_candle_open_ts"].replace("Z", "+00:00")
    ) >= latest_after_start

    assert _run_bot_cycle() == 0
    assert client.get("/paper/orders?limit=50", headers=headers).json()["orders"] == []
    assert client.get(f"/paper/bots/{bot['id']}/events", headers=headers).json()["events"] == []


def test_repeated_bot_stop_does_not_touch_row_or_audit(client, headers):
    _insert_bot_series([3, 2, 1, 3])
    bot = _create_sma_bot(client, headers)
    assert client.post(f"/paper/bots/{bot['id']}/stop", headers=headers).status_code == 200
    old_updated_at = datetime.now(timezone.utc) - timedelta(days=1)
    database(lambda connection: connection.execute(update(paper_bots).where(
        paper_bots.c.id == UUID(bot["id"]),
    ).values(updated_at=old_updated_at)))

    async def state_and_audits(connection):
        row = (await connection.execute(select(
            paper_bots.c.status,
            paper_bots.c.last_candle_open_ts,
            paper_bots.c.updated_at,
        ).where(paper_bots.c.id == UUID(bot["id"])))).one()
        audits = (await connection.execute(select(audit_log.c.id).where(
            audit_log.c.action == "paper.bot.stop",
            audit_log.c.detail["bot_id"].astext == bot["id"],
        ))).all()
        return row, len(audits)

    before = database(state_and_audits)
    assert client.post(f"/paper/bots/{bot['id']}/stop", headers=headers).status_code == 200
    assert database(state_and_audits) == before


def test_effective_repeated_bot_stop_audits_residual_cancellation(client, headers):
    _insert_bot_series([3, 2, 1, 3])
    bot = _create_sma_bot(client, headers)
    assert client.post(f"/paper/bots/{bot['id']}/stop", headers=headers).status_code == 200
    intent_id = uuid4()
    database(lambda connection: connection.execute(insert(paper_bot_intents).values(
        id=intent_id,
        bot_id=UUID(bot["id"]),
        exchange=market.EXCHANGE,
        market=market.MARKET,
        symbol="BTCUSDT",
        timeframe="15m",
        open_ts=datetime.now(timezone.utc),
        action="BUY",
        status="pending",
    )))

    assert client.post(f"/paper/bots/{bot['id']}/stop", headers=headers).status_code == 200

    async def outcome(connection):
        intent = (await connection.execute(select(
            paper_bot_intents.c.status, paper_bot_intents.c.detail,
        ).where(paper_bot_intents.c.id == intent_id))).one()
        audit = (await connection.execute(select(audit_log.c.detail).where(
            audit_log.c.action == "paper.bot.stop",
            audit_log.c.detail["bot_id"].astext == bot["id"],
        ).order_by(audit_log.c.id.desc()).limit(1))).scalar_one()
        return intent, audit

    intent, audit = database(outcome)
    assert intent == ("cancelled", "bot_stopped")
    assert audit["cancelled_intents"] == 1


def test_restart_cancelled_intent_is_not_marked_as_stopped(client, headers):
    _insert_bot_series([3, 2, 1, 3])
    bot = _create_sma_bot(client, headers)
    intent_id = uuid4()
    database(lambda connection: connection.execute(insert(paper_bot_intents).values(
        id=intent_id,
        bot_id=UUID(bot["id"]),
        exchange=market.EXCHANGE,
        market=market.MARKET,
        symbol="BTCUSDT",
        timeframe="15m",
        open_ts=datetime.now(timezone.utc),
        action="BUY",
        status="pending",
    )))

    assert client.post(f"/paper/bots/{bot['id']}/start", headers=headers).status_code == 200

    async def outcome(connection):
        intent = (await connection.execute(select(
            paper_bot_intents.c.status, paper_bot_intents.c.detail,
        ).where(paper_bot_intents.c.id == intent_id))).one()
        audit = (await connection.execute(select(audit_log.c.detail).where(
            audit_log.c.action == "paper.bot.start",
            audit_log.c.detail["bot_id"].astext == bot["id"],
        ).order_by(audit_log.c.id.desc()).limit(1))).scalar_one()
        return intent, audit

    intent, audit = database(outcome)
    assert intent == ("cancelled", "bot_restarted")
    assert audit["cancelled_intents"] == 1


def test_bot_uses_only_the_contiguous_candles_after_a_gap(client, headers):
    interval = timedelta(minutes=15)
    now = datetime.now(timezone.utc)
    floor = now.replace(minute=(now.minute // 15) * 15, second=0, microsecond=0)
    baseline = _insert_bot_series([3, 2, 1], latest_open=floor - interval * 4)
    bot = _create_sma_bot(client, headers)
    _insert_bot_series([4, 5], latest_open=baseline + interval * 3)
    original_gap_status = []

    async def clear_gap_status(connection):
        original_gap_status.extend(dict(row) for row in (
            await connection.execute(select(market_series_state).where(
                market_series_state.c.exchange == market.EXCHANGE,
                market_series_state.c.market == market.MARKET,
                market_series_state.c.symbol == "BTCUSDT",
                market_series_state.c.timeframe == "15m",
            ))
        ).mappings())
        await connection.execute(delete(market_series_state).where(
            market_series_state.c.exchange == market.EXCHANGE,
            market_series_state.c.market == market.MARKET,
            market_series_state.c.symbol == "BTCUSDT",
            market_series_state.c.timeframe == "15m",
        ))

    try:
        database(clear_gap_status)
        assert not database(lambda connection: bots.decide(connection, bot["id"], now))
        assert client.get(f"/paper/bots/{bot['id']}/events", headers=headers).json()["events"] == []
    finally:
        async def restore_gap_status(connection):
            await connection.execute(delete(market_series_state).where(
                market_series_state.c.exchange == market.EXCHANGE,
                market_series_state.c.market == market.MARKET,
                market_series_state.c.symbol == "BTCUSDT",
                market_series_state.c.timeframe == "15m",
            ))
            if original_gap_status:
                await connection.execute(insert(market_series_state), original_gap_status)

        database(restore_gap_status)


def test_one_minute_paper_bot_decides_and_executes_closed_candles(client, headers):
    async def clear_gap_state(connection):
        original = [dict(row) for row in (await connection.execute(
            select(market_series_state).where(
                market_series_state.c.exchange == market.EXCHANGE,
                market_series_state.c.market == market.MARKET,
                market_series_state.c.symbol == "BTCUSDT",
                market_series_state.c.timeframe == "1m",
            )
        )).mappings()]
        await connection.execute(delete(market_series_state).where(
            market_series_state.c.exchange == market.EXCHANGE,
            market_series_state.c.market == market.MARKET,
            market_series_state.c.symbol == "BTCUSDT",
            market_series_state.c.timeframe == "1m",
        ))
        return original

    original_gap_state = database(clear_gap_state)
    try:
        bot = _create_sma_bot(client, headers, name="One-minute bot", interval="1m")
        baseline = datetime.fromisoformat(bot["last_candle_open_ts"].replace("Z", "+00:00"))
        first_latest_open = baseline + timedelta(minutes=1)
        _insert_one_minute_bot_series(
            [300, 200, 100, 300, 400], latest_open=first_latest_open, missing_index=2,
        )
        first_close = first_latest_open + timedelta(minutes=1)
        assert not database(lambda connection: bots.decide(connection, bot["id"], first_close))
        assert _intents(bot["id"]) == []

        latest_open = first_latest_open + timedelta(minutes=1)
        _insert_one_minute_bot_series([300, 200, 100, 300, 400], latest_open=latest_open)
        now = latest_open + timedelta(minutes=1)

        assert database(lambda connection: bots.decide(connection, bot["id"], now))
        assert _intents(bot["id"]) == [("BUY", "pending", None)]
        assert _run_bot_cycle(now=now) == 1
        orders = client.get("/paper/orders?limit=50", headers=headers).json()["orders"]
        assert len(orders) == 1
        assert (orders[0]["side"], orders[0]["status"], orders[0]["bot_id"]) == (
            "BUY", "filled", bot["id"],
        )
    finally:
        async def restore_gap_state(connection):
            await connection.execute(delete(market_series_state).where(
                market_series_state.c.exchange == market.EXCHANGE,
                market_series_state.c.market == market.MARKET,
                market_series_state.c.symbol == "BTCUSDT",
                market_series_state.c.timeframe == "1m",
            ))
            if original_gap_state:
                await connection.execute(insert(market_series_state), original_gap_state)

        database(restore_gap_state)


def test_one_minute_exchange_bot_requires_walk_forward_research(client, headers):
    response = client.post("/paper/bots", headers=headers, json={
        "name": "One-minute exchange bot",
        "symbol": "BTCUSDT",
        "interval": "1m",
        "strategy": "sma_cross",
        "params": {"fast": 2, "slow": 3},
        "order_notional_usdt": "100",
        "venue": "exchange",
    })
    assert response.status_code == 409
    assert response.json() == {"detail": "research_required"}


def test_create_baselines_an_unclosed_candle_that_already_ended(client, headers):
    now = datetime.now(timezone.utc)
    interval = timedelta(minutes=15)
    floor = datetime.fromtimestamp(int(now.timestamp()) // 900 * 900, timezone.utc)
    latest_open = floor - interval * 2
    _insert_bot_series([3, 2, 1, 3, 4], latest_open=latest_open)
    _set_bot_candle_closed(latest_open, False)

    bot = _create_sma_bot(client, headers)
    assert datetime.fromisoformat(bot["last_candle_open_ts"].replace("Z", "+00:00")) >= latest_open

    _set_bot_candle_closed(latest_open, True)
    assert _run_bot_cycle(now=now + timedelta(seconds=1)) == 0
    assert client.get("/paper/orders?limit=50", headers=headers).json()["orders"] == []


def test_start_baselines_an_unclosed_candle_that_already_ended(client, headers):
    bot = _create_sma_bot(client, headers)
    assert client.post(f"/paper/bots/{bot['id']}/stop", headers=headers).status_code == 200

    now = datetime.now(timezone.utc)
    interval = timedelta(minutes=15)
    floor = datetime.fromtimestamp(int(now.timestamp()) // 900 * 900, timezone.utc)
    latest_open = floor - interval * 2
    _insert_bot_series([3, 2, 1, 3, 4], latest_open=latest_open)
    _set_bot_candle_closed(latest_open, False)

    started = client.post(f"/paper/bots/{bot['id']}/start", headers=headers)
    assert started.status_code == 200, started.text
    assert datetime.fromisoformat(
        started.json()["last_candle_open_ts"].replace("Z", "+00:00")
    ) >= latest_open

    _set_bot_candle_closed(latest_open, True)
    assert _run_bot_cycle(now=now + timedelta(seconds=1)) == 0
    assert client.get("/paper/orders?limit=50", headers=headers).json()["orders"] == []


def test_bot_runner_places_a_risk_gated_buy_once_and_deletes_order_reference(client, headers):
    baseline = _insert_bot_series([3, 2, 1, 3])
    bot = _create_sma_bot(client, headers)
    latest_open = baseline + timedelta(minutes=15)
    _insert_bot_series([3, 2, 1, 3, 4], latest_open=latest_open)

    assert _run_bot_cycle() == 1
    orders = client.get("/paper/orders?limit=50", headers=headers).json()["orders"]
    assert len(orders) == 1
    order = orders[0]
    assert (order["side"], order["type"], order["status"], order["bot_id"]) == (
        "BUY", "MARKET", "filled", bot["id"],
    )
    assert Decimal(order["quantity"]) == Decimal("1")
    listed = client.get("/paper/bots", headers=headers).json()["bots"][0]
    assert Decimal(listed["position_qty"]) == Decimal("1")
    assert listed["orders_count"] == 1
    events = client.get(f"/paper/bots/{bot['id']}/events", headers=headers).json()["events"]
    assert len(events) == 1
    assert (events[0]["action"], events[0]["order_id"]) == ("BUY", order["id"])

    assert _run_bot_cycle() == 0
    assert len(client.get("/paper/orders?limit=50", headers=headers).json()["orders"]) == 1
    assert client.delete(f"/paper/bots/{bot['id']}", headers=headers).status_code == 409
    assert client.post(f"/paper/bots/{bot['id']}/stop", headers=headers).status_code == 200
    assert client.delete(f"/paper/bots/{bot['id']}", headers=headers).status_code == 204
    order_after_delete = client.get("/paper/orders?limit=50", headers=headers).json()["orders"][0]
    assert order_after_delete["bot_id"] is None


def test_bot_buy_at_10_usdt_minimum_is_accepted(client, headers):
    _insert_bot_series([3, 2, 1, 3])
    bot = _create_sma_bot(client, headers, order_notional_usdt="10")
    baseline = datetime.fromisoformat(bot["last_candle_open_ts"].replace("Z", "+00:00"))
    _insert_bot_series(
        [3, 2, 1, 3, 4],
        latest_open=baseline + timedelta(minutes=15),
    )

    assert _run_bot_cycle() == 1
    orders = client.get("/paper/orders?limit=50", headers=headers).json()["orders"]
    assert len(orders) == 1
    assert (orders[0]["side"], orders[0]["status"], orders[0]["bot_id"]) == (
        "BUY", "filled", bot["id"],
    )
    assert Decimal(orders[0]["quantity"]) == Decimal("0.1")


def test_bot_runner_sells_the_position_quantity_on_a_cross_down(client, headers):
    baseline = _insert_bot_series([1, 2, 4, 2])
    bot = _create_sma_bot(client, headers)
    set_balance(auth.admin_username(), "BTC", "1")

    async def seed_position(connection):
        await connection.execute(update(paper_bots).where(
            paper_bots.c.id == bot["id"],
        ).values(position_qty=Decimal("1")))

    database(seed_position)
    latest_open = baseline + timedelta(minutes=15)
    _insert_bot_series([1, 2, 4, 2, 1], latest_open=latest_open)

    assert _run_bot_cycle() == 1
    order = client.get("/paper/orders?limit=50", headers=headers).json()["orders"][0]
    assert (order["side"], order["type"], order["bot_id"]) == ("SELL", "MARKET", bot["id"])
    assert Decimal(order["quantity"]) == Decimal("1")
    listed = client.get("/paper/bots", headers=headers).json()["bots"][0]
    assert Decimal(listed["position_qty"]) == Decimal("0")
    event = client.get(f"/paper/bots/{bot['id']}/events", headers=headers).json()["events"][0]
    assert (event["action"], event["order_id"]) == ("SELL", order["id"])


def test_bot_sell_with_reserved_holding_records_rejection_and_keeps_position(client, headers):
    _insert_bot_series([1, 2, 4, 2])
    bot = _create_sma_bot(client, headers)
    set_balance(auth.admin_username(), "BTC", "1")

    async def seed_position(connection):
        await connection.execute(update(paper_bots).where(
            paper_bots.c.id == bot["id"],
        ).values(position_qty=Decimal("1")))

    database(seed_position)
    reserved = client.post("/paper/orders", headers=headers, json={
        "symbol": "BTCUSDT",
        "side": "SELL",
        "type": "LIMIT",
        "quantity": "1",
        "limit_price": "200",
    })
    assert reserved.status_code == 201, reserved.text

    baseline = datetime.fromisoformat(bot["last_candle_open_ts"].replace("Z", "+00:00"))
    _insert_bot_series(
        [1, 2, 4, 2, 1],
        latest_open=baseline + timedelta(minutes=15),
    )
    assert _run_bot_cycle() == 0

    listed = client.get("/paper/bots", headers=headers).json()["bots"][0]
    assert Decimal(listed["position_qty"]) == Decimal("1")
    events = client.get(f"/paper/bots/{bot['id']}/events", headers=headers).json()["events"]
    assert len(events) == 1
    assert (events[0]["action"], events[0]["detail"]) == ("REJECTED", "insufficient_balance")


def test_manual_sell_clamps_bot_position_before_a_cross_up(client, headers):
    _insert_bot_series([1, 1, 1, 1])
    bot = _create_sma_bot(client, headers)
    set_balance(auth.admin_username(), "BTC", "1")

    async def seed_position(connection):
        await connection.execute(update(paper_bots).where(
            paper_bots.c.id == bot["id"],
        ).values(position_qty=Decimal("1")))

    database(seed_position)
    manual_sell = client.post("/paper/orders", headers=headers, json={
        "symbol": "BTCUSDT", "side": "SELL", "type": "MARKET", "quantity": "1",
    })
    assert manual_sell.status_code == 201, manual_sell.text

    baseline = datetime.fromisoformat(bot["last_candle_open_ts"].replace("Z", "+00:00"))
    _insert_bot_series(
        [3, 2, 1, 3, 4],
        latest_open=baseline + timedelta(minutes=15),
    )
    assert _run_bot_cycle() == 1

    orders = client.get("/paper/orders?limit=50", headers=headers).json()["orders"]
    bot_orders = [order for order in orders if order["bot_id"] == bot["id"]]
    assert len(bot_orders) == 1
    assert bot_orders[0]["side"] == "BUY"
    listed = client.get("/paper/bots", headers=headers).json()["bots"][0]
    assert Decimal(listed["position_qty"]) == Decimal("1")


def test_bot_waits_while_the_collector_reports_a_candle_gap(client, headers):
    baseline = _insert_bot_series([3, 2, 1, 3])
    _create_sma_bot(client, headers)
    _insert_bot_series([3, 2, 1, 3, 4], latest_open=baseline + timedelta(minutes=15))
    series = {"exchange": market.EXCHANGE, "market": market.MARKET, "symbol": "BTCUSDT", "timeframe": "15m"}

    async def clear(connection):
        await connection.execute(delete(market_series_state).where(
            *(market_series_state.c[key] == value for key, value in series.items())))

    async def mark_gap(connection):
        await clear(connection)
        await connection.execute(insert(market_series_state).values(**series, status="gap"))

    database(mark_gap)
    try:
        assert _run_bot_cycle() == 0
        assert client.get("/paper/orders?limit=50", headers=headers).json()["orders"] == []
    finally:
        database(clear)
    assert _run_bot_cycle() == 1


def test_bot_risk_rejection_records_event_without_changing_balances(client, headers):
    baseline = _insert_bot_series([3, 2, 1, 3])
    bot = _create_sma_bot(client, headers)
    risk_limits(client, headers, order="50")
    before = balance(headers, client)
    _insert_bot_series(
        [3, 2, 1, 3, 4],
        latest_open=baseline + timedelta(minutes=15),
    )

    assert _run_bot_cycle() == 0
    assert balance(headers, client) == before
    assert client.get("/paper/orders?limit=50", headers=headers).json()["orders"] == []
    listed = client.get("/paper/bots", headers=headers).json()["bots"][0]
    assert listed["status"] == "running"
    assert Decimal(listed["position_qty"]) == Decimal("0")
    events = client.get(f"/paper/bots/{bot['id']}/events", headers=headers).json()["events"]
    assert len(events) == 1
    assert (events[0]["action"], events[0]["detail"]) == ("REJECTED", "risk_order_notional")


def test_bot_price_unavailable_records_a_rejected_event(client, headers):
    baseline = _insert_bot_series([3, 2, 1, 3])
    bot = _create_sma_bot(client, headers)
    latest_open = baseline + timedelta(minutes=15)
    _insert_bot_series([3, 2, 1, 3, 4], latest_open=latest_open)

    async def remove_one_minute_prices(connection):
        await connection.execute(delete(candles).where(
            candles.c.exchange == market.EXCHANGE,
            candles.c.market == market.MARKET,
            candles.c.symbol == "BTCUSDT",
            candles.c.timeframe == "1m",
        ))

    database(remove_one_minute_prices)
    assert _run_bot_cycle() == 0
    events = client.get(f"/paper/bots/{bot['id']}/events", headers=headers).json()["events"]
    assert len(events) == 1
    assert (events[0]["action"], events[0]["detail"]) == ("REJECTED", "price_unavailable")


def test_stale_bot_candles_do_not_advance_the_baseline(client, headers):
    bot = _create_sma_bot(client, headers)
    baseline = bot["last_candle_open_ts"]
    assert baseline is not None
    now = datetime.now(timezone.utc)
    boundary = now.replace(minute=(now.minute // 15) * 15, second=0, microsecond=0)
    stale_latest = boundary - timedelta(hours=1)
    _insert_bot_series([3, 2, 1, 3, 4], latest_open=stale_latest)

    assert _run_bot_cycle(now=now) == 0
    listed = client.get("/paper/bots", headers=headers).json()["bots"][0]
    assert listed["last_candle_open_ts"] == baseline
    assert client.get("/paper/orders?limit=50", headers=headers).json()["orders"] == []
    assert client.get(f"/paper/bots/{bot['id']}/events", headers=headers).json()["events"] == []


def test_halt_stops_bots_and_prevents_create_or_start(client, headers):
    username = auth.admin_username()

    async def halt_details(connection):
        rows = (await connection.execute(
            select(audit_log.c.detail).where(
                audit_log.c.username == username,
                audit_log.c.action == "paper.halt",
            ).order_by(audit_log.c.id)
        )).scalars().all()
        return rows

    before = database(halt_details)
    bot = _create_sma_bot(client, headers)
    halted = client.post("/paper/risk/halt", headers=headers)
    assert halted.status_code == 200, halted.text
    assert client.get("/paper/bots", headers=headers).json()["bots"][0]["status"] == "stopped"
    after_first = database(halt_details)
    assert len(after_first) == len(before) + 1
    assert after_first[-1]["stopped_bots"] == 1
    assert after_first[-1]["stopped_bot_ids"] == [bot["id"]]

    database(lambda connection: connection.execute(update(paper_bots).where(
        paper_bots.c.id == UUID(bot["id"]),
    ).values(status="running")))
    repeated = client.post("/paper/risk/halt", headers=headers)
    assert repeated.status_code == 200, repeated.text
    after_repeat = database(halt_details)
    assert len(after_repeat) == len(after_first) + 1
    assert after_repeat[-1]["before_halted"] is True
    assert after_repeat[-1]["stopped_bot_ids"] == [bot["id"]]

    started = client.post(f"/paper/bots/{bot['id']}/start", headers=headers)
    assert started.status_code == 409
    assert started.json() == {"detail": "risk_halted"}
    created = client.post("/paper/bots", headers=headers, json={
        "name": "Blocked while halted",
        "symbol": "BTCUSDT",
        "interval": "15m",
        "strategy": "sma_cross",
        "params": {"fast": 2, "slow": 3},
        "order_notional_usdt": "100",
    })
    assert created.status_code == 409
    assert created.json() == {"detail": "risk_halted"}
    assert client.post("/paper/risk/resume", headers=headers).status_code == 200
    assert client.get("/paper/bots", headers=headers).json()["bots"][0]["status"] == "stopped"


def test_bot_limit_is_ten(client, headers):
    for index in range(10):
        response = client.post("/paper/bots", headers=headers, json={
            "name": f"Limit bot {index}",
            "symbol": "BTCUSDT",
            "interval": "15m",
            "strategy": "sma_cross",
            "params": {"fast": 2, "slow": 3},
            "order_notional_usdt": "100",
        })
        assert response.status_code == 201, response.text

    response = client.post("/paper/bots", headers=headers, json={
        "name": "Eleventh bot",
        "symbol": "BTCUSDT",
        "interval": "15m",
        "strategy": "sma_cross",
        "params": {"fast": 2, "slow": 3},
        "order_notional_usdt": "100",
    })
    assert response.status_code == 409
    assert response.json() == {"detail": "bot_limit"}


def _bot_candle(open_ts):
    return {"exchange": market.EXCHANGE, "market": market.MARKET, "symbol": "BTCUSDT",
            "timeframe": "15m", "open_ts": open_ts}


def _intents(bot_id):
    from backend.database import paper_bot_intents

    async def read(connection):
        return [(row.action, row.status, row.order_id) for row in await connection.execute(
            select(paper_bot_intents).where(paper_bot_intents.c.bot_id == bot_id)
            .order_by(paper_bot_intents.c.created_at))]
    return database(read)


def test_stream_events_create_one_intent_and_one_order_despite_duplicate_delivery(client, headers):
    baseline = _insert_bot_series([3, 2, 1, 3])
    bot = _create_sma_bot(client, headers)
    latest_open = baseline + timedelta(minutes=15)
    _insert_bot_series([3, 2, 1, 3, 4], latest_open=latest_open)

    async def deliver(connection):
        # The same closed candle delivered twice, then an older one arriving late.
        await bots.on_candle(connection, None, _bot_candle(latest_open), 0)
        await bots.on_candle(connection, None, _bot_candle(latest_open), 0)
        await bots.on_candle(connection, None, _bot_candle(baseline), 0)
    database(deliver)
    assert [(action, status) for action, status, _ in _intents(bot["id"])] == [("BUY", "pending")]

    async def execute():
        engine = create_engine()
        try:
            return await bots.execute_intents(engine), await bots.execute_intents(engine)
        finally:
            await engine.dispose()
    assert asyncio.run(execute()) == (1, 0)
    orders = client.get("/paper/orders?limit=50", headers=headers).json()["orders"]
    assert [(order["side"], order["status"], order["bot_id"]) for order in orders] == [("BUY", "filled", bot["id"])]
    assert _intents(bot["id"]) == [("BUY", "placed", __import__("uuid").UUID(orders[0]["id"]))]
    # The minute tick is a fallback for the same candle and must not trade it again.
    assert _run_bot_cycle() == 0
    assert len(client.get("/paper/orders?limit=50", headers=headers).json()["orders"]) == 1


def test_intent_survives_a_crash_before_the_order_and_is_placed_once_on_retry(client, headers):
    baseline = _insert_bot_series([3, 2, 1, 3])
    bot = _create_sma_bot(client, headers)
    latest_open = baseline + timedelta(minutes=15)
    _insert_bot_series([3, 2, 1, 3, 4], latest_open=latest_open)
    database(lambda connection: bots.on_candle(connection, None, _bot_candle(latest_open), 0))

    class Crash:
        async def get(self, symbol):
            raise RuntimeError("executor died")

    async def execute(books=None):
        engine = create_engine()
        try:
            return await bots.execute_intents(engine, books=books)
        finally:
            await engine.dispose()
    assert asyncio.run(execute(Crash())) == 0
    assert [(action, status) for action, status, _ in _intents(bot["id"])] == [("BUY", "pending")]
    assert client.get("/paper/orders?limit=50", headers=headers).json()["orders"] == []
    assert Decimal(client.get("/paper/bots", headers=headers).json()["bots"][0]["position_qty"]) == 0

    assert asyncio.run(execute()) == 1
    assert asyncio.run(execute()) == 0
    assert [(action, status) for action, status, _ in _intents(bot["id"])] == [("BUY", "placed")]
    assert len(client.get("/paper/orders?limit=50", headers=headers).json()["orders"]) == 1


def test_intent_for_a_stopped_bot_is_cancelled_without_an_order(client, headers):
    baseline = _insert_bot_series([3, 2, 1, 3])
    bot = _create_sma_bot(client, headers)
    latest_open = baseline + timedelta(minutes=15)
    _insert_bot_series([3, 2, 1, 3, 4], latest_open=latest_open)
    database(lambda connection: bots.on_candle(connection, None, _bot_candle(latest_open), 0))
    assert client.post(f"/paper/bots/{bot['id']}/stop", headers=headers).status_code == 200
    assert [(action, status) for action, status, _ in _intents(bot["id"])] == [("BUY", "cancelled")]
    assert client.post(f"/paper/bots/{bot['id']}/start", headers=headers).status_code == 200
    assert _run_bot_cycle() == 0
    assert [(action, status) for action, status, _ in _intents(bot["id"])] == [("BUY", "cancelled")]
    assert client.get("/paper/orders?limit=50", headers=headers).json()["orders"] == []


def test_account_event_stream_reports_committed_changes(client, headers):
    from backend import events

    insert_btc_bars(price="100")
    set_book(bid="99", ask="101")
    balance(headers, client)
    username = auth.admin_username()
    engine = create_engine()
    placed = []

    async def act(_):
        # Runs between two polls of the event stream.
        step = len(placed)
        if step == 0:
            placed.append(client.post("/paper/orders", headers=headers, json={
                "symbol": "BTCUSDT", "side": "BUY", "type": "LIMIT", "quantity": "1", "limit_price": "100",
            }).json())
        elif step == 1:
            placed.append(client.post("/paper/orders", headers=headers, json={
                "symbol": "BTCUSDT", "side": "BUY", "type": "MARKET", "quantity": "0.1",
            }).json())
        elif step == 2:
            placed.append(client.post("/paper/risk/halt", headers=headers).json())
        else:
            placed.append(None)

    async def collect():
        try:
            frames = []
            async for frame in events.stream(engine, username, poll=0, heartbeat=3600, sleep=act):
                frames.append(frame)
                if "risk.halted" in frame:
                    break
            return frames
        finally:
            await engine.dispose()

    frames = asyncio.run(collect())
    names = [line.split(": ", 1)[1] for frame in frames for line in frame.splitlines() if line.startswith("event: ")]
    assert names == ["ready", "order.updated", "order.filled", "order.updated", "risk.halted"]
    assert all("data: {}" in frame for frame in frames)
    assert events.changes(
        {"orders": (1, None), "filled": 0, "bots": (0, None), "halted": False},
        {"orders": (1, None), "filled": 0, "bots": (1, "t"), "halted": False},
    ) == ["bot.event"]


def test_events_endpoint_requires_a_session(client, headers):
    assert client.get("/events").status_code == 401
    with client.stream("GET", "/events", headers=headers) as opened:
        assert opened.status_code == 200
        assert opened.headers["content-type"].startswith("text/event-stream")
        assert next(line for line in opened.iter_lines() if line.startswith("event: ")) == "event: ready"


def test_second_buy_intent_is_cancelled_once_the_position_is_open(client, headers):
    from backend.database import paper_bot_intents

    baseline = _insert_bot_series([3, 2, 1, 3])
    bot = _create_sma_bot(client, headers)
    latest_open = baseline + timedelta(minutes=15)
    _insert_bot_series([3, 2, 1, 3, 4], latest_open=latest_open)
    database(lambda connection: bots.on_candle(connection, None, _bot_candle(latest_open), 0))

    async def queue_second(connection):
        first = (await connection.execute(select(paper_bot_intents).where(
            paper_bot_intents.c.bot_id == bot["id"]))).mappings().one()
        await connection.execute(insert(paper_bot_intents).values({
            **first, "id": __import__("uuid").uuid4(),
            "open_ts": first["open_ts"] - timedelta(minutes=15),
            "created_at": first["created_at"] + timedelta(seconds=1),
        }))
    database(queue_second)
    assert _run_bot_cycle() == 1
    assert [(action, status) for action, status, _ in _intents(bot["id"])] == [
        ("BUY", "placed"), ("BUY", "cancelled")]


def test_per_fill_fee_rounding_cannot_strand_a_resting_buy(client, headers):
    insert_btc_bars(price="4")
    set_book(bid="3.9", ask="4")
    order = client.post("/paper/orders", headers=headers, json={
        "symbol": "BTCUSDT", "side": "BUY", "type": "LIMIT", "quantity": "3", "limit_price": "3.333335",
    }).json()
    assert (order["status"], order["reserved"]) == ("open", "10.01000501")
    # Three maker fills of 1 each: every fee rounds up, 1e-8 more than was reserved in total.
    set_book(bids=[["3.2", "8"]], asks=[["3.3", "4"]])
    assert [run_matcher() for _ in range(3)] == [1, 1, 1]
    final = client.get("/paper/orders?limit=1", headers=headers).json()["orders"][0]
    assert (final["status"], final["filled_quantity"], final["reserved"]) == ("filled", "3.00000000", "0")
    assert balance(headers, client)["USDT"] == ("9989.98999499", "0.00000000")


def test_bot_buy_is_sized_from_the_best_ask(client, headers):
    baseline = _insert_bot_series([3, 2, 1, 3])
    _create_sma_bot(client, headers)
    _insert_bot_series([3, 2, 1, 3, 4], latest_open=baseline + timedelta(minutes=15))
    set_book(bid="124", ask="125")
    assert _run_bot_cycle() == 1
    order = client.get("/paper/orders?limit=1", headers=headers).json()["orders"][0]
    assert (order["quantity"], order["fill_price"]) == ("0.80000000", "125.00000000")


def test_bot_and_backtest_size_a_volatility_entry_identically(client, headers):
    from backend.coin_backtest import simulate_coin
    from backend.tests.test_sizing import CLOSES, bars

    baseline = _insert_bot_series(CLOSES[:-1])
    bot = client.post("/paper/bots", headers=headers, json={
        "name": "Sized", "symbol": "BTCUSDT", "interval": "15m", "strategy": "sma_cross",
        "params": {"fast": 2, "slow": 3}, "order_notional_usdt": "1000", "risk_pct": "1",
    })
    assert bot.status_code == 201, bot.text
    assert bot.json()["risk_pct"] == "1"
    _insert_bot_series(CLOSES, latest_open=baseline + timedelta(minutes=15))
    set_book(bid="124", ask="125")
    assert _run_bot_cycle() == 1
    order = client.get("/paper/orders?limit=1", headers=headers).json()["orders"][0]
    backtest = simulate_coin(
        bars(CLOSES, next_open=125), strategy="sma_cross", params={"fast": 2, "slow": 3},
        allocation_pct=Decimal("100"), fee_rate=Decimal("0"), starting_capital=Decimal("1000"),
        source_label="binance-spot:BTCUSDT:15m", risk_pct=Decimal("1"),
    )
    assert order["quantity"] == backtest.fills[0].units
    assert Decimal(order["quantity"]) < 8


def test_sized_bot_rejects_an_entry_before_volatility_is_known(client, headers):
    baseline = _insert_bot_series([3, 2, 1, 3])
    client.post("/paper/bots", headers=headers, json={
        "name": "Sized", "symbol": "BTCUSDT", "interval": "15m", "strategy": "sma_cross",
        "params": {"fast": 2, "slow": 3}, "order_notional_usdt": "100", "risk_pct": "1",
    })
    _insert_bot_series([3, 2, 1, 3, 4], latest_open=baseline + timedelta(minutes=15))
    assert _run_bot_cycle() == 0
    assert client.get("/paper/orders?limit=1", headers=headers).json()["orders"] == []


def test_bot_buy_that_walks_several_asks_stays_inside_its_budget(client, headers):
    baseline = _insert_bot_series([3, 2, 1, 3])
    _create_sma_bot(client, headers)
    _insert_bot_series([3, 2, 1, 3, 4], latest_open=baseline + timedelta(minutes=15))
    # A quarter of each level is usable: 0.4 at 100 (40 USDT), then 0.48 at 125 (60 USDT).
    set_book(bids=[["99", "8"]], asks=[["100", "1.6"], ["125", "8"]])
    assert _run_bot_cycle() == 1
    order = client.get("/paper/orders?limit=1", headers=headers).json()["orders"][0]
    assert (order["quantity"], order["status"]) == ("0.88000000", "filled")
    spent = Decimal(order["quantity"]) * Decimal(order["fill_price"])
    # fill_price is the rounded average, so allow rounding noise around the 100 USDT budget.
    assert abs(spent - Decimal("100")) < Decimal("0.0001")


def _insert_one_minute(price, *, minutes_ago=0):
    now = datetime.now(timezone.utc)

    async def add(connection):
        statement = pg_insert(candles).values(
            exchange=market.EXCHANGE, market=market.MARKET, symbol="BTCUSDT", timeframe="1m",
            open_ts=now.replace(second=0, microsecond=0) - timedelta(minutes=minutes_ago),
            open=price, high=price, low=price, close=price, volume="10", is_closed=minutes_ago > 0, signal=0,
        )
        await connection.execute(statement.on_conflict_do_update(
            index_elements=[candles.c.exchange, candles.c.market, candles.c.symbol, candles.c.timeframe, candles.c.open_ts],
            set_={"close": statement.excluded.close},
        ))
    database(add)
    if not minutes_ago:
        set_book(price)


def _open_consensus_position(client, headers):
    """A consensus bot holding the two-vote dip entry at 94 (8% of the 10000 USDT paper balance)."""
    flat = [100] * 30
    baseline = _insert_bot_series(flat)
    response = client.post("/paper/bots", headers=headers, json={
        "name": "Desk", "symbol": "BTCUSDT", "interval": "15m", "strategy": "consensus",
        "order_notional_usdt": "5000",
    })
    assert response.status_code == 201, response.text
    _insert_bot_series(flat + [94], latest_open=baseline + timedelta(minutes=15), one_minute_price="94")
    set_book("94")
    return response.json()


def test_consensus_bot_sizes_by_tier_and_sells_everything_at_the_stop(client, headers):
    bot = _open_consensus_position(client, headers)
    assert _run_bot_cycle() == 1
    buy = client.get("/paper/orders?limit=50", headers=headers).json()["orders"][0]
    assert (buy["side"], buy["status"]) == ("BUY", "filled")
    assert Decimal(buy["quantity"]) == Decimal("8.51063829")  # 800 USDT at 94

    _insert_one_minute("76")
    assert _run_bot_cycle() == 0
    _insert_one_minute("75")  # 20.2% below the entry
    assert _run_bot_cycle() == 1
    sell = client.get("/paper/orders?limit=50", headers=headers).json()["orders"][0]
    assert (sell["side"], sell["quantity"]) == ("SELL", buy["quantity"])
    event = client.get(f"/paper/bots/{bot['id']}/events", headers=headers).json()["events"][0]
    assert (event["action"], event["detail"]) == ("SELL", "stop_loss")
    assert Decimal(client.get("/paper/bots", headers=headers).json()["bots"][0]["position_qty"]) == 0
    assert _run_bot_cycle() == 0


def test_consensus_bot_halves_once_when_bitcoin_drops_in_an_hour(client, headers):
    bot = _open_consensus_position(client, headers)
    assert _run_bot_cycle() == 1
    _insert_one_minute("97", minutes_ago=61)  # the 1m close is 94 now: -3.1% in the hour
    assert _run_bot_cycle() == 1
    sell = client.get("/paper/orders?limit=50", headers=headers).json()["orders"][0]
    assert (sell["side"], sell["quantity"]) == ("SELL", "4.25531914")
    event = client.get(f"/paper/bots/{bot['id']}/events", headers=headers).json()["events"][0]
    assert (event["action"], event["detail"]) == ("SELL", "btc_guard")
    assert _run_bot_cycle() == 0
    assert client.get("/paper/bots", headers=headers).json()["bots"][0]["position_qty"] == "4.25531915"


def test_consensus_bot_does_not_enter_while_bitcoin_is_dropping(client, headers):
    _open_consensus_position(client, headers)
    _insert_one_minute("97", minutes_ago=61)
    assert _run_bot_cycle() == 0
    assert client.get("/paper/orders?limit=50", headers=headers).json()["orders"] == []


def test_consensus_open_position_exits_on_rsi_signal_after_short_gap(client, headers):
    interval = timedelta(minutes=15)

    async def snapshot_gap_state(connection):
        rows = [dict(row) for row in (await connection.execute(
            select(market_series_state).where(
                market_series_state.c.exchange == market.EXCHANGE,
                market_series_state.c.market == market.MARKET,
                market_series_state.c.symbol == "BTCUSDT",
                market_series_state.c.timeframe == "15m",
            )
        )).mappings()]
        await connection.execute(delete(market_series_state).where(
            market_series_state.c.exchange == market.EXCHANGE,
            market_series_state.c.market == market.MARKET,
            market_series_state.c.symbol == "BTCUSDT",
            market_series_state.c.timeframe == "15m",
        ))
        return rows

    original_gap_state = database(snapshot_gap_state)
    try:
        bot = _open_consensus_position(client, headers)
        assert _run_bot_cycle() == 1

        async def position_state(connection):
            return (await connection.execute(select(
                paper_bots.c.position_qty, paper_bots.c.state, paper_bots.c.last_candle_open_ts,
            ).where(paper_bots.c.id == bot["id"]))).mappings().one()

        opened = database(position_state)
        assert Decimal(opened["position_qty"]) > 0
        assert "rsi_reversion" in opened["state"]["voters"]
        first_post_gap_open = opened["last_candle_open_ts"] + interval * 10
        latest_open = first_post_gap_open + interval * 19
        closes = [Decimal("94") + Decimal("0.5") * index for index in range(20)]
        _insert_bot_series(closes, latest_open=latest_open, one_minute_price=str(closes[-1]))

        assert bots.signal("rsi_reversion", {}, closes, True) == "SELL"
        assert bots.signal("ma_deviation", {}, closes, True) is None
        assert database(lambda connection: bots.decide(
            connection, bot["id"], latest_open + interval,
        ))
        assert _intents(bot["id"])[-1][:2] == ("SELL", "pending")
    finally:
        async def restore_gap_state(connection):
            await connection.execute(delete(market_series_state).where(
                market_series_state.c.exchange == market.EXCHANGE,
                market_series_state.c.market == market.MARKET,
                market_series_state.c.symbol == "BTCUSDT",
                market_series_state.c.timeframe == "15m",
            ))
            if original_gap_state:
                await connection.execute(insert(market_series_state), original_gap_state)
        database(restore_gap_state)


def test_stopped_consensus_bot_keeps_state_after_short_post_gap_window(client, headers):
    interval = timedelta(minutes=15)
    now = datetime.now(timezone.utc)
    current_open = now.replace(minute=now.minute // 15 * 15, second=0, microsecond=0)
    latest_open = current_open - interval
    baseline = _insert_bot_series([100] * 30, latest_open=latest_open - interval * 50)

    async def snapshot_gap_state(connection):
        rows = [dict(row) for row in (await connection.execute(
            select(market_series_state).where(
                market_series_state.c.exchange == market.EXCHANGE,
                market_series_state.c.market == market.MARKET,
                market_series_state.c.symbol == "BTCUSDT",
                market_series_state.c.timeframe == "15m",
            )
        )).mappings()]
        await connection.execute(delete(market_series_state).where(
            market_series_state.c.exchange == market.EXCHANGE,
            market_series_state.c.market == market.MARKET,
            market_series_state.c.symbol == "BTCUSDT",
            market_series_state.c.timeframe == "15m",
        ))
        return rows

    original_gap_state = database(snapshot_gap_state)
    try:
        response = client.post("/paper/bots", headers=headers, json={
            "name": "Stopped desk", "symbol": "BTCUSDT", "interval": "15m", "strategy": "consensus",
            "order_notional_usdt": "100",
        })
        assert response.status_code == 201, response.text
        bot_id = response.json()["id"]

        async def stop_before_gap(connection):
            await connection.execute(update(paper_bots).where(
                paper_bots.c.id == bot_id,
            ).values(state={"stopped": True}, last_candle_open_ts=baseline))

        database(stop_before_gap)
        _insert_bot_series(list(range(100, 86, -1)), latest_open=latest_open)

        assert not database(lambda connection: bots.decide(connection, bot_id, datetime.now(timezone.utc)))

        async def bot_state(connection):
            return (await connection.execute(select(
                paper_bots.c.state, paper_bots.c.last_candle_open_ts,
            ).where(paper_bots.c.id == bot_id))).mappings().one()

        state = database(bot_state)
        assert state["state"] == {"stopped": True}
        assert state["last_candle_open_ts"] == latest_open
        assert _intents(bot_id) == []
    finally:
        async def restore_gap_state(connection):
            await connection.execute(delete(market_series_state).where(
                market_series_state.c.exchange == market.EXCHANGE,
                market_series_state.c.market == market.MARKET,
                market_series_state.c.symbol == "BTCUSDT",
                market_series_state.c.timeframe == "15m",
            ))
            if original_gap_state:
                await connection.execute(insert(market_series_state), original_gap_state)
        database(restore_gap_state)


def _consensus_exit_candle(*, stopping):
    """The price is back at 100: above the stop, and the strategies that opened the position say SELL."""
    async def advance(connection):
        row = (await connection.execute(select(paper_bots))).mappings().one()
        if stopping:
            await connection.execute(update(paper_bots).values(state={**row["state"], "stopping": True}))
        return row["last_candle_open_ts"]
    latest = database(advance)
    _insert_bot_series([100] * 30 + [94, 100], latest_open=latest + timedelta(minutes=15))
    set_book("100")


def test_consensus_exit_closes_the_position_without_a_stop(client, headers):
    bot = _open_consensus_position(client, headers)
    assert _run_bot_cycle() == 1
    _consensus_exit_candle(stopping=False)
    assert _run_bot_cycle() == 1
    event = client.get(f"/paper/bots/{bot['id']}/events", headers=headers).json()["events"][0]
    assert (event["action"], event["detail"]) == ("SELL", None)


def test_consensus_stop_that_filled_in_part_finishes_before_the_strategy_exit(client, headers):
    bot = _open_consensus_position(client, headers)
    assert _run_bot_cycle() == 1
    _consensus_exit_candle(stopping=True)
    assert _run_bot_cycle() == 1
    events = client.get(f"/paper/bots/{bot['id']}/events", headers=headers).json()["events"]
    assert [(event["action"], event["detail"]) for event in events] == [("SELL", "stop_loss"), ("BUY", None)]
    state = database(lambda connection: connection.scalar(select(paper_bots.c.state)))
    assert state == {"stopped": True}


def test_consensus_entry_is_refused_when_bitcoin_drops_while_it_waits(client, headers):
    bot = _open_consensus_position(client, headers)
    assert database(lambda connection: bots.decide(connection, bot["id"], datetime.now(timezone.utc)))
    _insert_one_minute("97", minutes_ago=61)
    assert _run_bot_cycle() == 0
    event = client.get(f"/paper/bots/{bot['id']}/events", headers=headers).json()["events"][0]
    assert (event["action"], event["detail"]) == ("REJECTED", "btc_guard")
    assert client.get("/paper/orders?limit=50", headers=headers).json()["orders"] == []


def test_consensus_exit_turns_a_waiting_bitcoin_guard_sale_into_the_full_exit(client, headers):
    bot = _open_consensus_position(client, headers)
    assert _run_bot_cycle() == 1
    bought = client.get("/paper/orders?limit=50", headers=headers).json()["orders"][0]["quantity"]
    _consensus_exit_candle(stopping=False)
    _insert_one_minute("104", minutes_ago=61)  # the 1m close is 100 now: -3.8% in the hour
    assert _run_bot_cycle() == 1
    sell = client.get("/paper/orders?limit=50", headers=headers).json()["orders"][0]
    assert (sell["side"], sell["quantity"]) == ("SELL", bought)
    events = client.get(f"/paper/bots/{bot['id']}/events", headers=headers).json()["events"]
    assert [(event["action"], event["detail"]) for event in events] == [("SELL", None), ("BUY", None)]


def _insert_research_run(*, sharpe="1.2", efficiency="0.8", profitable=4, params=None, risk_pct=None,
                         status="succeeded", history=None, rotation=None, composite=None):
    run_id = uuid4()
    now = datetime.now(timezone.utc)
    fold = {
        "params": params or {"fast": 2, "slow": 3}, "test_end": int(now.timestamp()),
        "out_of_sample": {"fills": 3},
    }
    request = {
        "symbol": "BTCUSDT", "interval": "15m", "strategy": "sma_cross",
        "fee_rate": "0.001", "slippage_bps": "5",
        "walk_forward": {"grid": {"fast": [2, 3]}}, **({"risk_pct": risk_pct} if risk_pct else {}),
        **({"rotation": rotation} if rotation else {}),
        **({"composite": composite} if composite else {}),
    }

    async def add(connection):
        result = {
            "walk_forward": {
                "folds": [fold, fold, fold, fold], "out_of_sample_sharpe": sharpe, "efficiency": efficiency,
                "profitable_folds": profitable,
            },
            "robustness": {"trials": 6, "deflated_sharpe": "0.6000"},
        }
        if history is not None:
            result["history"] = history
        await connection.execute(insert(backtests).values(
            id=run_id, username=environ["QT_ADMIN_USERNAME"], status=status, request=request,
            result=result,
            created_at=now,
        ))
    database(add)
    return run_id


def test_bot_records_the_walk_forward_run_behind_its_parameters(client, headers):
    body = {
        "name": "Researched", "symbol": "BTCUSDT", "interval": "15m", "strategy": "sma_cross",
        "params": {"fast": 2, "slow": 3}, "order_notional_usdt": "100",
    }
    run_ids = [_insert_research_run(), _insert_research_run(sharpe="-0.1"), _insert_research_run(efficiency="0.2"),
               _insert_research_run(params={"fast": 3, "slow": 8}), _insert_research_run(risk_pct="1"),
               _insert_research_run(status="failed"), _insert_research_run(history={"missing_bars": 1}),
               _insert_research_run(rotation={
                   "symbols": ["BTCUSDT", "ETHUSDT"], "feature": "momentum", "period": 20,
               }), _insert_research_run(rotation={
                   "symbols": ["BTCUSDT", "ETHUSDT"], "feature": "composite",
               }), _insert_research_run(composite={
                   "score": {"components": [{"feature": "momentum", "period": 20}],
                             "weighting": "equal"},
                   "zscore_bars": 20, "entry": "0", "exit": "0",
               })]
    try:
        plain = _create_sma_bot(client, headers, name="Plain")
        assert plain["research"] is None
        for run_id, verdict in zip(run_ids[:3], ("good", "bad", "weak")):
            created = client.post("/paper/bots", headers=headers, json={**body, "research_run_id": str(run_id)})
            assert created.status_code == 201, created.text
            research = created.json()["research"]
            assert (research["run_id"], research["verdict"], research["folds"]) == (str(run_id), verdict, 4)
            assert research["approved"] is (verdict == "good")
            assert research["approval_reason"] == (None if verdict == "good" else "research_not_approved")
        # Other parameters, other sizing, another market, an unfinished or unknown run: refused.
        for payload, detail in (
            ({"research_run_id": str(run_ids[3])}, "research_mismatch"),
            ({"research_run_id": str(run_ids[4])}, "research_mismatch"),
            ({"research_run_id": str(run_ids[0]), "risk_pct": "1"}, "research_mismatch"),
            ({"research_run_id": str(run_ids[0]), "symbol": "ETHUSDT"}, "research_mismatch"),
            ({"research_run_id": str(run_ids[5])}, "research_not_found"),
            ({"research_run_id": str(uuid4())}, "research_not_found"),
            ({"research_run_id": str(run_ids[7])}, "research_mismatch"),
            ({"research_run_id": str(run_ids[8])}, "research_mismatch"),
            ({"research_run_id": str(run_ids[9])}, "research_mismatch"),
        ):
            refused = client.post("/paper/bots", headers=headers, json={**body, **payload})
            assert (refused.status_code, refused.json()["detail"]) == (409, detail)
        consensus = client.post("/paper/bots", headers=headers, json={
            "name": "Desk", "symbol": "BTCUSDT", "interval": "15m", "strategy": "consensus",
            "order_notional_usdt": "100", "research_run_id": str(run_ids[0]),
        })
        assert consensus.status_code == 422
        gapped = client.post("/paper/bots", headers=headers, json={
            **body, "name": "Gapped research", "research_run_id": str(run_ids[6]),
        })
        assert gapped.status_code == 201, gapped.text
        gap_listing = next(bot for bot in client.get("/paper/bots", headers=headers).json()["bots"]
                           if bot["id"] == gapped.json()["id"])
        assert gap_listing["research"]["approved"] is False
        assert gap_listing["research"]["approval_reason"] == "research_data_gap"

        # Deleting the run leaves the bot running without research.
        async def drop(connection):
            await connection.execute(delete(backtests).where(backtests.c.id == run_ids[0]))
        database(drop)
        listed = client.get("/paper/bots", headers=headers).json()["bots"]
        assert sorted(
            bot["research"]["verdict"] if bot["research"] else ""
            for bot in listed
        ) == ["", "", "bad", "good", "weak"]
    finally:
        async def cleanup(connection):
            await connection.execute(delete(backtests).where(backtests.c.id.in_(run_ids)))
        database(cleanup)


def _composite_research_request(zscore_bars=20):
    return {
        "score": {
            "components": [
                {"feature": "momentum", "period": 12, "direction": "high"},
                {"feature": "volatility", "period": 10, "direction": "low"},
                {"feature": "ma_gap", "period": 14, "direction": "high"},
                {"feature": "taker_buy_ratio", "period": 4, "direction": "high"},
            ],
            "weighting": "equal",
            "ic_horizon": 5,
        },
        "zscore_bars": zscore_bars,
        "entry": "0.1",
        "exit": "-0.1",
    }


def _insert_composite_research_run(
    *, symbol="BTCUSDT", interval="1d", username=None, composite=True,
    strategy=None, rotation=None, logistic=None, zscore_bars=20,
    weights=None,
):
    run_id = uuid4()
    username = username or environ["QT_ADMIN_USERNAME"]
    now = datetime.now(timezone.utc)
    request = {
        "symbol": symbol,
        "interval": interval,
        "fee_rate": "0.001",
        "slippage_bps": "5",
        "walk_forward": {"grid": {"zscore_bars": [zscore_bars]}},
    }
    if composite:
        request["composite"] = _composite_research_request(zscore_bars)
    if strategy:
        request["strategy"] = strategy
    if rotation:
        request["rotation"] = rotation
    if logistic:
        request["logistic"] = logistic
    fold = {
        "params": {"zscore_bars": zscore_bars},
        "test_end": int(now.timestamp()),
        "out_of_sample": {"fills": 10},
    }
    result = {
        "walk_forward": {
            "folds": [fold.copy() for _ in range(4)],
            "out_of_sample_sharpe": "-0.1",
            "efficiency": "0.2",
            "profitable_folds": 0,
        },
    }
    if composite:
        result["composite"] = {
            "weights": weights or ["0.1", "0.2", "0.3", "0.4"],
        }

    async def add(connection):
        if username != environ["QT_ADMIN_USERNAME"]:
            await connection.execute(insert(admins).values(username=username, password_hash="test"))
        await connection.execute(insert(backtests).values(
            id=run_id, username=username, status="succeeded", request=request,
            result=result, created_at=now,
        ))

    database(add)
    return run_id


def _composite_bot_body(run_id, *, name="Composite bot", interval="1d", symbol="BTCUSDT"):
    return {
        "name": name,
        "symbol": symbol,
        "interval": interval,
        "strategy": "composite",
        "order_notional_usdt": "100",
        "research_run_id": str(run_id),
    }


def test_composite_bot_freezes_signal_spec_and_has_no_paper_approval_gate(client, headers):
    run_id = _insert_composite_research_run(weights=["0.11", "0.22", "0.33", "0.34"])
    try:
        created = client.post(
            "/paper/bots", headers=headers, json=_composite_bot_body(run_id),
        )
        assert created.status_code == 201, created.text
        bot = created.json()
        frozen = bot["signal_spec"]
        assert frozen == {
            "components": _composite_research_request()["score"]["components"],
            "weights": ["0.11", "0.22", "0.33", "0.34"],
            "zscore_bars": 20,
            "entry": "0.1",
            "exit": "-0.1",
        }
        assert bot["research"]["approved"] is False
        assert bot["params"] == {"zscore_bars": 20}

        async def mutate_and_delete_run(connection):
            await connection.execute(update(backtests).where(
                backtests.c.id == run_id,
            ).values(result={
                "walk_forward": {
                    "folds": [{"params": {"zscore_bars": 100}}],
                    "out_of_sample_sharpe": "1.2",
                    "efficiency": "0.8",
                    "profitable_folds": 4,
                },
                "composite": {"weights": ["0.4", "0.3", "0.2", "0.1"]},
            }))
        database(mutate_and_delete_run)
        listed = next(
            item for item in client.get("/paper/bots", headers=headers).json()["bots"]
            if item["id"] == bot["id"]
        )
        assert listed["signal_spec"] == frozen

        database(lambda connection: connection.execute(
            delete(backtests).where(backtests.c.id == run_id),
        ))
        listed = next(
            item for item in client.get("/paper/bots", headers=headers).json()["bots"]
            if item["id"] == bot["id"]
        )
        assert listed["research"] is None
        assert listed["signal_spec"] == frozen
        assert client.post(f"/paper/bots/{bot['id']}/stop", headers=headers).status_code == 200
        started = client.post(f"/paper/bots/{bot['id']}/start", headers=headers)
        assert started.status_code == 200, started.text
    finally:
        database(lambda connection: connection.execute(
            delete(backtests).where(backtests.c.id == run_id),
        ))


def test_composite_bot_requires_matching_single_coin_composite_run(client, headers):
    valid = _insert_composite_research_run()
    wrong_symbol = _insert_composite_research_run(symbol="ETHUSDT")
    wrong_interval = _insert_composite_research_run(interval="15m")
    rotation = _insert_composite_research_run(
        composite=False, rotation={"symbols": ["BTCUSDT", "ETHUSDT"]},
    )
    logistic = _insert_composite_research_run(composite=False, logistic={"features": []})
    plain_sma = _insert_composite_research_run(composite=False, strategy="sma_cross")
    other_user = f"composite_other_{uuid4().hex}"
    other_owner = _insert_composite_research_run(username=other_user)
    run_ids = [valid, wrong_symbol, wrong_interval, rotation, logistic, plain_sma, other_owner]
    try:
        for run_id in run_ids[1:]:
            refused = client.post(
                "/paper/bots", headers=headers, json=_composite_bot_body(run_id),
            )
            expected = "research_not_found" if run_id == other_owner else "research_mismatch"
            assert (refused.status_code, refused.json()["detail"]) == (409, expected)

        refused_sma = client.post("/paper/bots", headers=headers, json={
            "name": "SMA over composite", "symbol": "BTCUSDT", "interval": "1d",
            "strategy": "sma_cross", "params": {"fast": 2, "slow": 3},
            "order_notional_usdt": "100", "research_run_id": str(valid),
        })
        assert (refused_sma.status_code, refused_sma.json()["detail"]) == (409, "research_mismatch")
    finally:
        async def cleanup(connection):
            await connection.execute(delete(backtests).where(backtests.c.id.in_(run_ids)))
            await connection.execute(delete(admins).where(admins.c.username == other_user))
        database(cleanup)


def _seeded_composite_series():
    generator = random.Random(68024)
    close = 100.0
    start = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    start -= timedelta(days=400)
    bars = []
    for index in range(401):
        opened = close
        close = max(1.0, close * (1 + generator.uniform(-0.025, 0.025)))
        volume = Decimal(str(1 + generator.random() * 100))
        taker = volume * Decimal(str(0.1 + generator.random() * 0.8))
        bars.append({
            "open_ts": start + timedelta(days=index),
            "open": Decimal(str(opened)),
            "high": Decimal(str(max(opened, close) * 1.01)),
            "low": Decimal(str(min(opened, close) * 0.99)),
            "close": Decimal(str(close)),
            "volume": volume,
            "taker_buy_volume": taker,
        })
    return bars


def test_composite_bot_decisions_match_backtest_when_candles_arrive_one_at_a_time(client, headers):
    run_id = _insert_composite_research_run()
    bars = _seeded_composite_series()
    bot = client.post(
        "/paper/bots", headers=headers, json=_composite_bot_body(run_id),
    )
    assert bot.status_code == 201, bot.text
    bot_id = UUID(bot.json()["id"])
    username = auth.admin_username()
    start = bars[0]["open_ts"]
    interval = timedelta(days=1)

    async def reset_baseline(connection):
        await connection.execute(update(paper_bots).where(
            paper_bots.c.id == bot_id,
        ).values(last_candle_open_ts=start - interval))
        await connection.execute(delete(market_series_state).where(
            market_series_state.c.exchange == market.EXCHANGE,
            market_series_state.c.market == market.MARKET,
            market_series_state.c.symbol == "BTCUSDT",
            market_series_state.c.timeframe == "1d",
        ))

    database(reset_baseline)
    set_balance(username, "BTC", "1000000")

    decision_bars = bars[:-1]
    components = [
        CompositeComponent.model_validate(component)
        for component in _composite_research_request()["score"]["components"]
    ]
    weights = [0.1, 0.2, 0.3, 0.4]
    all_values = component_features({"coin": bars}, components)
    zscores = time_series_component_zscores(all_values, components, "coin", 20)
    scores = time_series_scores(zscores, components, weights)
    expected = []

    def decide_at(index, position_open):
        action = _decision(scores[index], position_open, 0.1, -0.1)
        if action:
            expected.append((index, action))
        return action

    simulate_coin(
        bars, strategy="composite", params={}, allocation_pct=Decimal("100"),
        fee_rate=Decimal("0"), starting_capital=Decimal("10000"),
        source_label="test:1d", decide_at=decide_at,
    )
    actual = []
    position_open = False
    try:
        for index, bar in enumerate(decision_bars):
            row = {
                "exchange": market.EXCHANGE,
                "market": market.MARKET,
                "symbol": "BTCUSDT",
                "timeframe": "1d",
                **bar,
                "is_closed": True,
                "signal": 0,
            }
            database(lambda connection, row=row: connection.execute(
                pg_insert(candles).values(row).on_conflict_do_nothing(),
            ))
            now = bar["open_ts"] + interval
            created = database(lambda connection, now=now: bots.decide(connection, bot_id, now))
            if created:
                action = database(lambda connection, opened=bar["open_ts"]: connection.scalar(
                    select(paper_bot_intents.c.action).where(
                        paper_bot_intents.c.bot_id == bot_id,
                        paper_bot_intents.c.open_ts == opened,
                    )
                ))
                actual.append((index, action))
                position_open = action == "BUY"
                database(lambda connection, position=Decimal("1") if position_open else Decimal("0"):
                         connection.execute(update(paper_bots).where(
                             paper_bots.c.id == bot_id,
                         ).values(position_qty=position)))
        assert sum(action == "BUY" for _, action in expected) >= 3
        assert sum(action == "SELL" for _, action in expected) >= 3
        assert actual == expected
    finally:
        database(lambda connection: connection.execute(
            delete(backtests).where(backtests.c.id == run_id),
        ))
