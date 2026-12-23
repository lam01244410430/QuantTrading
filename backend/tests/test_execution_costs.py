import asyncio
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from os import environ
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import insert
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from backend import auth, execution_costs, market
from backend.database import (
    admins, candles, paper_account_movements, paper_bots, paper_bot_intents, paper_trade_orders,
)
from backend.main import app, session
from backend.schemas import Admin

STEP = timedelta(days=1)
ORIGIN = datetime(2024, 1, 1, tzinfo=timezone.utc)


def _sample(slippage_bps, fee_rate="0.001", delay_seconds="10"):
    return execution_costs.ExecutionCostSample(
        slippage_bps=Decimal(str(slippage_bps)),
        fee_rate=Decimal(fee_rate),
        delay_seconds=Decimal(delay_seconds),
    )


def test_buy_and_sell_slippage_signs_fee_rate_and_delay():
    buy = execution_costs._cost_sample(
        "BUY", Decimal("101"), Decimal("2"), Decimal("0.202"),
        Decimal("100"), Decimal("9"),
    )
    sell = execution_costs._cost_sample(
        "SELL", Decimal("99"), Decimal("2"), Decimal("0.198"),
        Decimal("100"), Decimal("13"),
    )
    assert buy.slippage_bps == sell.slippage_bps == Decimal("100")
    assert buy.fee_rate == sell.fee_rate == Decimal("0.001")
    assert buy.delay_seconds == Decimal("9")
    assert sell.delay_seconds == Decimal("13")
    assert execution_costs._cost_sample(
        "BUY", Decimal("99"), Decimal("1"), Decimal("0"),
        Decimal("100"), Decimal("0"),
    ).slippage_bps == Decimal("-100")
    assert execution_costs._cost_sample(
        "SELL", Decimal("101"), Decimal("1"), Decimal("0"),
        Decimal("100"), Decimal("0"),
    ).slippage_bps == Decimal("-100")


def test_summarize_costs_uses_linear_quantiles_and_sample_standard_error():
    result = execution_costs.summarize_costs([
        _sample(0, delay_seconds=1),
        _sample(10, delay_seconds=2),
        _sample(20, delay_seconds=3),
        _sample(30, delay_seconds=4),
    ])
    assert result.fills == 4
    assert result.slippage_bps_mean == "15.00"
    assert result.slippage_bps_median == "15.00"
    assert result.slippage_bps_p10 == "3.00"
    assert result.slippage_bps_p90 == "27.00"
    assert result.slippage_bps_stderr == "6.45"
    assert result.fee_rate_mean == "0.00100000"
    assert result.delay_seconds_median == "2.50"


def test_summarize_costs_has_null_statistics_for_no_samples():
    result = execution_costs.summarize_costs([])
    assert result.fills == 0
    assert result.slippage_bps_mean is None
    assert result.slippage_bps_stderr is None
    assert result.fee_rate_mean is None
    assert result.delay_seconds_median is None


def test_suggestions_require_thirty_fills_and_clamp_negative_mean():
    below_minimum = execution_costs.summarize_costs([_sample(-2) for _ in range(29)])
    assert below_minimum.fills == 29
    assert below_minimum.fee_rate_mean == "0.00100000"
    assert execution_costs.cost_suggestions(below_minimum) == (None, None)

    thirty = [_sample(-2) for _ in range(30)]
    overall = execution_costs.summarize_costs(thirty)
    assert overall.fills >= execution_costs.MIN_FILLS
    assert Decimal(overall.slippage_bps_mean) == Decimal("-2.00")
    assert execution_costs.cost_suggestions(overall) == ("0.00100000", "0.00")
    assert below_minimum.fills < execution_costs.MIN_FILLS


def test_slippage_suggestion_is_capped_at_backtest_limit():
    overall = execution_costs.summarize_costs([_sample(1200) for _ in range(30)])
    fee_rate, slippage = execution_costs.cost_suggestions(overall)
    assert (fee_rate, slippage) == ("0.00100000", "1000.00")
    assert re.fullmatch(r"^[0-9]{1,2}(?:\.[0-9]{1,8})?$", fee_rate)
    assert re.fullmatch(r"^[0-9]{1,4}(?:\.[0-9]{1,2})?$", slippage)


