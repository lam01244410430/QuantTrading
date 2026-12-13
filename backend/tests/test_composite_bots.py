import asyncio
import random
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from os import environ
from subprocess import run
from sys import executable
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import insert, select
from sqlalchemy.ext.asyncio import create_async_engine

from backend import bots
from backend.composite import (
    _decision, component_features, composite_signal, time_series_component_zscores,
    time_series_scores,
)
from backend.database import admins, backtests, paper_bots
from backend.schemas import CompositeSignalSpec


def _bars():
    generator = random.Random(68024)
    rows = []
    close = 100.0
    start = datetime(2024, 1, 1, tzinfo=timezone.utc)
    for index in range(400):
        opened = close
        close = max(1.0, close * (1 + generator.uniform(-0.025, 0.025)))
        volume = Decimal(str(1 + generator.random() * 100))
        taker = volume * Decimal(str(0.1 + generator.random() * 0.8))
        high = Decimal(str(max(opened, close) * 1.01))
        low = Decimal(str(min(opened, close) * 0.99))
        rows.append({
            "open_ts": start + timedelta(days=index),
            "open": Decimal(str(opened)),
            "high": high,
            "low": low,
            "close": Decimal(str(close)),
            "volume": volume,
            "taker_buy_volume": taker,
        })
    return rows


def _spec():
    return CompositeSignalSpec.model_validate({
        "components": [
            {"feature": "momentum", "period": 12, "direction": "high"},
            {"feature": "volatility", "period": 10, "direction": "low"},
            {"feature": "ma_gap", "period": 14, "direction": "high"},
            {"feature": "taker_buy_ratio", "period": 4, "direction": "high"},
        ],
        "weights": ["0.1", "0.2", "0.3", "0.4"],
        "zscore_bars": 20,
        "entry": "0.1",
        "exit": "-0.1",
    })


def test_composite_signal_prefixes_match_frozen_simulation_decisions():
    bars, spec = _bars(), _spec()
    components = spec.components
    values = component_features({"coin": bars}, components)
    zscores = time_series_component_zscores(values, components, "coin", spec.zscore_bars)
    scores = time_series_scores(zscores, components, [float(weight) for weight in spec.weights])
    expected = []

    def decide_at(index, position_open):
        action = _decision(scores[index], position_open, float(spec.entry), float(spec.exit))
        if action:
            expected.append((index, action))
        return action

    from backend.coin_backtest import simulate_coin

    simulate_coin(
        bars,
        strategy="composite",
        params={},
        allocation_pct=Decimal("100"),
        fee_rate=Decimal("0"),
        starting_capital=Decimal("10000"),
        source_label="test:1d",
        decide_at=decide_at,
    )

    actual = []
    position_open = False
    for index in range(len(bars) - 1):
        action = composite_signal(spec, bars[:index + 1], position_open)
        if action:
            actual.append((index, action))
            position_open = action == "BUY"

    assert sum(action == "BUY" for _, action in expected) >= 3
    assert sum(action == "SELL" for _, action in expected) >= 3
    assert actual == expected


def test_zero_sum_composite_weights_never_buy_and_sell_a_held_position():
    spec = CompositeSignalSpec.model_validate({
        "components": [{"feature": "momentum", "period": 5, "direction": "high"}],
        "weights": ["0"],
        "zscore_bars": 10,
        "entry": "0",
        "exit": "0",
    })
    bars = _bars()[:30]
    assert composite_signal(spec, bars, False) is None
    assert composite_signal(spec, bars, True) == "SELL"


class _Result:
    def __init__(self, rows):
        self.rows = rows

    def mappings(self):
        return self

    def first(self):
        return self.rows[0] if self.rows else None

    def all(self):
        return self.rows

    def __iter__(self):
        return iter(self.rows)


class _FundingDecisionConnection:
    def __init__(self, bot_row, bars, funding_rows):
        self.responses = iter([
            _Result([bot_row]), _Result([]), _Result(bars), _Result([]), _Result(funding_rows),
        ])

    async def execute(self, _statement):
        return next(self.responses)

    async def scalar(self, _statement):
        return None


def test_composite_bot_decision_attaches_only_funding_available_by_bar_close(monkeypatch):
    interval = timedelta(days=1)
    first_open = datetime(2024, 1, 1, tzinfo=timezone.utc)
    second_open = first_open + interval
    close_ms = int((second_open + interval).timestamp() * 1000) - 1
    available = datetime.fromtimestamp((close_ms - 1000) / 1000, timezone.utc)
    future = datetime.fromtimestamp((close_ms + 1) / 1000, timezone.utc)
    funding_rows = [
        SimpleNamespace(funding_time=available, rate=Decimal("0.001")),
        SimpleNamespace(funding_time=future, rate=Decimal("0.002")),
    ]
    spec = CompositeSignalSpec.model_validate({
        "components": [{"feature": "funding_rate", "period": 1, "direction": "high"}],
        "weights": ["1"],
        "zscore_bars": 10,
        "entry": "0",
        "exit": "0",
    })
    bars = [
        {"open_ts": first_open, "close": Decimal("100")},
        {"open_ts": second_open, "close": Decimal("101")},
    ]
    bot_row = {
        "id": uuid4(), "username": "composite-test", "status": "running",
        "strategy": "composite", "venue": "paper",
        "position_qty": Decimal("0"), "symbol": "BTCUSDT", "interval": "1d",
        "params": {"zscore_bars": 10}, "signal_spec": spec.model_dump(mode="json"),
        "last_candle_open_ts": None, "state": {},
    }
    seen = {}

    def signal(_spec, attached, _position_open):
        seen["bars"] = attached
        return None

    monkeypatch.setattr(bots, "composite_signal", signal)
    connection = _FundingDecisionConnection(bot_row, list(reversed(bars)), funding_rows)
    assert not asyncio.run(bots.decide(connection, bot_row["id"], second_open + interval))
    assert seen["bars"][0]["funding"] == []
    assert seen["bars"][1]["funding"] == [
        (close_ms - 1000, Decimal("0.001")),
    ]


