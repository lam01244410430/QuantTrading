import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
from os import environ
from subprocess import run
from types import SimpleNamespace
from sys import executable
from uuid import uuid4

import httpx
import pytest
from fastapi import HTTPException
from pydantic import TypeAdapter, ValidationError
from sqlalchemy import func, insert, select, update
from sqlalchemy.ext.asyncio import create_async_engine

from backend import bots, market, trading
from backend.manifest import build_manifest
from backend.research_data import canonical_json_bytes
from backend.database import (
    admins, audit_log, backtests, candles, paper_balances, paper_bot_intents, paper_bots, paper_risk_settings,
    paper_rotation_decisions, paper_trade_orders,
)
from backend.main import app, session
from backend.schemas import PaperBotCreate, RotationBotCreate, RotationRequest

BOT_REQUEST = TypeAdapter(PaperBotCreate)
# R2b configuration from research/deflated-sharpe-2026-12/R2b.json. The test image omits research artifacts.
ROTATION = {
    "symbols": ["BTCUSDT", "ETHUSDT", "BNBUSDT", "SOLUSDT", "XRPUSDT", "DOGEUSDT", "ADAUSDT", "TRXUSDT",
                "LINKUSDT", "AVAXUSDT"],
    "feature": "momentum", "period": 20, "direction": "high", "top_k": 2, "rebalance_bars": 7,
    "weighting": "equal", "absolute_filter": True, "regime_sma": 200, "composite": None,
    "hedge": None, "enforce_policy_caps": False,
}
FROZEN_PARAMS = {"period": 60, "top_k": 2, "rebalance_bars": 7}
PASSING_SHARPE = "0.7456"
SYMBOLS = ROTATION["symbols"][:3]
DAY = timedelta(days=1)
USER = "rotation-test"
requires_database = pytest.mark.skipif(
    not environ.get("QT_TEST_API_URL"), reason="requires Compose TimescaleDB and Redis",
)


def _body(**changes):
    return {
        "name": "Rotation test", "strategy": "rotation", "symbol": ROTATION["symbols"][0],
        "interval": "1d", "rotation": ROTATION, "research_run_id": uuid4(),
        "order_notional_usdt": "100", **changes,
    }


def test_rotation_bot_accepts_r2b_request():
    created = BOT_REQUEST.validate_python(_body(venue="exchange"))
    assert isinstance(created, RotationBotCreate)
    assert created.rotation.model_dump(mode="json") == ROTATION


def test_bot_config_fingerprint_preserves_api_decimal_representation():
    row = {
        "strategy": "rotation", "symbol": "BTCUSDT", "interval": "1d", "params": FROZEN_PARAMS,
        "rotation_spec": ROTATION, "order_notional_usdt": Decimal("100.00"), "venue": "paper",
    }
    expected = {
        "strategy": "rotation", "symbol": "BTCUSDT", "interval": "1d", "params": FROZEN_PARAMS,
        "rotation_spec": ROTATION, "order_notional_usdt": "100.00", "venue": "paper",
    }
    assert bots._bot_config_fingerprint(row) == sha256(canonical_json_bytes(expected)).hexdigest()


@pytest.mark.parametrize(("changes", "message"), [
    ({"research_run_id": None}, "rotation: research run is required"),
    ({"params": FROZEN_PARAMS}, "rotation: parameters come from the research run"),
    ({"risk_pct": None}, "rotation: risk_pct is not supported"),
    ({"venue": "live"}, "rotation: paper and testnet bots only"),
    ({"rotation": {**ROTATION, "feature": "composite"}}, "rotation: composite features are not supported"),
    ({"rotation": {**ROTATION, "feature": "funding_rate"}}, "rotation: funding_rate is not supported"),
    ({"rotation": {**ROTATION, "feature": "taker_buy_ratio"}}, "rotation: taker_buy_ratio is not supported"),
    ({"symbol": "ETHUSDT"}, "rotation: symbols must start with the bot symbol"),
])
def test_rotation_bot_refuses_unsupported_inputs(changes, message):
    body = _body(**changes)
    if body["research_run_id"] is None:
        del body["research_run_id"]
    with pytest.raises(ValidationError, match=message):
        BOT_REQUEST.validate_python(body)


def test_policy_capped_rotation_rejects_budget_below_minimum_order():
    body = _body(
        order_notional_usdt="10",
        rotation={**ROTATION, "enforce_policy_caps": True},
    )
    with pytest.raises(ValidationError, match="policy-capped budget cannot fund the minimum order"):
        BOT_REQUEST.validate_python(body)

    body["order_notional_usdt"] = "12"
    assert BOT_REQUEST.validate_python(body).rotation.enforce_policy_caps is True


def test_rotation_bot_api_names_unsupported_feature_without_echoing_request(monkeypatch):
    async def logged_in():
        return None

    async def post(body):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            return await client.post("/api/v1/paper/bots", json=body)

    monkeypatch.setitem(app.dependency_overrides, session, logged_in)
    response = asyncio.run(post(_body(
        research_run_id=str(uuid4()), rotation={**ROTATION, "feature": "composite"}, password="test-secret",
    )))
    assert response.status_code == 422
    assert response.json()["detail"][0]["msg"] == "rotation: composite features are not supported"
    assert "test-secret" not in response.text


