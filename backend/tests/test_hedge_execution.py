"""Paper hedge execution for rotation bots (ADR 031, design/short-hedge §7.1).

The hedge is a simulated short BTCUSDT perpetual: the state machine in
decide() opens it after enough bearish closes with no longs left and
closes it on the 10% stop or the SMA reclaim; the fill path books the
1x isolated margin, the futures taker fee and 8h funding prints into the
paper USDT balance. No futures adapter, no futures keys, no live venue.
"""
import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from os import environ
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import delete, insert, select, text, update
from sqlalchemy.ext.asyncio import create_async_engine

from backend import bots, market, trading
from backend.database import (
    admins, candles, funding_rates, paper_balances, paper_bot_events, paper_bot_intents, paper_bots,
    paper_risk_settings, paper_trade_orders,
)
from backend.schemas import PaperOrderRequest

SPEC = {
    "symbols": ["BTCUSDT", "ETHUSDT", "BNBUSDT"],
    "feature": "momentum", "period": 2, "direction": "high", "top_k": 1, "rebalance_bars": 1,
    "weighting": "equal", "absolute_filter": True, "regime_sma": 5, "composite": None,
    "hedge": {
        "enabled": True, "hedge_pct": "0.25", "hedge_confirm_bars": 1,
        "hedge_stop_pct": "0.10", "hedge_symbol": "BTCUSDT", "futures_fee_rate": "0.0005",
    },
}
PARAMS = {"period": 2, "top_k": 1, "rebalance_bars": 1}
START = datetime(2024, 1, 1, tzinfo=timezone.utc)
DAY = timedelta(days=1)
USER = "hedge-test"
requires_database = pytest.mark.skipif(
    not environ.get("QT_TEST_API_URL"), reason="requires Compose TimescaleDB and Redis",
)

# BTC closes: flat 100, then a fall to 90, flat, then a rally back up.
# SMA5 turns bearish at index 6; the flat tail lets SMA5 catch the price,
# so the rally is not needed for the reclaim — close 90 >= SMA5 90 at
# index 19 already reclaims.
BTC_CLOSES = (
    [100] * 6 + [99, 98, 97, 96, 95, 94, 93, 92, 91, 90] + [90] * 5 + [95, 100, 105, 110]
)


def _bar(symbol, index, close, high=None):
    opened = BTC_CLOSES[max(index - 1, 0)] if symbol == "BTCUSDT" else 50
    close = Decimal(str(close))
    return {
        "exchange": market.EXCHANGE, "market": market.MARKET, "timeframe": "1d",
        "symbol": symbol, "open_ts": START + DAY * index, "is_closed": True, "signal": 0,
        "open": Decimal(str(opened)), "close": close,
        "high": Decimal(str(high)) if high is not None else close + 1,
        "low": min(Decimal(str(opened)), close) - 1, "volume": 100,
    }


def _price_candle(now, close):
    return {
        "exchange": market.EXCHANGE, "market": market.MARKET, "timeframe": "1m",
        "symbol": "BTCUSDT", "open_ts": now, "is_closed": True, "signal": 0,
        "open": Decimal(str(close)), "close": Decimal(str(close)),
        "high": Decimal(str(close)), "low": Decimal(str(close)), "volume": 100,
    }


def _with_database(dsn, scenario):
    async def exercise():
        engine = create_async_engine(dsn)
        try:
            async with engine.begin() as connection:
                await connection.execute(insert(admins).values(username=USER, password_hash="test"))
            await scenario(engine)
        finally:
            await engine.dispose()

    asyncio.run(exercise())


async def _seed_funding(connection):
    # One print every 8h at +0.10%: a short collects on every print.
    rows = []
    moment = START
    while moment <= START + DAY * 25:
        rows.append({"symbol": "BTCUSDT", "funding_time": moment, "rate": Decimal("0.001")})
        moment += timedelta(hours=8)
    await connection.execute(insert(funding_rates), rows)


async def _seed_bot(connection, **changes):
    bot_id = uuid4()
    await connection.execute(insert(paper_bots).values(**{
        "id": bot_id, "username": USER, "name": "Hedge test", "strategy": "rotation",
        "symbol": "BTCUSDT", "interval": "1d", "rotation_spec": SPEC,
        "params": PARAMS, "order_notional_usdt": Decimal("10000"), "status": "running",
        "state": {}, **changes,
    }))
    return bot_id


