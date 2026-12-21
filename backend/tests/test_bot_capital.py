import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from os import environ
from subprocess import run
from sys import executable
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, insert, select
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from backend import auth, bot_capital, market
from backend.bots import _hedge_position_id
from backend.database import (
    admins, candles, paper_account_movements, paper_balances, paper_bots, paper_trade_orders,
)
from backend.main import app, session
from backend.schemas import Admin

requires_database = pytest.mark.skipif(not environ.get("QT_TEST_API_URL"), reason="requires Compose TimescaleDB")
USER = "bot-capital-test"
NOW = datetime.now(timezone.utc)
OPENED = "2026-12-20T00:00:00+00:00"


def _bot(name, capital, **changes):
    return {
        "id": uuid4(), "username": USER, "name": name, "symbol": "BTCUSDT", "interval": "1d",
        "strategy": "sma_cross", "params": {"fast": 2, "slow": 4}, "order_notional_usdt": Decimal(capital),
        "capital_usdt": Decimal(capital), "status": "running", "state": {}, "created_at": NOW, **changes,
    }


def _order(bot_id, symbol, side, quantity, price, fee):
    return {
        "id": uuid4(), "username": USER, "symbol": symbol, "side": side, "type": "MARKET",
        "quantity": Decimal(quantity), "status": "filled", "filled_quantity": Decimal(quantity),
        "fill_price": Decimal(price), "fee": Decimal(fee), "filled_at": NOW, "bot_id": bot_id,
    }


def _mark(symbol, close):
    price = Decimal(close)
    return {
        "exchange": market.EXCHANGE, "market": market.MARKET, "symbol": symbol, "timeframe": "1m",
        "open_ts": NOW - timedelta(minutes=1), "open": price, "high": price, "low": price, "close": price,
        "volume": Decimal("1"), "is_closed": True, "signal": 0,
    }


def _hedge_state(qty="10", entry="50"):
    return {"hedge": {
        "status": "open", "symbol": "BTCUSDT", "side": "SHORT", "qty": qty, "entry_price": entry,
        "notional": str(Decimal(qty) * Decimal(entry)), "opened_ts": OPENED,
    }}


def _scenario(dsn, body):
    async def exercise():
        engine = create_async_engine(dsn, poolclass=NullPool)
        try:
            async with engine.begin() as connection:
                await connection.execute(insert(admins), [
                    {"username": USER, "password_hash": "test"},
                    {"username": "someone-else", "password_hash": "test"},
                ])
            return await body(engine)
        finally:
            await engine.dispose()
    return asyncio.run(exercise())


@requires_database
def test_each_bot_is_measured_on_its_own_capital(replay_database):
    loser, winner, overspent = _bot("Loser", "1000"), _bot("Winner", "500"), _bot("Overspent", "100")
    manual = {**_order(None, "ETHUSDT", "BUY", "1", "50", "0.05")}

    async def body(engine):
        async with engine.begin() as connection:
            await connection.execute(insert(paper_bots), [loser, winner, overspent])
            await connection.execute(insert(paper_trade_orders), [
                _order(loser["id"], "BTCUSDT", "BUY", "2", "100", "0.2"),
                _order(winner["id"], "ETHUSDT", "BUY", "1", "50", "0.05"),
                _order(winner["id"], "ETHUSDT", "SELL", "1", "60", "0.06"),
                _order(overspent["id"], "BTCUSDT", "BUY", "1", "150", "0.15"),
                manual,
            ])
            await connection.execute(insert(candles), [_mark("BTCUSDT", "90"), _mark("ETHUSDT", "55")])
        report = await bot_capital.capital_report(engine, USER)
        async with engine.connect() as connection:
            seeded = await connection.scalar(
                select(func.count()).select_from(paper_balances).where(paper_balances.c.username == USER)
            )
        return report, seeded

    report, seeded = _scenario(replay_database, body)
    # Read only: a never-visited account is reported at its starting balance, not seeded.
    assert seeded == 0 and Decimal(report.account_equity_usdt) == 10000
    rows = {row.name: row for row in report.bots}
    # 1000 - 200.2 cash + 2 x 90 marked = 979.8: the winner's gain does not offset this loss.
    assert Decimal(rows["Loser"].cash_usdt) == Decimal("799.8")
    assert Decimal(rows["Loser"].holdings_usdt) == 180
    assert Decimal(rows["Loser"].pnl_usdt) == Decimal("-20.2")
    assert Decimal(rows["Loser"].return_pct) == Decimal("-2.02")
    assert (rows["Loser"].fills, rows["Loser"].capital_exceeded) == (1, False)
    assert Decimal(rows["Winner"].pnl_usdt) == Decimal("9.89")
    assert Decimal(rows["Winner"].fees_usdt) == Decimal("0.11")
    assert Decimal(rows["Winner"].holdings_usdt) == 0
    # Spent 150.15 of a 100 capital: the shared account funded the rest.
    assert rows["Overspent"].capital_exceeded is True
    assert Decimal(rows["Overspent"].cash_usdt) == Decimal("-50.15")
    assert Decimal(report.allocated_capital_usdt) == 1600
    bots_pnl = Decimal("-20.2") + Decimal("9.89") + Decimal("-60.15")
    assert Decimal(report.bots_pnl_usdt) == bots_pnl
    assert Decimal(report.unattributed_pnl_usdt) == Decimal(report.account_pnl_usdt) - bots_pnl