async def _seed_run(connection, deflated=PASSING_SHARPE, params=FROZEN_PARAMS):
    run_id = uuid4()
    now = datetime.now(timezone.utc) - DAY
    await connection.execute(insert(backtests).values(
        id=run_id, username=USER, status="succeeded", created_at=now,
        request={
            "symbol": ROTATION["symbols"][0], "interval": "1d", "rotation": ROTATION,
            "fee_rate": "0.001", "slippage_bps": "5",
        },
        result={
            "walk_forward": {
                "folds": [
                    {"params": FROZEN_PARAMS, "test_end": (now - DAY * days).isoformat(), "out_of_sample": {"fills": 3}}
                    for days in (3, 2, 1)
                ] + [{"params": params, "test_end": now.isoformat(), "out_of_sample": {"fills": 3}}],
                "out_of_sample_sharpe": "0.8", "efficiency": "0.7", "profitable_folds": 3,
            },
            "history": {"missing_bars": 0},
            "robustness": {"trials": 2, "deflated_sharpe": deflated},
        },
    ))
    return run_id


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


@requires_database
def test_rotation_research_must_match_spec_symbol_and_interval(replay_database):
    async def scenario(engine):
        async with engine.begin() as connection:
            run_id = await _seed_run(connection)
            body = _body(research_run_id=run_id)
            assert (await bots._check_research(connection, USER, BOT_REQUEST.validate_python(body)))["request"][
                "rotation"
            ] == ROTATION
            for mismatch in (
                {"rotation": {**ROTATION, "symbols": SYMBOLS}},
                {"symbol": "ETHUSDT"},
                {"interval": "4h"},
                {"strategy": "momentum"},
            ):
                with pytest.raises(HTTPException) as error:
                    await bots._check_research(connection, USER, {**body, **mismatch})
                assert (error.value.status_code, error.value.detail) == (409, "research_mismatch")

    _with_database(replay_database, scenario)


@requires_database
def test_exchange_rotation_freezes_params_and_applies_research_gate(replay_database, monkeypatch):
    monkeypatch.setattr(bots.exchange, "mode", lambda: "testnet")

    async def scenario(engine):
        async with engine.begin() as connection:
            passing = await _seed_run(connection)
            failing = await _seed_run(connection, deflated="0.5999")
            invalid = await _seed_run(connection, params={**FROZEN_PARAMS, "period": True})
            new_params = {**FROZEN_PARAMS, "period": 20}
            replacement = await _seed_run(connection, params=new_params)
        body = BOT_REQUEST.validate_python(_body(venue="exchange", research_run_id=passing))
        created = await bots.create_bot(engine, USER, body)
        assert created.params == FROZEN_PARAMS
        assert created.rotation_spec.model_dump(mode="json") == ROTATION
        assert created.research.approved
        assert Decimal(created.position_qty) == 0

        await bots.set_bot_status(engine, USER, created.id, "stopped")
        for run_id, expected in ((failing, "research_deflated_sharpe_low"), (invalid, "research_mismatch")):
            with pytest.raises(HTTPException) as error:
                await bots.create_bot(engine, USER, body.model_copy(update={"research_run_id": run_id}))
            assert (error.value.status_code, error.value.detail) == (409, expected)
        with pytest.raises(HTTPException) as error:
            await bots.set_bot_status(engine, USER, created.id, "running", research_run_id=failing)
        assert (error.value.status_code, error.value.detail) == (409, "research_deflated_sharpe_low")

        restarted = await bots.set_bot_status(engine, USER, created.id, "running")
        assert restarted.params == FROZEN_PARAMS and restarted.status == "running"
        relinked = await bots.set_bot_status(engine, USER, created.id, "running", research_run_id=replacement)
        assert relinked.research.run_id == replacement
        assert relinked.params == new_params
        restarted_while_running = await bots.set_bot_status(engine, USER, created.id, "running")
        assert restarted_while_running.status == "running"
        await bots.set_bot_status(engine, USER, created.id, "stopped")
        await bots.remove_bot(engine, USER, created.id)
        async with engine.connect() as connection:
            audits = (await connection.execute(select(
                audit_log.c.action, audit_log.c.detail,
            ).where(
                audit_log.c.username == USER,
                audit_log.c.action.in_((
                    "paper.bot.create", "paper.bot.start", "paper.bot.stop", "paper.bot.relink", "paper.bot.delete",
                )),
                audit_log.c.detail["bot_id"].astext == str(created.id),
            ).order_by(audit_log.c.id))).mappings().all()
        assert [row["action"] for row in audits] == [
            "paper.bot.create", "paper.bot.stop", "paper.bot.start", "paper.bot.relink",
            "paper.bot.start", "paper.bot.stop", "paper.bot.delete",
        ]
        assert audits[0]["detail"]["last_candle_open_ts_before"] is None
        assert audits[0]["detail"]["last_candle_open_ts_after"]
        restart_audit = audits[4]["detail"]
        assert restart_audit["before_status"] == restart_audit["after_status"] == "running"
        assert restart_audit["before_config_sha256"] == restart_audit["after_config_sha256"]
        assert restart_audit["last_candle_open_ts_before"]
        assert restart_audit["last_candle_open_ts_after"]
        relink_audit = audits[3]["detail"]
        assert relink_audit["research_run_id_before"] == str(passing)
        assert relink_audit["research_run_id_after"] == str(replacement)
        assert relink_audit["before_config_sha256"] != relink_audit["after_config_sha256"]
        assert relink_audit["evidence_window"] == "split_or_invalidate_per_ADR039"
        assert relink_audit["reason"] == "operator requested relink"
        assert audits[-1]["detail"]["after_config_sha256"] is None

    _with_database(replay_database, scenario)