async def _seed_bars(connection, start, upto, *, omit=()):
    await connection.execute(insert(candles), [
        _bar(symbol, index, BTC_CLOSES[index] if symbol == "BTCUSDT" else 50)
        for symbol in SPEC["symbols"] for index in range(start, upto + 1)
        if (symbol, index) not in omit
    ])


async def _hedge_intents(connection, bot_id):
    rows = (await connection.execute(select(paper_bot_intents).where(
        paper_bot_intents.c.bot_id == bot_id,
        paper_bot_intents.c.market == bots.HEDGE_MARKET,
    ).order_by(paper_bot_intents.c.created_at))).mappings().all()
    return rows


async def _bot_state(connection, bot_id):
    return await connection.scalar(select(paper_bots.c.state).where(paper_bots.c.id == bot_id))


async def _usdt(connection):
    row = (await connection.execute(select(paper_balances.c.free, paper_balances.c.locked).where(
        paper_balances.c.username == USER, paper_balances.c.asset == "USDT",
    ))).mappings().first()
    return Decimal(row["free"]), Decimal(row["locked"])


async def _open_hedge(engine, bot_id, expected_notional=Decimal("2500")):
    """Decide at the first bearish bar (index 6) and execute the open fill at 98."""
    now = START + DAY * 7
    async with engine.begin() as connection:
        assert await bots.decide(connection, bot_id, now) is True
        intents = await _hedge_intents(connection, bot_id)
        assert len(intents) == 1
        assert (intents[0]["action"], intents[0]["detail"], intents[0]["market"]) == (
            "SELL", "hedge_open", "futures",
        )
        assert intents[0]["status"] == "pending"
        await connection.execute(insert(candles).values(_price_candle(now, 98)))
    assert await bots.execute_intents(engine, now, books=trading.Books(books={})) == 1
    async with engine.connect() as connection:
        state = await _bot_state(connection, bot_id)
        hedge = state["hedge"]
        assert hedge["status"] == "open"
        assert Decimal(hedge["entry_price"]) == Decimal("98")
        assert Decimal(hedge["notional"]) == expected_notional
        assert Decimal(hedge["margin"]) == expected_notional
        assert Decimal(hedge["qty"]) == bots._floor8(expected_notional / Decimal("98"))
        free, locked = await _usdt(connection)
        fee = expected_notional * Decimal("0.0005")
        assert free == Decimal("10000") - expected_notional - fee
        assert locked == expected_notional
        assert (await connection.execute(select(paper_trade_orders.c.id).where(
            paper_trade_orders.c.bot_id == bot_id,
        ))).all() == []


def test_sma_and_bearish_streak_are_the_engine_rule():
    closes = [Decimal(value) for value in (100, 100, 100, 100, 99, 98)]
    smas = bots._sma_series(closes, 5)
    assert smas[:4] == [None] * 4
    assert smas[4] == Decimal("99.8")
    assert bots._bearish_streak(closes, smas, 4) == 1
    assert bots._bearish_streak(closes, smas, 5) == 2
    assert bots._hedge_state({"state": {}}) == {}
    assert bots._hedge_is_open({"status": "open", "qty": "0"}) is False
    assert bots._hedge_is_open({"status": "open", "qty": "1"}) is True


@requires_database
def test_hedge_opens_after_confirm_and_books_isolated_margin(replay_database):
    async def scenario(engine):
        async with engine.begin() as connection:
            bot_id = await _seed_bot(connection)
            await _seed_bars(connection, 0, 6)
            await _seed_funding(connection)
        await _open_hedge(engine, bot_id)

    _with_database(replay_database, scenario)


@requires_database
def test_configured_account_hedge_cap_rejects_oversized_open(replay_database):
    async def scenario(engine):
        async with engine.begin() as connection:
            bot_id = await _seed_bot(connection)
            await _seed_bars(connection, 0, 6)
            await _seed_funding(connection)
            await trading._ensure_risk_settings(connection, USER)
            await connection.execute(update(paper_risk_settings).where(
                paper_risk_settings.c.username == USER,
            ).values(max_hedge_margin_pct=Decimal("10")))
            now = START + DAY * 7
            assert await bots.decide(connection, bot_id, now) is True
            await connection.execute(insert(candles).values(_price_candle(now, 98)))
        assert await bots.execute_intents(engine, START + DAY * 7, books=trading.Books(books={})) == 0
        async with engine.connect() as connection:
            intents = await _hedge_intents(connection, bot_id)
            assert len(intents) == 1
            assert intents[0]["status"] == "rejected"
            assert intents[0]["detail"] == "account_hedge_cap"
            event = (await connection.execute(select(paper_bot_events).where(
                paper_bot_events.c.bot_id == bot_id,
            ))).mappings().one()
            assert event["action"] == "REJECTED"
            assert event["detail"] == "account_hedge_cap"
            assert await trading._open_hedge_margin(connection, USER) == Decimal("0")

    _with_database(replay_database, scenario)