@requires_database
def test_hedge_movements_and_open_hedge_count_for_their_bot_only(replay_database):
    hedged = _bot("Hedged", "1000", strategy="rotation", state=_hedge_state())
    legacy = _bot("Legacy", "1000", strategy="rotation", state=_hedge_state(qty="2"))
    plain = _bot("Plain", "1000")

    def movement(kind, free, locked="0", fee="0"):
        return {
            "event_key": f"{kind}:{_hedge_position_id(hedged['id'], OPENED) if kind == 'hedge_open' else uuid4()}",
            "username": USER, "bot_id": hedged["id"], "order_id": None, "occurred_at": NOW, "kind": kind,
            "free_delta": Decimal(free), "locked_delta": Decimal(locked), "fee_usdt": Decimal(fee), "detail": {},
        }

    async def body(engine):
        async with engine.begin() as connection:
            await connection.execute(insert(paper_bots), [hedged, legacy, plain])
            await connection.execute(insert(paper_account_movements), [
                movement("hedge_open", "-500.25", locked="500", fee="0.25"),
                movement("hedge_funding", "0.1"),
            ])
            await connection.execute(insert(candles), [_mark("BTCUSDT", "48")])
        return await bot_capital.capital_report(engine, USER)

    report = _scenario(replay_database, body)
    rows = {row.name: row for row in report.bots}
    # Margin stays the bot's (locked), the fee and funding hit its cash; short 10 from 50 marked at 48 is +20.
    assert Decimal(rows["Hedged"].cash_usdt) == Decimal("999.85")
    assert Decimal(rows["Hedged"].hedge_unrealized_usdt) == 20
    assert Decimal(rows["Hedged"].pnl_usdt) == Decimal("19.85")
    assert Decimal(rows["Hedged"].fees_usdt) == Decimal("0.25")
    assert rows["Hedged"].hedge_journal_gap is False
    assert rows["Legacy"].hedge_journal_gap is True
    assert Decimal(rows["Legacy"].hedge_unrealized_usdt) == 4
    assert Decimal(rows["Plain"].pnl_usdt) == 0 and rows["Plain"].unmarked_symbols == []
    # Account equity holds open hedges at margin; their marks (20 + 4) are not unattributed P&L.
    assert Decimal(report.unattributed_pnl_usdt) == (
        Decimal(report.account_pnl_usdt) - (Decimal(report.bots_pnl_usdt) - 24)
    )


@requires_database
def test_capital_migration_backfills_without_touching_orders_or_state(replay_database):
    bot = _bot("Migrated", "250", state={"positions": {"BTCUSDT": "0.5"}})
    order = _order(bot["id"], "BTCUSDT", "BUY", "0.5", "100", "0.05")
    env = {**environ, "QT_DATABASE_URL": replay_database.render_as_string(hide_password=False)}
    command = [executable, "-m", "alembic", "-c", "backend/alembic.ini"]

    async def body(engine):
        async with engine.begin() as connection:
            await connection.execute(insert(paper_bots).values(bot))
            await connection.execute(insert(paper_trade_orders).values(order))
            before = (await connection.execute(select(paper_trade_orders))).mappings().all()
        run([*command, "downgrade", "0037_ops_alerts"], env=env, check=True)
        run([*command, "upgrade", "head"], env=env, check=True)
        async with engine.connect() as connection:
            row = (await connection.execute(select(paper_bots))).mappings().one()
            after = (await connection.execute(select(paper_trade_orders))).mappings().all()
        return row, before, after

    row, before, after = _scenario(replay_database, body)
    assert row["capital_usdt"] == Decimal("250") == row["order_notional_usdt"]
    assert row["state"] == {"positions": {"BTCUSDT": "0.5"}} and row["status"] == "running"
    assert [dict(item) for item in after] == [dict(item) for item in before]


@requires_database
def test_bot_capital_api_is_owner_scoped(replay_database, monkeypatch):
    async def body(engine):
        async with engine.begin() as connection:
            await connection.execute(insert(paper_bots).values(_bot("Mine", "300")))
        monkeypatch.setattr(app.state, "engine", engine, raising=False)
        for username in (USER, "someone-else"):
            monkeypatch.setitem(
                app.dependency_overrides, session,
                lambda username=username: auth.Session(id="bot-capital", admin=Admin(username=username)),
            )
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                response = await client.get("/api/v1/paper/bots/capital")
            assert response.status_code == 200
            yield response.json()

    async def collect(engine):
        try:
            return [payload async for payload in body(engine)]
        finally:
            app.dependency_overrides.pop(session, None)

    mine, other = _scenario(replay_database, collect)
    assert [row["name"] for row in mine["bots"]] == ["Mine"]
    assert Decimal(mine["bots"][0]["capital_usdt"]) == 300
    assert other["bots"] == []


def test_bot_capital_api_requires_authentication():
    async def scenario():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            return await client.get("/api/v1/paper/bots/capital")
    assert asyncio.run(scenario()).status_code == 401