START = datetime(2024, 1, 1, tzinfo=timezone.utc)


def _bar(symbol, index):
    close = {
        "BTCUSDT": 100 + index if index < 224 else 50,
        "ETHUSDT": 300 + index * 4,
        "BNBUSDT": 200 + index if index < 217 else 1000,
    }[symbol]
    return {
        "exchange": market.EXCHANGE, "market": market.MARKET, "timeframe": "1d",
        "symbol": symbol, "open_ts": START + DAY * index, "is_closed": True, "signal": 0,
        "open": close, "close": close, "high": close + 1, "low": close - 1, "volume": 100,
    }


async def _seed_bot(connection, **changes):
    bot_id = uuid4()
    await connection.execute(insert(paper_bots).values(**{
        "id": bot_id, "username": USER, "name": "Rotation test", "strategy": "rotation",
        "symbol": SYMBOLS[0], "interval": "1d", "rotation_spec": {**ROTATION, "symbols": SYMBOLS},
        "params": FROZEN_PARAMS, "order_notional_usdt": Decimal("100"), "status": "running", **changes,
    }))
    return bot_id


@requires_database
def test_rotation_rebalances_momentum_then_stands_aside_on_btc_regime(replay_database):
    async def scenario(engine):
        async with engine.begin() as connection:
            bot_id = await _seed_bot(connection)
            await connection.execute(insert(paper_balances), [
                {"username": USER, "asset": market.base_asset(symbol), "free": Decimal("3"), "locked": Decimal("0")}
                for symbol in SYMBOLS
            ])
            await connection.execute(insert(candles), [
                _bar(symbol, index) for symbol in SYMBOLS for index in range(210)
            ])

            async def rebalance_at(index, expected, *, changed=True):
                latest = START + DAY * index
                assert await bots.decide(connection, bot_id, latest + DAY) is changed
                intents = (await connection.execute(select(paper_bot_intents).where(
                    paper_bot_intents.c.bot_id == bot_id, paper_bot_intents.c.open_ts == latest,
                ))).mappings().all()
                assert {(intent["symbol"], intent["action"]) for intent in intents} == expected
                assert all(intent["timeframe"] == "1d" and intent["detail"] == "rotation" for intent in intents)
                return await connection.scalar(select(paper_bots.c.state).where(paper_bots.c.id == bot_id))

            async def book_holdings(state, *held):
                await connection.execute(update(paper_bots).where(paper_bots.c.id == bot_id).values(
                    state={**state, "positions": dict.fromkeys(held, "1")},
                ))

            state = await rebalance_at(209, {("BTCUSDT", "BUY"), ("ETHUSDT", "BUY")})
            assert state["target"] == {"BTCUSDT": "0.5", "ETHUSDT": "0.5"}
            assert state["target_notional"] == {"BTCUSDT": "50.0", "ETHUSDT": "50.0"}
            assert state["policy_version"] == bots.ROTATION_RUNTIME_POLICY_VERSION
            assert state["budget_semantics"] == "order_notional_total_budget"
            assert state["evidence_class"] == "operational_observation"
            assert state["last_rebalance_open_ts"] == (START + DAY * 209).isoformat()
            await book_holdings(state, "BTCUSDT", "ETHUSDT")

            await connection.execute(insert(candles), [
                _bar(symbol, index) for symbol in SYMBOLS for index in range(210, 217)
                if (symbol, index) != ("ETHUSDT", 216)
            ])
            state = await rebalance_at(216, {("BTCUSDT", "SELL"), ("BNBUSDT", "BUY")})
            assert state["positions"] == {"BTCUSDT": "1", "ETHUSDT": "1"}
            assert set(state["target"]) == {"BTCUSDT", "BNBUSDT"}

            await connection.execute(insert(candles).values(_bar("ETHUSDT", 216)))
            await connection.execute(insert(candles), [
                _bar(symbol, index) for symbol in SYMBOLS for index in range(217, 224)
            ])
            state = await rebalance_at(223, {
                ("BTCUSDT", "SELL"), ("ETHUSDT", "SELL"), ("BNBUSDT", "BUY"),
            })
            assert state["target"] == {"ETHUSDT": "0.5", "BNBUSDT": "0.5"}
            await book_holdings(state, "ETHUSDT", "BNBUSDT")

            await connection.execute(insert(candles), [_bar(symbol, 224) for symbol in SYMBOLS])
            assert await rebalance_at(224, set(), changed=False) == {
                **state, "positions": {"ETHUSDT": "1", "BNBUSDT": "1"},
            }
            await connection.execute(insert(candles), [
                _bar(symbol, index) for symbol in SYMBOLS for index in range(225, 231)
            ])
            state = await rebalance_at(230, {("ETHUSDT", "SELL"), ("BNBUSDT", "SELL")})
            assert state["target"] == {}

    _with_database(replay_database, scenario)