@requires_database
def test_account_hedge_cap_rejects_second_open_when_margin_is_full(replay_database):
    async def scenario(engine):
        async with engine.begin() as connection:
            first_id = await _seed_bot(connection)
            second_id = await _seed_bot(connection, order_notional_usdt=Decimal("2000"))
            await _seed_bars(connection, 0, 6)
            await _seed_funding(connection)
        await _open_hedge(engine, first_id)
        now = START + DAY * 7
        async with engine.begin() as connection:
            assert await bots.decide(connection, second_id, now) is True
        assert await bots.execute_intents(engine, now, books=trading.Books(books={})) == 0
        async with engine.connect() as connection:
            intents = await _hedge_intents(connection, second_id)
            assert len(intents) == 1
            assert intents[0]["status"] == "rejected"
            assert intents[0]["detail"] == "account_hedge_cap"
            first_state = await _bot_state(connection, first_id)
            second_state = await _bot_state(connection, second_id)
            assert first_state["hedge"]["status"] == "open"
            assert "hedge" not in second_state or second_state["hedge"].get("status") != "open"
            assert await trading._open_hedge_margin(connection, USER) == Decimal("2500")

    _with_database(replay_database, scenario)


@requires_database
def test_hedge_equity_refresh_counts_first_buy_without_deadlock(
    replay_database, monkeypatch,
):
    async def scenario(engine):
        now = START + DAY * 7
        spec = {
            **SPEC,
            "hedge": {**SPEC["hedge"], "hedge_pct": "0.5"},
        }
        async with engine.begin() as connection:
            bot_id = await _seed_bot(connection, rotation_spec=spec)
            await _seed_bars(connection, 0, 6)
            await _seed_funding(connection)
            await trading._ensure_balances(connection, USER, set())
            await trading._ensure_risk_settings(connection, USER)
            await connection.execute(update(paper_risk_settings).where(
                paper_risk_settings.c.username == USER,
            ).values(max_order_notional_usdt=Decimal("10000"), max_position_pct=Decimal("100")))
            assert await bots.decide(connection, bot_id, now) is True
            await connection.execute(insert(candles).values(_price_candle(now, 98)))

        hedge_ready = asyncio.Event()
        placement_done = asyncio.Event()
        scan_started = asyncio.Event()
        allow_commit = asyncio.Event()
        first_scan_result = asyncio.Event()
        allow_hedge_continue = asyncio.Event()
        btc_locked = asyncio.Event()
        original_lock = trading._lock_balances
        first_hedge_scan = True
        first_scan_assets = set()

        async def lock_balances(connection, username):
            nonlocal first_hedge_scan
            task = asyncio.current_task()
            if first_hedge_scan and task is not None and task.get_name() == "hedge-scan":
                first_hedge_scan = False
                hedge_ready.set()
                await placement_done.wait()
                scan_started.set()
                result = await original_lock(connection, username)
                first_scan_assets.update(result)
                first_scan_result.set()
                if "BTC" not in result:
                    await allow_hedge_continue.wait()
                return result
            return await original_lock(connection, username)

        async def hedge_scan_blocked():
            async with engine.connect() as connection:
                for _ in range(500):
                    waiting = await connection.scalar(text(
                        "SELECT 1 FROM pg_stat_activity "
                        "WHERE datname = current_database() "
                        "AND wait_event_type = 'Lock' "
                        "AND query ILIKE '%FROM paper_balances%' "
                        "LIMIT 1"
                    ))
                    if waiting:
                        return True
                    await asyncio.sleep(0.01)
            return False

        monkeypatch.setattr(trading, "_lock_balances", lock_balances)
        books = trading.Books(books={
            "BTCUSDT": {
                "bids": [(Decimal("99"), Decimal("1000"))],
                "asks": [(Decimal("100"), Decimal("1000"))],
            },
        })
        order = PaperOrderRequest.model_validate({
            "symbol": "BTCUSDT", "side": "BUY", "type": "MARKET", "quantity": "70",
        })

        async def buy():
            async with engine.begin() as connection:
                await trading._place_order(connection, USER, order, now, books=books)
                placement_done.set()
                await allow_commit.wait()

        competitor_errors = []

        async def competing_order_lock():
            try:
                async with engine.begin() as connection:
                    await connection.execute(select(paper_balances).where(
                        paper_balances.c.username == USER,
                        paper_balances.c.asset == "BTC",
                    ).with_for_update())
                    btc_locked.set()
                    await connection.execute(select(paper_balances).where(
                        paper_balances.c.username == USER,
                        paper_balances.c.asset == market.QUOTE_ASSET,
                    ).with_for_update())
            except Exception as error:
                competitor_errors.append(error)

        hedge_task = asyncio.create_task(
            bots.execute_intents(engine, now, books=trading.Books(books={})),
            name="hedge-scan",
        )
        await asyncio.wait_for(hedge_ready.wait(), 5)
        buy_task = asyncio.create_task(buy(), name="spot-buy")
        await asyncio.wait_for(placement_done.wait(), 5)
        await asyncio.wait_for(scan_started.wait(), 5)
        assert await asyncio.wait_for(hedge_scan_blocked(), 5)
        allow_commit.set()
        await asyncio.wait_for(first_scan_result.wait(), 5)
        competitor_task = asyncio.create_task(competing_order_lock(), name="competing-order")
        await asyncio.wait_for(btc_locked.wait(), 5)
        allow_hedge_continue.set()
        assert await asyncio.wait_for(hedge_task, 5) == 1
        await asyncio.wait_for(buy_task, 5)
        await asyncio.wait_for(competitor_task, 5)
        assert competitor_errors == []
        assert "BTC" not in first_scan_assets
        async with engine.connect() as connection:
            state = await _bot_state(connection, bot_id)
            assert state["hedge"]["status"] == "open"
            intent = (await _hedge_intents(connection, bot_id))[0]
            assert intent["status"] == "placed"

    _with_database(replay_database, scenario)