def _bot_row(bot_id, username, name):
    return {
        "id": bot_id,
        "username": username,
        "name": name,
        "symbol": "BTCUSDT",
        "interval": "1d",
        "strategy": "sma_cross",
        "params": {"fast": 2, "slow": 4},
        "order_notional_usdt": Decimal("100"),
        "status": "stopped",
        "created_at": ORIGIN,
    }


def _candle(symbol, open_ts, open_price):
    price = Decimal(str(open_price))
    return {
        "exchange": market.EXCHANGE,
        "market": market.MARKET,
        "symbol": symbol,
        "timeframe": "1d",
        "open_ts": open_ts,
        "open": price,
        "high": price,
        "low": price,
        "close": price,
        "volume": Decimal("100"),
        "is_closed": False,
        "signal": 0,
    }


async def _insert_fill(
    connection,
    *,
    username,
    bot_id,
    symbol,
    open_ts,
    filled_at,
    market_name="spot",
    fill_price="101",
    reference_price="100",
    add_reference=True,
):
    order_id = uuid4()
    await connection.execute(insert(paper_trade_orders).values(
        id=order_id,
        username=username,
        symbol=symbol,
        side="BUY",
        type="MARKET",
        quantity=Decimal("2"),
        status="filled",
        filled_quantity=Decimal("2"),
        fill_price=Decimal(fill_price),
        fee=Decimal("0.202"),
        filled_at=filled_at,
        bot_id=bot_id,
    ))
    await connection.execute(insert(paper_bot_intents).values(
        id=uuid4(),
        bot_id=bot_id,
        exchange=market.EXCHANGE,
        market=market_name,
        symbol=symbol,
        timeframe="1d",
        open_ts=open_ts,
        action="BUY",
        status="placed",
        order_id=order_id,
    ))
    if add_reference:
        await connection.execute(insert(candles).values(
            **_candle(symbol, open_ts + STEP, reference_price),
        ))
    return order_id