@requires_database
def test_paper_rotation_executes_multiple_orders_for_one_candle(replay_database):
    async def scenario(engine):
        latest = START + 209 * DAY
        now = latest + DAY
        symbols = ("ETHUSDT", "BNBUSDT")
        books = trading.Books(books={symbol: {
            "bids": [(Decimal("100"), Decimal("100"))], "asks": [(Decimal("100"), Decimal("100"))],
        } for symbol in symbols})
        async with engine.begin() as connection:
            bot_id = await _seed_bot(connection, state={"target": dict.fromkeys(symbols, "0.5")})
            await connection.execute(insert(candles), [
                {**_bar(symbol, 209), "timeframe": "1m", "open_ts": now, "close": 100} for symbol in symbols
            ])
            await connection.execute(insert(paper_bot_intents), [
                dict(id=uuid4(), bot_id=bot_id, exchange=market.EXCHANGE, market=market.MARKET,
                     symbol=symbol, timeframe="1d", open_ts=latest, action="BUY", detail="rotation",
                     target_notional=Decimal("50"), policy_version=bots.ROTATION_RUNTIME_POLICY_VERSION)
                for symbol in symbols
            ])

        assert await bots.execute_intents(engine, now, books=books) == 2
        async with engine.connect() as connection:
            positions = (await connection.execute(select(paper_bots.c.position_qty, paper_bots.c.state).where(
                paper_bots.c.id == bot_id,
            ))).one()
            assert positions.position_qty == 0
            assert {symbol: Decimal(qty) for symbol, qty in positions.state["positions"].items()} == {
                symbol: Decimal("0.5") for symbol in symbols
            }
            orders = (await connection.execute(select(paper_trade_orders.c.symbol, paper_trade_orders.c.quantity)
                                               .where(paper_trade_orders.c.bot_id == bot_id))).all()
            assert dict(orders) == {symbol: Decimal("0.5") for symbol in symbols}

    _with_database(replay_database, scenario)


@requires_database
def test_paper_rotation_delta_intents_increase_and_trim_to_target(replay_database):
    async def scenario(engine):
        latest = START + 209 * DAY
        now = latest + DAY
        books = trading.Books(books={symbol: {
            "bids": [(Decimal("100"), Decimal("100"))], "asks": [(Decimal("100"), Decimal("100"))],
        } for symbol in ("ETHUSDT", "BNBUSDT")})
        async with engine.begin() as connection:
            bot_id = await _seed_bot(connection, state={
                "positions": {"ETHUSDT": "0.25", "BNBUSDT": "0.5"},
            })
            await connection.execute(insert(paper_balances), [
                {"username": USER, "asset": "ETH", "free": Decimal("0.25"), "locked": Decimal("0")},
                {"username": USER, "asset": "BNB", "free": Decimal("0.5"), "locked": Decimal("0")},
            ])
            await connection.execute(insert(candles), [
                {**_bar(symbol, 209), "timeframe": "1m", "open_ts": now, "close": 100}
                for symbol in ("ETHUSDT", "BNBUSDT")
            ])
            await connection.execute(insert(paper_bot_intents), [
                dict(id=uuid4(), bot_id=bot_id, exchange=market.EXCHANGE, market=market.MARKET,
                     symbol="ETHUSDT", timeframe="1d", open_ts=latest, action="BUY", detail="rotation",
                     target_notional=Decimal("50"), policy_version=bots.ROTATION_RUNTIME_POLICY_VERSION),
                dict(id=uuid4(), bot_id=bot_id, exchange=market.EXCHANGE, market=market.MARKET,
                     symbol="BNBUSDT", timeframe="1d", open_ts=latest, action="SELL", detail="rotation",
                     target_notional=Decimal("20"), policy_version=bots.ROTATION_RUNTIME_POLICY_VERSION),
            ])

        assert await bots.execute_intents(engine, now, books=books) == 2
        async with engine.connect() as connection:
            state = await connection.scalar(select(paper_bots.c.state).where(paper_bots.c.id == bot_id))
            assert {symbol: Decimal(qty) for symbol, qty in state["positions"].items()} == {
                "ETHUSDT": Decimal("0.5"), "BNBUSDT": Decimal("0.2"),
            }
            orders = (await connection.execute(select(
                paper_trade_orders.c.symbol, paper_trade_orders.c.side, paper_trade_orders.c.quantity,
            ).where(paper_trade_orders.c.bot_id == bot_id))).all()
            assert {(row.symbol, row.side): row.quantity for row in orders} == {
                ("ETHUSDT", "BUY"): Decimal("0.25"),
                ("BNBUSDT", "SELL"): Decimal("0.3"),
            }

    _with_database(replay_database, scenario)