@requires_database
def test_hedge_notional_uses_bot_cap(replay_database):
    async def scenario(engine):
        async with engine.begin() as connection:
            bot_id = await _seed_bot(
                connection, order_notional_usdt=Decimal("2000"),
            )
            await _seed_bars(connection, 0, 6)
            await _seed_funding(connection)
        await _open_hedge(engine, bot_id, expected_notional=Decimal("500"))

    _with_database(replay_database, scenario)


@requires_database
def test_hedge_notional_is_capped_by_shared_usdt(replay_database):
    async def scenario(engine):
        async with engine.begin() as connection:
            bot_id = await _seed_bot(
                connection, order_notional_usdt=Decimal("20000"),
            )
            await _seed_bars(connection, 0, 6)
            await _seed_funding(connection)
        await _open_hedge(engine, bot_id, expected_notional=Decimal("2500"))

    _with_database(replay_database, scenario)


@requires_database
def test_hedge_does_not_open_while_a_long_is_still_held(replay_database):
    async def scenario(engine):
        async with engine.begin() as connection:
            # ETH is booked as held, but its latest bar is missing, so the
            # rebalance cannot sell it: the hedge must stay shut.
            bot_id = await _seed_bot(connection, state={"positions": {"ETHUSDT": "1"}})
            await _seed_bars(connection, 0, 6, omit={("ETHUSDT", 6)})
            await _seed_funding(connection)
            assert await bots.decide(connection, bot_id, START + DAY * 7) is False
            assert await _hedge_intents(connection, bot_id) == []

    _with_database(replay_database, scenario)


@requires_database
def test_hedge_never_opens_twice(replay_database):
    async def scenario(engine):
        async with engine.begin() as connection:
            bot_id = await _seed_bot(connection)
            await _seed_bars(connection, 0, 6)
            await _seed_funding(connection)
        await _open_hedge(engine, bot_id)
        async with engine.begin() as connection:
            # Seed one candle at a time: decide() always acts on the newest
            # closed candle in the database, so seeding the whole stretch
            # up front would jump straight to the reclaim bar.
            for index in (7, 8):
                await _seed_bars(connection, index, index)
                assert await bots.decide(connection, bot_id, START + DAY * (index + 1)) is False
            assert len(await _hedge_intents(connection, bot_id)) == 1

    _with_database(replay_database, scenario)