@pytest.mark.skipif(not environ.get("QT_TEST_API_URL"), reason="requires Compose TimescaleDB")
def test_execution_costs_scope_owner_and_filter_paper_fill_samples(replay_database):
    owner = environ["QT_ADMIN_USERNAME"]
    other = f"execution_costs_other_{uuid4().hex[:8]}"
    owner_bot, other_bot = uuid4(), uuid4()
    now = datetime.now(timezone.utc)

    async def scenario():
        engine = create_async_engine(replay_database, poolclass=NullPool)
        try:
            async with engine.begin() as connection:
                await connection.execute(pg_insert(admins).values([
                    {"username": owner, "password_hash": "test"},
                    {"username": other, "password_hash": "test"},
                ]).on_conflict_do_nothing())
                await connection.execute(insert(paper_bots), [
                    _bot_row(owner_bot, owner, "Execution costs owner"),
                    _bot_row(other_bot, other, "Execution costs other"),
                ])
                await _insert_fill(
                    connection, username=owner, bot_id=owner_bot,
                    symbol="BTCUSDT", open_ts=ORIGIN, filled_at=now - timedelta(hours=1),
                )
                await _insert_fill(
                    connection, username=owner, bot_id=owner_bot,
                    symbol="BTCUSDT", open_ts=ORIGIN + STEP * 2,
                    filled_at=now - timedelta(hours=1),
                )
                await _insert_fill(
                    connection, username=owner, bot_id=owner_bot,
                    symbol="ETHUSDT", open_ts=ORIGIN + STEP * 4,
                    filled_at=now - timedelta(hours=1),
                )
                await _insert_fill(
                    connection, username=owner, bot_id=owner_bot,
                    symbol="SOLUSDT", open_ts=ORIGIN + STEP * 6,
                    filled_at=now - timedelta(hours=1), add_reference=False,
                )
                await _insert_fill(
                    connection, username=owner, bot_id=owner_bot,
                    symbol="ADAUSDT", open_ts=ORIGIN + STEP * 8,
                    filled_at=now - timedelta(days=91),
                )
                await _insert_fill(
                    connection, username=owner, bot_id=owner_bot,
                    symbol="BNBUSDT", open_ts=ORIGIN + STEP * 10,
                    filled_at=now - timedelta(hours=1), market_name="futures",
                )
                await _insert_fill(
                    connection, username=other, bot_id=other_bot,
                    symbol="BTCUSDT", open_ts=ORIGIN + STEP * 12,
                    filled_at=now - timedelta(hours=1),
                )
                manual_id = uuid4()
                await connection.execute(insert(paper_trade_orders).values(
                    id=manual_id,
                    username=owner,
                    symbol="BTCUSDT",
                    side="BUY",
                    type="MARKET",
                    quantity=Decimal("2"),
                    status="filled",
                    filled_quantity=Decimal("2"),
                    fill_price=Decimal("101"),
                    fee=Decimal("0.202"),
                    filled_at=now - timedelta(hours=1),
                ))
                await connection.execute(insert(paper_bot_intents).values(
                    id=uuid4(),
                    bot_id=owner_bot,
                    exchange=market.EXCHANGE,
                    market=market.MARKET,
                    symbol="XRPUSDT",
                    timeframe="1d",
                    open_ts=ORIGIN + STEP * 14,
                    action="BUY",
                    status="rejected",
                    detail="risk_halted",
                ))
            return await execution_costs.execution_costs(engine, owner, 90)
        finally:
            await engine.dispose()

    result = asyncio.run(scenario())
    assert result.overall.fills == 3
    assert result.excluded_no_reference == 1
    assert [(row.symbol, row.interval, row.fills) for row in result.rows] == [
        ("BTCUSDT", "1d", 2),
        ("ETHUSDT", "1d", 1),
    ]
    assert result.suggested_fee_rate is None
    assert result.suggested_slippage_bps is None
    # Per bot: the four in-window spot fills (one unmeasured); the other owner's bot is not visible.
    [bot] = result.bots
    assert (bot.bot_id, bot.name, bot.fills, bot.measured_fills) == (owner_bot, "Execution costs owner", 4, 3)
    assert Decimal(bot.turnover_usdt) == Decimal("808") and Decimal(bot.fees_usdt) == Decimal("0.808")
    assert Decimal(bot.slippage_usdt) == Decimal("6")