@requires_database
def test_paper_rotation_buy_topup_uses_available_free_quote(replay_database):
    async def scenario(engine):
        latest = START + 209 * DAY
        now = latest + DAY
        books = trading.Books(books={"ETHUSDT": {
            "bids": [(Decimal("100"), Decimal("100"))], "asks": [(Decimal("100"), Decimal("100"))],
        }})
        async with engine.begin() as connection:
            bot_id = await _seed_bot(connection, state={"positions": {"ETHUSDT": "0.25"}})
            await connection.execute(insert(paper_balances), [
                {"username": USER, "asset": market.QUOTE_ASSET, "free": Decimal("10"), "locked": Decimal("0")},
                {"username": USER, "asset": "ETH", "free": Decimal("0.25"), "locked": Decimal("0")},
            ])
            await connection.execute(insert(paper_risk_settings).values(
                username=USER, max_position_pct=Decimal("100"),
            ))
            await connection.execute(insert(candles), [
                {**_bar("ETHUSDT", 209), "timeframe": "1m", "open_ts": now, "close": 100},
            ])
            await connection.execute(insert(paper_bot_intents).values(
                id=uuid4(), bot_id=bot_id, exchange=market.EXCHANGE, market=market.MARKET,
                symbol="ETHUSDT", timeframe="1d", open_ts=latest, action="BUY", detail="rotation",
                target_notional=Decimal("50"), policy_version=bots.ROTATION_RUNTIME_POLICY_VERSION,
            ))

        assert await bots.execute_intents(engine, now, books=books) == 1
        async with engine.connect() as connection:
            state = await connection.scalar(select(paper_bots.c.state).where(paper_bots.c.id == bot_id))
            quantity = Decimal(state["positions"]["ETHUSDT"])
            assert Decimal("0.25") < quantity < Decimal("0.35")
            order = (await connection.execute(select(paper_trade_orders.c.quantity).where(
                paper_trade_orders.c.bot_id == bot_id,
            ))).one()
            assert order.quantity < Decimal("0.25")

    _with_database(replay_database, scenario)


@requires_database
def test_rotation_midperiod_invalid_risk_reduces_once_without_rebalance_clock(replay_database):
    async def scenario(engine):
        risk_rotation = {
            **ROTATION,
            "allocation": "mean_variance",
            "risk_aversion": 5,
            "risk_gate": {},
            "enforce_policy_caps": True,
        }
        params = {**FROZEN_PARAMS, "risk_aversion": 5, "cvar_limit_pct": 3}
        latest = START + DAY * 49
        async with engine.begin() as connection:
            bot_id = await _seed_bot(
                connection,
                rotation_spec=risk_rotation,
                params=params,
                state={
                    "positions": {"BTCUSDT": "1"},
                    "target": {},
                    "last_rebalance_open_ts": latest.isoformat(),
                },
            )
            await connection.execute(insert(candles), [
                _trending_bar(symbol, index)
                for symbol in ROTATION["symbols"] for index in range(50)
            ])

            assert await bots.decide(connection, bot_id, latest + DAY) is True
            intents = (await connection.execute(select(paper_bot_intents).where(
                paper_bot_intents.c.bot_id == bot_id,
            ))).all()
            assert len(intents) == 1
            assert (intents[0].symbol, intents[0].action) == ("BTCUSDT", "SELL")
            assert intents[0].detail == bots.ROTATION_RISK_DETAIL
            assert Decimal(intents[0].target_notional) == 0
            assert intents[0].policy_version == bots.ROTATION_RUNTIME_POLICY_VERSION
            state = await connection.scalar(select(paper_bots.c.state).where(paper_bots.c.id == bot_id))
            assert state["last_rebalance_open_ts"] == latest.isoformat()
            assert state["risk"]["reason"] == "missing_close_history"
            assert state["risk"]["reduce_only"] is True

            await connection.execute(insert(candles), [
                _trending_bar(symbol, 50) for symbol in ROTATION["symbols"]
            ])
            assert await bots.decide(connection, bot_id, latest + DAY * 2) is False
            count = await connection.scalar(select(
                func.count(paper_bot_intents.c.id),
            ).where(paper_bot_intents.c.bot_id == bot_id))
            assert count == 1

    _with_database(replay_database, scenario)


@requires_database
def test_rotation_bot_migration_round_trip(replay_database):
    async def scenario(engine):
        async with engine.begin() as connection:
            bot_id = await _seed_bot(connection)
        env = {**environ, "QT_DATABASE_URL": replay_database.render_as_string(hide_password=False)}
        command = [executable, "-m", "alembic", "-c", "backend/alembic.ini"]
        run([*command, "downgrade", "0031_composite_bots"], env=env, check=True)
        async with engine.connect() as connection:
            assert await connection.scalar(select(paper_bots.c.id).where(paper_bots.c.id == bot_id)) is None
        run([*command, "upgrade", "head"], env=env, check=True)
        async with engine.connect() as connection:
            await connection.execute(select(paper_bots.c.rotation_spec).limit(1))

    _with_database(replay_database, scenario)


def _trending_bar(symbol, index):
    offset = ROTATION["symbols"].index(symbol)
    price = 100 * 1.02 ** index + offset * 10
    return {
        **_bar("BTCUSDT", index),
        "symbol": symbol,
        "open": price,
        "close": price,
        "high": price * 1.01,
        "low": price * 0.99,
    }