@requires_database
def test_hedge_closes_on_reclaim_and_settles_funding(replay_database):
    async def scenario(engine):
        async with engine.begin() as connection:
            bot_id = await _seed_bot(connection)
            await _seed_bars(connection, 0, 6)
            await _seed_funding(connection)
        await _open_hedge(engine, bot_id)
        async with engine.begin() as connection:
            # Seed one candle at a time: decide() always acts on the newest
            # closed candle in the database, so seeding the whole stretch
            # up front would jump straight to the reclaim bar.
            for index in range(7, 19):
                await _seed_bars(connection, index, index)
                assert await bots.decide(connection, bot_id, START + DAY * (index + 1)) is False
            # Index 19 closes at 90, equal to SMA5 90 after five flat bars:
            # reclaim, no stop (high 91 < 98 x 1.10).
            await _seed_bars(connection, 19, 19)
            assert await bots.decide(connection, bot_id, START + DAY * 20) is True
            intents = await _hedge_intents(connection, bot_id)
            assert len(intents) == 2
            assert (intents[1]["action"], intents[1]["detail"]) == ("BUY", "hedge_close")
            hedge = (await _bot_state(connection, bot_id))["hedge"]
            assert hedge["status"] == "open"
            assert Decimal(hedge["funding_pnl"]) > 0
            await connection.execute(insert(candles).values(
                _price_candle(START + DAY * 20, 90),
            ))
        now = START + DAY * 20
        assert await bots.execute_intents(engine, now, books=trading.Books(books={})) == 1
        async with engine.connect() as connection:
            hedge = (await _bot_state(connection, bot_id))["hedge"]
            assert hedge["status"] == "flat"
            assert hedge["last_close_reason"] == "hedge_reclaim"
            assert Decimal(hedge["last_realised_pnl"]) > 0
            # 40 prints at +0.10% on a 2500 notional: 40 x 2.5 = 100.
            assert Decimal(hedge["funding_pnl"]) == Decimal("100")
            free, locked = await _usdt(connection)
            assert locked == 0
            # The balance move is quantized to 8dp on write, so the
            # recomputed free only matches to a quantum.
            assert free == pytest.approx(
                Decimal("10000") - Decimal("2500") * Decimal("0.0005")
                + Decimal("100") + Decimal(hedge["last_realised_pnl"]),
                abs=Decimal("0.00000001"),
            )

    _with_database(replay_database, scenario)


@requires_database
def test_hedge_stop_cuts_before_reclaim(replay_database):
    async def scenario(engine):
        async with engine.begin() as connection:
            bot_id = await _seed_bot(connection)
            await _seed_bars(connection, 0, 6)
            await _seed_funding(connection)
        await _open_hedge(engine, bot_id)
        async with engine.begin() as connection:
            # Spike bar: high 110 clears the 10% stop on the 98 entry
            # (107.8); the 108 close is also above SMA5, so reclaim would
            # fire too — the stop must win.
            await connection.execute(insert(candles).values(
                _bar("BTCUSDT", 7, 108, high=110),
            ))
            await _seed_bars(connection, 7, 7, omit={("BTCUSDT", 7)})
            assert await bots.decide(connection, bot_id, START + DAY * 8) is True
            hedge = (await _bot_state(connection, bot_id))["hedge"]
            assert hedge["close_reason"] == "hedge_stop"
            await connection.execute(insert(candles).values(
                _price_candle(START + DAY * 8, 108),
            ))
        now = START + DAY * 8
        assert await bots.execute_intents(engine, now, books=trading.Books(books={})) == 1
        async with engine.connect() as connection:
            hedge = (await _bot_state(connection, bot_id))["hedge"]
            assert hedge["status"] == "flat"
            assert hedge["last_close_reason"] == "hedge_stop"
            assert Decimal(hedge["last_realised_pnl"]) < 0
            _, locked = await _usdt(connection)
            assert locked == 0

    _with_database(replay_database, scenario)


@requires_database
def test_exchange_venue_hedge_intent_is_rejected_without_a_futures_adapter(replay_database):
    async def scenario(engine):
        async with engine.begin() as connection:
            bot_id = await _seed_bot(connection, venue="exchange")
            await connection.execute(insert(paper_bot_intents).values(
                id=uuid4(), bot_id=bot_id, exchange=market.EXCHANGE, market="futures",
                symbol="BTCUSDT", timeframe="1d", open_ts=START + DAY * 6,
                action="SELL", status="pending", detail="hedge_open",
            ))
        now = START + DAY * 7
        assert await bots.execute_intents(engine, now, books=trading.Books(books={})) == 0
        async with engine.connect() as connection:
            intent = (await connection.execute(select(paper_bot_intents).where(
                paper_bot_intents.c.bot_id == bot_id,
            ))).mappings().one()
            assert (intent["status"], intent["detail"]) == ("rejected", "hedge_futures_unavailable")
            assert (await _bot_state(connection, bot_id)).get("hedge") is None

    _with_database(replay_database, scenario)