@pytest.mark.skipif(not environ.get("QT_TEST_API_URL"), reason="requires Compose TimescaleDB")
def test_execution_costs_split_by_bot_with_hedge_fees_and_funding(replay_database):
    owner = environ["QT_ADMIN_USERNAME"]
    spot_bot, hedge_bot = uuid4(), uuid4()
    now = datetime.now(timezone.utc)

    deleted_bot = uuid4()

    def movement(kind, bot_id, free_delta, fee="0", detail=None, age=timedelta(hours=1)):
        return {
            "event_key": f"{kind}:{uuid4()}", "username": owner, "bot_id": bot_id, "order_id": None,
            "occurred_at": now - age, "kind": kind, "free_delta": Decimal(free_delta),
            "locked_delta": Decimal("0"), "fee_usdt": Decimal(fee), "detail": detail or {},
        }

    async def scenario():
        engine = create_async_engine(replay_database, poolclass=NullPool)
        try:
            async with engine.begin() as connection:
                await connection.execute(pg_insert(admins).values(
                    username=owner, password_hash="test",
                ).on_conflict_do_nothing())
                await connection.execute(insert(paper_bots), [
                    _bot_row(spot_bot, owner, "Spot bot"), _bot_row(hedge_bot, owner, "Hedge bot"),
                ])
                await _insert_fill(
                    connection, username=owner, bot_id=spot_bot, symbol="BTCUSDT",
                    open_ts=ORIGIN, filled_at=now - timedelta(hours=1),
                    fill_price="99", reference_price="100",
                )
                await connection.execute(insert(paper_account_movements), [
                    movement("hedge_open", hedge_bot, "-500.25", fee="0.25", detail={"notional": "500"}),
                    movement("hedge_funding", hedge_bot, "0.10"),
                    movement("hedge_funding", hedge_bot, "-0.40"),
                    # Closed at 48 after opening 10 at 50: turnover is the exit notional 480, not 500.
                    movement("hedge_close", hedge_bot, "490", fee="0.24", detail={
                        "qty": "10", "entry_price": "50", "exit_price": "48", "notional": "500",
                    }),
                    movement("hedge_funding", hedge_bot, "-9", age=timedelta(days=91)),
                    # Journal rows outlive a deleted bot; its spot fills do not, so it is left out.
                    movement("hedge_funding", deleted_bot, "-1"),
                ])
            return await execution_costs.execution_costs(engine, owner, 90)
        finally:
            await engine.dispose()

    result = asyncio.run(scenario())
    assert len(result.bots) == 2
    bots = {bot.name: bot for bot in result.bots}
    hedge, spot = bots["Hedge bot"], bots["Spot bot"]
    assert result.bots[0].name == "Hedge bot"
    assert (hedge.fills, hedge.hedge_actions) == (0, 2)
    assert Decimal(hedge.turnover_usdt) == 980 and Decimal(hedge.fees_usdt) == Decimal("0.49")
    assert Decimal(hedge.funding_usdt) == Decimal("-0.30")
    assert Decimal(hedge.net_cost_usdt) == Decimal("0.79")
    # A BUY at 99 against a 100 open is price improvement: negative slippage, lowering the cost.
    assert (spot.fills, spot.hedge_actions) == (1, 0)
    assert Decimal(spot.slippage_usdt) == Decimal("-2")
    assert Decimal(spot.net_cost_usdt) == Decimal("0.202") - 2


@pytest.mark.skipif(not environ.get("QT_TEST_API_URL"), reason="requires Compose TimescaleDB")
def test_execution_costs_api_returns_response_shape(replay_database, monkeypatch):
    owner = environ["QT_ADMIN_USERNAME"]

    async def scenario():
        engine = create_async_engine(replay_database, poolclass=NullPool)
        try:
            monkeypatch.setattr(app.state, "engine", engine, raising=False)
            monkeypatch.setitem(
                app.dependency_overrides,
                session,
                lambda: auth.Session(id="execution-costs-test", admin=Admin(username=owner)),
            )
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test",
            ) as client:
                response = await client.get("/api/v1/paper/execution-costs")
            assert response.status_code == 200
            payload = response.json()
            assert payload["lookback_days"] == 90
            assert payload["min_fills"] == 30
            assert payload["configured_maker_fee_rate"] == "0.001"
            assert payload["configured_taker_fee_rate"] == "0.001"
            assert payload["configured_slippage_bps"] == "0"
            assert payload["configured_depth_participation"] == "0.25"
            assert payload["overall"]["fills"] == 0
            assert payload["rows"] == []
            assert payload["excluded_no_reference"] == 0
            assert payload["suggested_fee_rate"] is None
            assert payload["suggested_slippage_bps"] is None
            assert payload["bots"] == []
        finally:
            app.dependency_overrides.pop(session, None)
            await engine.dispose()

    asyncio.run(scenario())


def test_execution_costs_api_requires_authentication():
    async def scenario():
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test",
        ) as client:
            return await client.get("/api/v1/paper/execution-costs")

    assert asyncio.run(scenario()).status_code == 401


def test_execution_costs_api_rejects_invalid_lookback(monkeypatch):
    monkeypatch.setitem(
        app.dependency_overrides,
        session,
        lambda: auth.Session(id="execution-costs-test", admin=Admin(username="test")),
    )

    async def scenario():
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test",
        ) as client:
            return await client.get("/api/v1/paper/execution-costs?lookback_days=0")

    try:
        assert asyncio.run(scenario()).status_code == 422
    finally:
        app.dependency_overrides.pop(session, None)