def test_rotation_research_provenance_binds_typed_manifest_and_rejects_param_mismatch():
    params = {"period": 60, "top_k": 2, "rebalance_bars": 7}
    config = {"rotation": ROTATION, "walk_forward": {"train_bars": 50, "test_bars": 10}}
    frozen_hash = sha256(canonical_json_bytes(params)).hexdigest()
    manifest = build_manifest(
        config=config, data_sha256="input", policy_version="rotation-policy-v2",
        freeze_sha256="f" * 64, frozen_params_sha256=frozen_hash, data_fingerprint_v2="d" * 64,
    )
    run = {"request": config, "result": {"manifest": manifest, "summary": {"input_sha256": "input"}}}
    provenance = bots._rotation_research_provenance(run, params)
    assert provenance == {
        "policy_version": "rotation-policy-v2",
        "freeze_sha256": "f" * 64,
        "frozen_params_sha256": frozen_hash,
        "data_fingerprint_v2": "d" * 64,
        "budget_semantics": "order_notional_total_budget",
    }

    manifest["frozen_params_sha256"] = "0" * 64
    with pytest.raises(HTTPException) as error:
        bots._rotation_research_provenance(run, params)
    assert error.value.status_code == 409
    assert error.value.detail == "research_mismatch"


def test_rotation_delta_actions_cover_increase_trim_exit_and_entry():
    actions = bots._rotation_delta_actions(
        {"BTCUSDT": Decimal("1"), "BNBUSDT": Decimal("1")},
        {"BTCUSDT": Decimal("120"), "ETHUSDT": Decimal("30"), "BNBUSDT": Decimal("0")},
        {"BTCUSDT": Decimal("100"), "ETHUSDT": Decimal("100"), "BNBUSDT": Decimal("100")},
        {"BTCUSDT", "ETHUSDT", "BNBUSDT"},
    )
    assert actions == {"BTCUSDT": "BUY", "BNBUSDT": "SELL", "ETHUSDT": "BUY"}


def test_midperiod_risk_weights_keep_drift_but_honor_exit_targets():
    current = {"BTCUSDT": 0.6, "ETHUSDT": 0.2, "BNBUSDT": 0.0}
    symbols = ["BTCUSDT", "ETHUSDT", "BNBUSDT"]

    assert bots._rotation_midperiod_risk_weights(
        current, {"BTCUSDT": "0.5"}, symbols,
    ) == {"BTCUSDT": 0.6, "ETHUSDT": 0.0, "BNBUSDT": 0.0}
    assert bots._rotation_midperiod_risk_weights(current, {}, symbols) == dict.fromkeys(symbols, 0.0)
    assert bots._rotation_midperiod_risk_weights(current, None, symbols) == current


def test_rotation_risk_overlay_missing_history_is_reduce_only():
    spec = RotationRequest.model_validate({
        **ROTATION,
        "allocation": "mean_variance",
        "risk_aversion": 5,
        "risk_gate": {},
        "enforce_policy_caps": True,
    })
    bars = {symbol: [_trending_bar(symbol, index) for index in range(50)] for symbol in ROTATION["symbols"]}
    adjusted, diagnostics = bots._rotation_risk_overlay(
        spec, {"risk_aversion": 5, "cvar_limit_pct": 3}, bars,
        {"BTCUSDT": Decimal("0.4")}, {"BTCUSDT": Decimal("0.5"), "ETHUSDT": Decimal("0.2")},
        Decimal("100"), DAY, required_latest=START + DAY * 49,
    )
    assert diagnostics["valid"] is False
    assert diagnostics["reduce_only"] is True
    assert diagnostics["reason"] == "missing_close_history"
    assert adjusted["BTCUSDT"] <= diagnostics["current_weights"]["BTCUSDT"]
    assert adjusted["ETHUSDT"] == 0


def test_rotation_risk_inputs_flag_missing_marks_and_stale_history():
    weights, missing = bots._rotation_current_weights(
        {"BTCUSDT": Decimal("1")}, {"BTCUSDT": []}, ["BTCUSDT"], Decimal("100"),
    )
    assert weights == {"BTCUSDT": 0.0}
    assert missing == ["BTCUSDT"]

    rows = [_trending_bar("BTCUSDT", index) for index in range(2)]
    first = dict(_trending_bar("ETHUSDT", 0))
    first["open_ts"] -= DAY
    eth_rows = [first, _trending_bar("ETHUSDT", 0)]
    assert bots._rotation_returns_matrix(
        {"BTCUSDT": rows, "ETHUSDT": eth_rows},
        ["BTCUSDT", "ETHUSDT"], DAY, 1, START + DAY,
    ) is None
    aligned = {"BTCUSDT": rows, "ETHUSDT": rows}
    assert bots._rotation_returns_matrix(aligned, ["BTCUSDT", "ETHUSDT"], DAY, 1, START + DAY) is not None
    assert bots._rotation_returns_matrix(aligned, ["BTCUSDT", "ETHUSDT"], DAY, 1, START + DAY * 2) is None


def test_rotation_selection_mean_variance_uses_allocator_and_policy_caps():
    spec = RotationRequest.model_validate({
        **ROTATION,
        "allocation": "mean_variance",
        "risk_aversion": 5,
        "risk_gate": {},
        "enforce_policy_caps": True,
    })
    bars = {symbol: [_trending_bar(symbol, index) for index in range(210)] for symbol in ROTATION["symbols"]}
    diagnostics = {}
    weights, usable, reason = bots.rotation_selection(
        spec, {**FROZEN_PARAMS, "risk_aversion": 5}, bars, START + DAY * 209, DAY,
        previous_weights={}, allocation_diagnostics=diagnostics,
    )
    assert reason is None
    assert len(usable) == len(ROTATION["symbols"])
    assert diagnostics["solver_attempted"] is True
    assert sum(float(weight) for weight in weights.values()) <= 0.9 + 1e-12
    assert max(float(weight) for weight in weights.values()) <= 0.45 + 1e-12