@requires_database
def test_stopping_a_bot_settles_its_open_hedge(replay_database):
    async def scenario(engine):
        async with engine.begin() as connection:
            bot_id = await _seed_bot(connection)
            await _seed_bars(connection, 0, 6)
            await _seed_funding(connection)
        await _open_hedge(engine, bot_id)
        # A fresh 1m candle so the stop-settle uses the live price (97),
        # not the daily-close fallback.
        async with engine.begin() as connection:
            await connection.execute(insert(candles).values(
                _price_candle(datetime.now(timezone.utc), 97),
            ))
        stopped = await bots.set_bot_status(engine, USER, bot_id, "stopped")
        assert stopped.status == "stopped"
        async with engine.connect() as connection:
            hedge = (await _bot_state(connection, bot_id))["hedge"]
            assert hedge["status"] == "flat"
            assert hedge["last_close_reason"] == "bot_stopped"
            assert hedge["last_close_price"] == "97"
            _, locked = await _usdt(connection)
            assert locked == 0
        await bots.remove_bot(engine, USER, bot_id)
        async with engine.connect() as connection:
            assert await connection.scalar(select(paper_bots.c.id).where(
                paper_bots.c.id == bot_id,
            )) is None

    _with_database(replay_database, scenario)


@requires_database
def test_bot_with_open_hedge_cannot_be_deleted_without_a_price(replay_database):
    async def scenario(engine):
        async with engine.begin() as connection:
            bot_id = await _seed_bot(connection)
            await _seed_bars(connection, 0, 6)
            await _seed_funding(connection)
        await _open_hedge(engine, bot_id)
        async with engine.begin() as connection:
            await connection.execute(delete(candles))
        await bots.set_bot_status(engine, USER, bot_id, "stopped")
        async with engine.connect() as connection:
            assert (await _bot_state(connection, bot_id))["hedge"]["status"] == "open"
        with pytest.raises(HTTPException) as error:
            await bots.remove_bot(engine, USER, bot_id)
        assert (error.value.status_code, error.value.detail) == (409, "hedge_open")

    _with_database(replay_database, scenario)


async def _movements(connection, bot_id=None):
    from backend.database import paper_account_movements

    query = select(paper_account_movements).where(
        paper_account_movements.c.username == USER,
    )
    if bot_id is not None:
        query = query.where(paper_account_movements.c.bot_id == bot_id)
    rows = (await connection.execute(
        query.order_by(paper_account_movements.c.id)
    )).mappings().all()
    return rows


@requires_database
def test_movement_journal_open_funding_close_exactly_once(replay_database):
    async def scenario(engine):
        async with engine.begin() as connection:
            bot_id = await _seed_bot(connection)
            await _seed_bars(connection, 0, 6)
            await _seed_funding(connection)
        await _open_hedge(engine, bot_id)
        async with engine.connect() as connection:
            rows = await _movements(connection, bot_id)
            assert [row["kind"] for row in rows] == ["hedge_open"]
            opened = rows[0]
            assert Decimal(opened["free_delta"]) == Decimal("-2501.25")
            assert Decimal(opened["locked_delta"]) == Decimal("2500")
            assert Decimal(opened["fee_usdt"]) == Decimal("1.25")
            assert Decimal(opened["detail"]["margin"]) == Decimal("2500")
            assert opened["event_key"].startswith("hedge_open:")
        async with engine.begin() as connection:
            for index in range(7, 19):
                await _seed_bars(connection, index, index)
                assert await bots.decide(connection, bot_id, START + DAY * (index + 1)) is False
            await _seed_bars(connection, 19, 19)
            assert await bots.decide(connection, bot_id, START + DAY * 20) is True
            await connection.execute(insert(candles).values(
                _price_candle(START + DAY * 20, 90),
            ))
        assert await bots.execute_intents(
            engine, START + DAY * 20, books=trading.Books(books={}),
        ) == 1
        async with engine.connect() as connection:
            rows = await _movements(connection, bot_id)
            kinds = [row["kind"] for row in rows]
            assert kinds[0] == "hedge_open" and kinds[-1] == "hedge_close"
            assert kinds.count("hedge_open") == kinds.count("hedge_close") == 1
            funding = [row for row in rows if row["kind"] == "hedge_funding"]
            assert funding
            # Journaled funding sums to the state's funding P&L exactly.
            assert sum(Decimal(row["free_delta"]) for row in funding) == Decimal("100")
            watermarks = [row["detail"]["watermark_after_ms"] for row in funding]
            assert watermarks == sorted(watermarks)
            assert len(set(watermarks)) == len(watermarks)
            assert all(row["detail"]["prints"] for row in funding)
            assert len({row["event_key"] for row in rows}) == len(rows)
            closed = rows[-1]
            assert closed["detail"]["reason"] == "hedge_reclaim"
            assert Decimal(closed["locked_delta"]) == Decimal("-2500")
            hedge = (await _bot_state(connection, bot_id))["hedge"]
            assert Decimal(closed["detail"]["realised_pnl"]) == Decimal(
                hedge["last_realised_pnl"])
            # Cash replay from the journal alone lands on the balance.
            free, locked = await _usdt(connection)
            journal_cash = Decimal("10000") + sum(
                Decimal(row["free_delta"]) + Decimal(row["locked_delta"]) for row in rows
            )
            assert journal_cash == pytest.approx(free + locked, abs=Decimal("0.00000001"))

    _with_database(replay_database, scenario)