@pytest.mark.parametrize("different_signal", ["weights", "zscore_bars"])
@pytest.mark.skipif(not environ.get("QT_TEST_API_URL"), reason="requires Compose TimescaleDB and Redis")
def test_composite_bot_restart_relinks_only_identical_signal(
    replay_database, monkeypatch, different_signal,
):
    username = f"composite_relink_{uuid4().hex}"
    original_id, identical_id, different_id, bot_id = (uuid4() for _ in range(4))
    spec = _spec()
    different_weights = ["0.4", "0.3", "0.2", "0.1"] if different_signal == "weights" else spec.weights
    different_zscore = 21 if different_signal == "zscore_bars" else spec.zscore_bars
    components = [component.model_dump(mode="json") for component in spec.components]
    request = {
        "symbol": "BTCUSDT",
        "interval": "1d",
        "composite": {
            "score": {"components": components},
            "entry": spec.entry,
            "exit": spec.exit,
        },
    }
    now = datetime.now(timezone.utc)

    async def bot_models(_connection, _username, *, bot_id=None):
        return [{"id": bot_id}]

    def research_run(run_id, zscore_bars, weights):
        return {
            "id": run_id,
            "username": username,
            "status": "succeeded",
            "request": request,
            "result": {
                "walk_forward": {"folds": [{"params": {"zscore_bars": zscore_bars}}]},
                "composite": {"weights": weights},
            },
            "created_at": now,
        }

    engine = create_async_engine(replay_database.render_as_string(hide_password=False))
    monkeypatch.setattr(bots, "_bot_models", bot_models)

    async def scenario():
        async with engine.begin() as connection:
            await connection.execute(insert(admins).values(username=username, password_hash="test"))
            await connection.execute(insert(backtests), [
                research_run(original_id, spec.zscore_bars, spec.weights),
                research_run(identical_id, spec.zscore_bars, spec.weights),
                research_run(different_id, different_zscore, different_weights),
            ])
            await connection.execute(insert(paper_bots).values(
                id=bot_id,
                username=username,
                name="Composite relink",
                symbol="BTCUSDT",
                interval="1d",
                strategy="composite",
                params={"zscore_bars": spec.zscore_bars},
                signal_spec=spec.model_dump(mode="json"),
                order_notional_usdt=Decimal("100"),
                status="stopped",
                position_qty=Decimal("0"),
                venue="paper",
                state={},
                research_run_id=original_id,
                created_at=now,
                updated_at=now,
            ))

        started = await bots.set_bot_status(
            engine, username, bot_id, "running", research_run_id=identical_id,
        )
        assert started["id"] == bot_id
        await bots.set_bot_status(engine, username, bot_id, "stopped")

        with pytest.raises(HTTPException) as refused:
            await bots.set_bot_status(
                engine, username, bot_id, "running", research_run_id=different_id,
            )
        assert (refused.value.status_code, refused.value.detail) == (409, "research_mismatch")

        async with engine.connect() as connection:
            linked_id = await connection.scalar(
                select(paper_bots.c.research_run_id).where(paper_bots.c.id == bot_id),
            )
        assert linked_id == identical_id
        await engine.dispose()

    asyncio.run(scenario())


@pytest.mark.skipif(not environ.get("QT_TEST_API_URL"), reason="requires Compose TimescaleDB and Redis")
def test_composite_bot_migration_downgrade_deletes_rows_and_upgrade_restores_column(replay_database):
    username = f"composite_migration_{uuid4().hex}"
    bot_id = uuid4()
    engine = create_async_engine(replay_database.render_as_string(hide_password=False))

    async def insert_bot():
        async with engine.begin() as connection:
            await connection.execute(insert(admins).values(username=username, password_hash="test"))
            await connection.execute(insert(paper_bots).values(
                id=bot_id, username=username, name="Composite migration", symbol="BTCUSDT",
                interval="1d", strategy="composite", params={"zscore_bars": 20},
                signal_spec={"weights": ["1"]}, order_notional_usdt=Decimal("100"),
                status="running", position_qty=Decimal("0"), venue="paper",
            ))

    async def bot_count():
        async with engine.connect() as connection:
            return await connection.scalar(
                select(paper_bots.c.id).where(paper_bots.c.id == bot_id),
            )

    async def signal_spec_column_exists():
        async with engine.connect() as connection:
            await connection.execute(select(paper_bots.c.signal_spec).limit(1))

    env = {
        **environ,
        "QT_DATABASE_URL": replay_database.render_as_string(hide_password=False),
    }

    async def verify_migration_round_trip():
        await insert_bot()
        run([
            executable, "-m", "alembic", "-c", "backend/alembic.ini",
            "downgrade", "0030_non_price_data",
        ], env=env, check=True)
        assert await bot_count() is None
        run([
            executable, "-m", "alembic", "-c", "backend/alembic.ini", "upgrade", "head",
        ], env=env, check=True)
        await signal_spec_column_exists()
        await engine.dispose()

    asyncio.run(verify_migration_round_trip())