def test_rotation_selection_equal_policy_caps_targets():
    spec = RotationRequest.model_validate({**ROTATION, "enforce_policy_caps": True})
    bars = {symbol: [_trending_bar(symbol, index) for index in range(210)] for symbol in ROTATION["symbols"]}

    weights, usable, reason = bots.rotation_selection(
        spec, FROZEN_PARAMS, bars, START + DAY * 209, DAY,
    )

    assert reason is None
    assert len(usable) == len(ROTATION["symbols"])
    assert list(weights.values()) == [Decimal("0.45"), Decimal("0.45")]
    assert sum(weights.values(), Decimal("0")) == Decimal("0.90")


def test_pre_submit_risk_projects_other_pending_buy_targets(monkeypatch):
    async def scenario():
        spec = RotationRequest.model_validate({
            **ROTATION,
            "allocation": "mean_variance",
            "risk_aversion": 5,
            "risk_gate": {},
            "enforce_policy_caps": True,
        })
        now = START + DAY * 300
        intent_id = uuid4()

        class PendingResult:
            def all(self):
                return [SimpleNamespace(symbol="BNBUSDT", target_notional=Decimal("20"))]

        class Connection:
            async def execute(self, _query):
                return PendingResult()

        async def closed_bars(_connection, symbol, _interval, _limit, end=None):
            return [{"open_ts": end - DAY, "close": 100}]

        captured = {}

        def overlay(_spec, _params, _bars, _positions, target, _budget, _interval, required_latest=None):
            captured.update(target)
            return target, {
                "valid": True, "reduce_only": False, "reason": None,
            }

        monkeypatch.setattr(bots, "_closed_bars", closed_bars)
        monkeypatch.setattr(bots, "_rotation_risk_overlay", overlay)
        bot = {
            "id": uuid4(), "rotation_spec": spec.model_dump(mode="json"), "interval": "1d",
            "order_notional_usdt": Decimal("100"), "state": {"positions": {}},
            "params": {"risk_aversion": 5, "cvar_limit_pct": 3},
        }
        intent = {
            "id": intent_id, "action": "BUY", "target_notional": Decimal("50"),
        }
        assert await bots._rotation_pre_submit_risk_block(
            Connection(), bot, intent, Decimal("0"), "BTCUSDT", now,
        ) is None
        assert captured["BTCUSDT"] == pytest.approx(0.5)
        assert captured["BNBUSDT"] == pytest.approx(0.2)

    asyncio.run(scenario())


def test_pre_submit_risk_rejects_stale_close_history(monkeypatch):
    async def scenario():
        spec = RotationRequest.model_validate({
            **ROTATION,
            "allocation": "mean_variance",
            "risk_aversion": 5,
            "risk_gate": {},
            "enforce_policy_caps": True,
        })
        now = START + DAY * 300
        stale_latest = now - DAY * 2

        class PendingResult:
            def all(self):
                return []

        class Connection:
            async def execute(self, _query):
                return PendingResult()

        async def closed_bars(_connection, _symbol, _interval, _limit, end=None):
            return [
                {
                    "open_ts": stale_latest - DAY * (250 - index),
                    "close": Decimal("100") + Decimal(index) / 100,
                }
                for index in range(251)
            ]

        monkeypatch.setattr(bots, "_closed_bars", closed_bars)
        bot = {
            "id": uuid4(), "rotation_spec": spec.model_dump(mode="json"), "interval": "1d",
            "order_notional_usdt": Decimal("100"), "state": {"positions": {}},
            "params": {"risk_aversion": 5, "cvar_limit_pct": 3},
        }
        intent = {"id": uuid4(), "action": "BUY", "target_notional": Decimal("50")}
        assert await bots._rotation_pre_submit_risk_block(
            Connection(), bot, intent, Decimal("0"), "BTCUSDT", now,
        ) == "risk_snapshot_invalid"

    asyncio.run(scenario())


def test_rotation_selection_uses_frozen_period_and_preserves_empty_regime_decision():
    spec = RotationRequest.model_validate({**ROTATION, "symbols": SYMBOLS})
    bars = {symbol: [_bar(symbol, index) for index in range(210)] for symbol in SYMBOLS}
    weights, usable, reason = bots.rotation_selection(spec, FROZEN_PARAMS, bars, START + DAY * 209, DAY)
    assert weights == {"BTCUSDT": Decimal("0.5"), "ETHUSDT": Decimal("0.5")}
    assert usable == set(SYMBOLS)
    assert reason is None
    assert bots.rotation_selection(spec, FROZEN_PARAMS, bars, START + DAY * 39, DAY) == (
        {}, set(), "insufficient_data",
    )

    bars = {symbol: [_bar(symbol, index) for index in range(225)] for symbol in SYMBOLS}
    weights, usable, reason = bots.rotation_selection(spec, FROZEN_PARAMS, bars, START + DAY * 224, DAY)
    assert weights == {}
    assert usable == set(SYMBOLS)
    assert reason == "btc_regime"


def _flat_bar(symbol, index):
    return {**_bar(symbol, index), "open": 100, "close": 100, "high": 101, "low": 99}