@requires_database
def test_movement_funding_clamp_matches_actual_transfer(replay_database):
    async def scenario(engine):
        async with engine.begin() as connection:
            bot_id = await _seed_bot(connection)
            await _seed_bars(connection, 0, 6)
            await _seed_funding(connection)
        await _open_hedge(engine, bot_id)
        async with engine.begin() as connection:
            # Replace the positive prints with one deep negative print and
            # drain free cash to 1 USDT: the charge must clamp to -1.
            await connection.execute(delete(funding_rates))
            await connection.execute(insert(funding_rates).values(
                symbol="BTCUSDT", funding_time=START + DAY * 8, rate=Decimal("-0.01"),
            ))
            await connection.execute(update(paper_balances).where(
                paper_balances.c.username == USER, paper_balances.c.asset == "USDT",
            ).values(free=Decimal("1")))
            bot = (await connection.execute(select(paper_bots).where(
                paper_bots.c.id == bot_id,
            ))).mappings().one()
            hedge = bots._hedge_state(bot)
            updated = await bots._accrue_hedge_funding(
                connection, bot, hedge, int((START + DAY * 9).timestamp() * 1000),
                START + DAY * 9,
            )
            assert Decimal(updated["funding_pnl"]) == Decimal("-1")
            free, locked = await _usdt(connection)
            assert free == 0 and locked == Decimal("2500")
            rows = await _movements(connection, bot_id)
            funding = [row for row in rows if row["kind"] == "hedge_funding"]
            assert len(funding) == 1
            assert Decimal(funding[0]["free_delta"]) == Decimal("-1")
            assert Decimal(funding[0]["detail"]["amount"]) == Decimal("-25")
            assert funding[0]["detail"]["applied"] == "-1"
            assert funding[0]["detail"]["clamped"] is True

    _with_database(replay_database, scenario)


@requires_database
def test_movement_rollback_leaves_no_journal_row(replay_database, monkeypatch):
    async def scenario(engine):
        async with engine.begin() as connection:
            bot_id = await _seed_bot(connection)
            await _seed_bars(connection, 0, 6)
            await _seed_funding(connection)
        await _open_hedge(engine, bot_id)

        async def broken_journal(*args, **kwargs):
            raise RuntimeError("journal write failed")

        monkeypatch.setattr(trading, "_journal_movement", broken_journal)
        with pytest.raises(RuntimeError, match="journal write failed"):
            async with engine.begin() as connection:
                bot = (await connection.execute(select(paper_bots).where(
                    paper_bots.c.id == bot_id,
                ))).mappings().one()
                await bots._close_hedge_position(
                    connection, bot, bots._hedge_state(bot), Decimal("90"),
                    START + DAY * 20, "hedge_reclaim",
                )
        monkeypatch.undo()
        async with engine.connect() as connection:
            # Balance, state and journal all rolled back together.
            free, locked = await _usdt(connection)
            assert locked == Decimal("2500")
            assert free == Decimal("10000") - Decimal("2501.25")
            assert (await _bot_state(connection, bot_id))["hedge"]["status"] == "open"
            rows = await _movements(connection, bot_id)
            assert [row["kind"] for row in rows] == ["hedge_open"]

    _with_database(replay_database, scenario)


@requires_database
def test_movement_stop_close_journaled_and_survives_bot_delete(replay_database):
    async def scenario(engine):
        async with engine.begin() as connection:
            bot_id = await _seed_bot(connection)
            await _seed_bars(connection, 0, 6)
            await _seed_funding(connection)
        await _open_hedge(engine, bot_id)
        async with engine.begin() as connection:
            await connection.execute(insert(candles).values(
                _price_candle(datetime.now(timezone.utc), 97),
            ))
        await bots.set_bot_status(engine, USER, bot_id, "stopped")
        async with engine.connect() as connection:
            rows = await _movements(connection, bot_id)
            closes = [row for row in rows if row["kind"] == "hedge_close"]
            assert len(closes) == 1
            assert closes[0]["detail"]["reason"] == "bot_stopped"
        await bots.remove_bot(engine, USER, bot_id)
        async with engine.connect() as connection:
            assert await connection.scalar(select(paper_bots.c.id).where(
                paper_bots.c.id == bot_id,
            )) is None
            # The journal trace survives the bot row.
            rows = await _movements(connection, bot_id)
            assert [row["kind"] for row in rows].count("hedge_close") == 1
            assert all(row["bot_id"] == bot_id for row in rows)

    _with_database(replay_database, scenario)


@requires_database
def test_spot_settlement_movement_journal(replay_database):
    from backend.schemas import PaperOrderRequest

    async def scenario(engine):
        book = {"bids": [(Decimal("99"), Decimal("10"))],
                "asks": [(Decimal("100"), Decimal("10"))]}
        order = await trading.create_order(
            engine, USER,
            PaperOrderRequest(symbol="BTCUSDT", side="BUY", type="MARKET", quantity="1"),
            books=trading.Books(books={"BTCUSDT": book}),
        )
        assert order.status == "filled"
        async with engine.connect() as connection:
            rows = await _movements(connection)
            assert len(rows) == 1
            row = rows[0]
            fee = Decimal("100") * trading.FEES.taker_rate
            assert row["kind"] == "spot_settlement"
            assert row["order_id"] == order.id
            assert row["event_key"] == f"spot:{order.id}:1-1"
            assert Decimal(row["free_delta"]) == -(Decimal("100") + fee)
            assert Decimal(row["locked_delta"]) == 0
            assert Decimal(row["fee_usdt"]) == fee
            assert Decimal(row["detail"]["notional"]) == Decimal("100")
            assert row["detail"]["first_fill_seq"] == row["detail"]["last_fill_seq"] == 1
            free, locked = await _usdt(connection)
            assert free == Decimal("10000") + Decimal(row["free_delta"])
            assert locked == 0

    _with_database(replay_database, scenario)


@requires_database
def test_movement_concurrent_spot_and_funding_journal_once(replay_database):
    from backend.schemas import PaperOrderRequest

    async def scenario(engine):
        async with engine.begin() as connection:
            bot_id = await _seed_bot(connection)
            await _seed_bars(connection, 0, 6)
            await _seed_funding(connection)
        await _open_hedge(engine, bot_id)

        async def accrue():
            async with engine.begin() as connection:
                bot = (await connection.execute(select(paper_bots).where(
                    paper_bots.c.id == bot_id,
                ))).mappings().one()
                hedge = bots._hedge_state(bot)
                updated = await bots._accrue_hedge_funding(
                    connection, bot, hedge,
                    int((START + DAY * 9).timestamp() * 1000), START + DAY * 9,
                )
                await bots._set_state(connection, bot, START + DAY * 9, hedge=updated)

        book = {"bids": [(Decimal("99"), Decimal("10"))],
                "asks": [(Decimal("100"), Decimal("10"))]}
        order, _ = await asyncio.gather(
            trading.create_order(
                engine, USER,
                PaperOrderRequest(symbol="BTCUSDT", side="BUY", type="MARKET", quantity="1"),
                books=trading.Books(books={"BTCUSDT": book}),
            ),
            accrue(),
        )
        assert order.status == "filled"
        async with engine.connect() as connection:
            rows = await _movements(connection)
            kinds = [row["kind"] for row in rows]
            assert kinds.count("hedge_open") == 1
            assert kinds.count("hedge_funding") == 1
            assert kinds.count("spot_settlement") == 1
            assert len({row["event_key"] for row in rows}) == len(rows)
            free, locked = await _usdt(connection)
            journal_cash = Decimal("10000") + sum(
                Decimal(row["free_delta"]) + Decimal(row["locked_delta"]) for row in rows
            )
            assert journal_cash == pytest.approx(free + locked, abs=Decimal("0.00000001"))
            assert locked == Decimal("2500")

    _with_database(replay_database, scenario)