async def _seed_candles(connection, count, bar=_bar):
    await connection.execute(insert(candles), [
        bar(symbol, index) for symbol in SYMBOLS for index in range(count)
    ])


async def _decisions(connection, bot_id):
    return (await connection.execute(select(paper_rotation_decisions).where(
        paper_rotation_decisions.c.bot_id == bot_id,
    ).order_by(paper_rotation_decisions.c.candle_open_ts))).mappings().all()


@requires_database
def test_records_stand_aside_on_btc_regime_exactly_once(replay_database):
    async def scenario(engine):
        async with engine.begin() as connection:
            bot_id = await _seed_bot(connection)
            await _seed_candles(connection, 225)

            assert await bots.decide(connection, bot_id, START + DAY * 225) is False
            marks = await _decisions(connection, bot_id)
            assert len(marks) == 1
            assert marks[0]["candle_open_ts"] == START + DAY * 224
            assert marks[0]["outcome"] == "stand_aside"
            assert marks[0]["reason"] == "btc_regime"
            assert marks[0]["recorded_at"] == START + DAY * 225

            # A retry that lost the decision state re-decides the same
            # candle; the unique key keeps exactly one mark.
            state = await connection.scalar(
                select(paper_bots.c.state).where(paper_bots.c.id == bot_id))
            state = {key: value for key, value in state.items()
                     if key != "last_rebalance_open_ts"}
            await connection.execute(update(paper_bots).where(paper_bots.c.id == bot_id).values(
                state=state, last_candle_open_ts=None,
            ))
            assert await bots.decide(connection, bot_id, START + DAY * 225) is False
            assert len(await _decisions(connection, bot_id)) == 1

            # Not yet due for the next rebalance: no mark for these candles.
            await connection.execute(insert(candles), [
                _bar(symbol, index) for symbol in SYMBOLS for index in range(225, 228)
            ])
            assert await bots.decide(connection, bot_id, START + DAY * 228) is False
            assert len(await _decisions(connection, bot_id)) == 1

    _with_database(replay_database, scenario)


@requires_database
def test_records_stand_aside_no_eligible_targets(replay_database):
    async def scenario(engine):
        async with engine.begin() as connection:
            bot_id = await _seed_bot(connection)
            await _seed_candles(connection, 210, _flat_bar)

            assert await bots.decide(connection, bot_id, START + DAY * 210) is False
            marks = await _decisions(connection, bot_id)
            assert len(marks) == 1
            assert marks[0]["candle_open_ts"] == START + DAY * 209
            assert marks[0]["reason"] == "no_eligible_targets"

    _with_database(replay_database, scenario)


@requires_database
def test_records_stand_aside_not_on_insufficient_data(replay_database):
    async def scenario(engine):
        async with engine.begin() as connection:
            bot_id = await _seed_bot(connection)
            await _seed_candles(connection, 40)

            assert await bots.decide(connection, bot_id, START + DAY * 40) is False
            assert await _decisions(connection, bot_id) == []

    _with_database(replay_database, scenario)


@requires_database
def test_records_stand_aside_not_when_target_nonempty(replay_database):
    async def scenario(engine):
        async with engine.begin() as connection:
            bot_id = await _seed_bot(connection)
            await _seed_candles(connection, 210)

            assert await bots.decide(connection, bot_id, START + DAY * 210) is True
            assert await _decisions(connection, bot_id) == []

    _with_database(replay_database, scenario)


@requires_database
def test_records_stand_aside_not_when_position_held(replay_database):
    async def scenario(engine):
        async with engine.begin() as connection:
            bot_id = await _seed_bot(connection, state={"positions": {"ETHUSDT": "1"}})
            await _seed_candles(connection, 225)

            assert await bots.decide(connection, bot_id, START + DAY * 225) is True
            assert await _decisions(connection, bot_id) == []

    _with_database(replay_database, scenario)


@requires_database
def test_records_stand_aside_not_with_pending_intent(replay_database):
    async def scenario(engine):
        async with engine.begin() as connection:
            bot_id = await _seed_bot(connection)
            await _seed_candles(connection, 225)
            await connection.execute(insert(paper_bot_intents).values(
                id=uuid4(), bot_id=bot_id, exchange=market.EXCHANGE, market=market.MARKET,
                symbol="ETHUSDT", timeframe="1d", open_ts=START + DAY * 224,
                action="BUY", detail="rotation",
            ))

            assert await bots.decide(connection, bot_id, START + DAY * 225) is False
            assert await _decisions(connection, bot_id) == []

    _with_database(replay_database, scenario)


@requires_database
def test_records_stand_aside_not_when_hedge_open(replay_database):
    async def scenario(engine):
        async with engine.begin() as connection:
            bot_id = await _seed_bot(connection, state={"hedge": {
                "status": "open", "symbol": "BTCUSDT", "side": "SHORT",
                "entry_price": "324", "qty": "1", "notional": "324", "margin": "324",
                "opened_ts": (START + DAY * 217).isoformat(),
                "funding_pnl": "0", "funding_last_ms": 0,
            }})
            await _seed_candles(connection, 225)

            assert await bots.decide(connection, bot_id, START + DAY * 225) is False
            assert await _decisions(connection, bot_id) == []

    _with_database(replay_database, scenario)
