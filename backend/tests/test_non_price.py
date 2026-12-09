import asyncio
import hashlib
import json
import math
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from os import environ
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import create_async_engine

from backend import history, market, worker
from backend.candle_store import repair_taker_buy_volume
from backend.database import candles, funding_rates
from backend.features import compute
from backend.manifest import verify_manifest
from backend.schemas import (
    BacktestRequest,
    CompositeComponent,
    LogisticFeature,
    StudyFeature,
    StudyRequest,
)

compose = pytest.mark.skipif(not environ.get("QT_TEST_API_URL"), reason="requires Compose database")
UTC = timezone.utc
HOUR = timedelta(hours=1)
DAY = timedelta(days=1)


def _feature_bar(taker=None, volume=100, *, symbol="BTCUSDT", market_name="spot"):
    return {
        "symbol": symbol,
        "market": market_name,
        "close": Decimal("100"),
        "high": Decimal("101"),
        "low": Decimal("99"),
        "volume": Decimal(str(volume)),
        "taker_buy_volume": None if taker is None else Decimal(str(taker)),
    }


def _funding_bar(close_ms, funding=(), first_ms=None, *, symbol="BTCUSDT", market_name="spot"):
    return {
        "symbol": symbol,
        "market": market_name,
        "close": Decimal("100"),
        "high": Decimal("101"),
        "low": Decimal("99"),
        "volume": Decimal("100"),
        "close_ms": close_ms,
        "funding": list(funding),
        "funding_first_ms": first_ms,
    }


def _ms(value):
    return int(value.timestamp() * 1000)


def _funding_row(timestamp_ms, rate="0.0001"):
    return {
        "symbol": "IGNORED",
        "fundingTime": timestamp_ms,
        "fundingRate": rate,
        "markPrice": "99999",
        "extra": "ignored",
    }


def _candle_row(open_ts, *, symbol="BTCUSDT", interval="1h", taker=None, closed=True, price="100"):
    value = Decimal(price)
    return {
        "exchange": "binance",
        "market": "spot",
        "symbol": symbol,
        "timeframe": interval,
        "open_ts": open_ts,
        "open": value,
        "high": value + 1,
        "low": value - 1,
        "close": value,
        "volume": Decimal("100"),
        "taker_buy_volume": None if taker is None else Decimal(str(taker)),
        "is_closed": closed,
        "signal": 0,
    }


def test_taker_buy_ratio_uses_complete_windows_and_rejects_missing_or_zero_volume():
    source = [
        _feature_bar("2", "4"),
        _feature_bar("4", "8"),
        _feature_bar("0", "4"),
    ]
    assert compute("taker_buy_ratio", 2, source) == [None, 0.5, 1 / 3]

    missing = [dict(bar) for bar in source]
    missing[1]["taker_buy_volume"] = None
    assert compute("taker_buy_ratio", 2, missing) == [None, None, None]

    zero_volume = [_feature_bar("0", "0"), _feature_bar("0", "0")]
    assert compute("taker_buy_ratio", 2, zero_volume) == [None, None]
    assert compute("taker_buy_ratio", 1, [_feature_bar("1", "1", symbol="SYNTH")]) == [None]
    assert compute("taker_buy_ratio", 1, [_feature_bar()]) == [None]


@pytest.mark.parametrize("period", [2, 3])
def test_taker_zero_volume_windows_are_not_distorted_by_float_residue(period):
    volumes = [0.2, 0.7, 0.1, 0.0, 0.0, 0.0]
    old_float_sum = 0.0
    for index, volume in enumerate(volumes):
        old_float_sum += volume
        if index >= period:
            old_float_sum -= volumes[index - period]
    assert volumes[-period:] == [0.0] * period
    assert old_float_sum != 0.0

    bars = [_feature_bar(volume, volume) for volume in volumes]
    assert compute("taker_buy_ratio", period, bars)[-1] is None


def test_funding_rate_means_use_daily_and_intraday_close_windows():
    day_closes = [DAY_MS * index - 1 for index in (1, 2, 3)]
    daily = [
        _funding_bar(day_closes[0], first_ms=day_closes[0]),
        _funding_bar(day_closes[1], [(day_closes[1], 0.0001)], day_closes[0]),
        _funding_bar(day_closes[2], [(day_closes[2], 0.0003)], day_closes[0]),
    ]
    assert compute("funding_rate", 1, daily) == [None, 0.0001, 0.0003]

    step_ms = 15 * 60 * 1000
    closes = [(index + 1) * step_ms - 1 for index in range(34)]
    intraday = [_funding_bar(close_ms, first_ms=closes[0]) for close_ms in closes]
    intraday[1]["funding"] = [(closes[1], 0.0001)]
    intraday[32]["funding"] = [(closes[32], 0.0003)]
    intraday[33]["funding"] = [(closes[33], 0.0005)]
    values = compute("funding_rate", 32, intraday)
    assert values[32] == pytest.approx(0.0002)
    assert values[33] == pytest.approx(0.0004)


DAY_MS = 86_400_000


class FundingConnection:
    def __init__(self, prints):
        self.prints = prints

    async def execute(self, _statement):
        return [
            SimpleNamespace(
                funding_time=datetime.fromtimestamp(timestamp / 1000, UTC),
                rate=Decimal(str(rate)),
            )
            for timestamp, rate in self.prints
        ]


def _attached(open_times, prints):
    return asyncio.run(worker.attach_funding(
        FundingConnection(prints), "BTCUSDT", "15m",
        [{"open_ts": open_time, **_feature_bar("50", "100")} for open_time in open_times],
    ))


def test_funding_attachment_respects_close_boundaries_and_has_no_lookahead():
    start = datetime(2024, 1, 1, tzinfo=UTC)
    step = timedelta(minutes=15)
    opens = [start + index * step for index in range(3)]
    closes = [_ms(open_time) + 15 * 60 * 1000 - 1 for open_time in opens]
    prints = [
        (closes[0], 0.0),
        (closes[1], 0.0001),
        (closes[1] + 1, 0.1),
        (closes[2], 0.0003),
    ]

    attached = _attached(opens, prints)
    assert attached[1]["funding"] == [(closes[1], Decimal("0.0001"))]
    assert attached[2]["funding"] == [
        (closes[1] + 1, Decimal("0.1")),
        (closes[2], Decimal("0.0003")),
    ]
    assert isinstance(attached[1]["funding"][0][1], Decimal)
    values = compute("funding_rate", 1, attached)
    assert values[1] == pytest.approx(0.0001)
    assert values[2] == pytest.approx((0.1 + 0.0003) / 2)

    mutated = [(timestamp, rate + 5) if timestamp > closes[1] else (timestamp, rate) for timestamp, rate in prints]
    deleted = [(timestamp, rate) for timestamp, rate in prints if timestamp <= closes[1]]
    assert compute("funding_rate", 1, _attached(opens, mutated))[:2] == values[:2]
    assert compute("funding_rate", 1, _attached(opens, deleted))[:2] == values[:2]

    no_prints = [_funding_bar(close_ms, first_ms=closes[0]) for close_ms in closes]
    assert compute("funding_rate", 1, no_prints) == [None, None, None]
    assert compute("funding_rate", 1, [_funding_bar(close, first_ms=None) for close in closes]) == [None] * 3
    boundary_without_attachment = [
        {"close_ms": closes[0], "funding_first_ms": closes[0], **_feature_bar()},
        _funding_bar(closes[1], [(closes[1], 0.0001)], closes[0]),
    ]
    assert compute("funding_rate", 1, boundary_without_attachment)[1] == pytest.approx(0.0001)
    early_window = [
        _funding_bar(close, [(close, 0.1)], first_ms=closes[1] + 1)
        for close in closes
    ]
    assert compute("funding_rate", 1, early_window)[1] is None
    assert compute("funding_rate", 1, [_feature_bar() for _ in closes]) == [None] * 3
    assert compute(
        "funding_rate",
        1,
        [_funding_bar(closes[1], [(closes[1], 0.1)], closes[0], symbol="SYNTH", market_name="synthetic")],
    ) == [None]


def test_funding_rate_identical_windows_have_identical_decimal_means():
    closes = [900_000 * (index + 1) - 1 for index in range(6)]
    rates_by_bar = [
        [],
        [],
        [],
        ["0.0001", "0.0003", "0.00007"],
        ["0.0001", "0.0003"],
        ["0.00007"],
    ]
    bars = [
        _funding_bar(
            close_ms,
            [(close_ms, Decimal(rate)) for rate in rates],
            closes[0],
        )
        for close_ms, rates in zip(closes, rates_by_bar, strict=True)
    ]

    values = compute("funding_rate", 2, bars)
    assert values[3] == values[5]

    old_running_sum = 0.0
    old_running_count = 0
    old_means = []
    float_rates_by_bar = [[float(rate) for rate in rates] for rates in rates_by_bar]
    for index, rates in enumerate(float_rates_by_bar):
        if index >= 2:
            outgoing = float_rates_by_bar[index - 2]
            old_running_sum -= math.fsum(outgoing)
            old_running_count -= len(outgoing)
        old_running_sum += math.fsum(rates)
        old_running_count += len(rates)
        if index >= 2 and old_running_count:
            old_means.append(old_running_sum / old_running_count)
    assert old_means[0] != old_means[-1]


def test_non_price_feature_periods_include_both_bounds():
    for feature in ("taker_buy_ratio", "funding_rate"):
        for period in (1, 500):
            StudyFeature.model_validate({"name": feature, "period": period})
            CompositeComponent.model_validate({"feature": feature, "period": period})
            LogisticFeature.model_validate({"feature": feature, "period": period})
            BacktestRequest.model_validate({
                "symbol": "BTCUSDT",
                "interval": "1d",
                "rotation": {
                    "symbols": ["BTCUSDT", "ETHUSDT"],
                    "feature": feature,
                    "period": period,
                },
            })
        for period in (0, 501):
            with pytest.raises(ValidationError):
                StudyFeature.model_validate({"name": feature, "period": period})


@compose
def test_taker_repair_only_updates_null_closed_rows_and_resumes_within_budget(replay_database, monkeypatch):
    async def exercise(dsn):
        engine = create_async_engine(dsn)
        now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
        target = now - 3 * HOUR
        opens = [target + index * HOUR for index in range(3)]
        try:
            async with engine.begin() as connection:
                special = [
                    _candle_row(opens[0], taker=None),
                    _candle_row(opens[1], taker="25"),
                    _candle_row(opens[2], taker=None, closed=False),
                ]
                await connection.execute(insert(candles), special)
                updates = [{**row, "taker_buy_volume": Decimal("50")} for row in special]
                before = await connection.execute(
                    select(candles).where(candles.c.open_ts.in_(opens)).order_by(candles.c.open_ts)
                )
                old_values = [tuple(row._mapping[name] for name in ("open", "high", "low", "close", "volume")) for row in before]
                assert await repair_taker_buy_volume(connection, updates) == 1
                assert await repair_taker_buy_volume(connection, updates) == 0
                after = await connection.execute(
                    select(candles).where(candles.c.open_ts.in_(opens)).order_by(candles.c.open_ts)
                )
                rows = list(after)
                assert [row.taker_buy_volume for row in rows] == [Decimal("50"), Decimal("25"), None]
                assert [
                    tuple(row._mapping[name] for name in ("open", "high", "low", "close", "volume"))
                    for row in rows
                ] == old_values

            async with engine.begin() as connection:
                await connection.execute(
                    insert(candles),
                    [_candle_row(open_time, symbol="ETHUSDT") for open_time in opens],
                )
            monkeypatch.setattr(market, "SYMBOLS", ("ETHUSDT",))
            monkeypatch.setattr(history, "TARGET_DAYS", {"1h": 3 / 24})
            calls = []
            funding_calls = []
            by_open = {
                _ms(open_time): [
                    _ms(open_time), "100", "101", "99", "100", "100",
                    _ms(open_time) + 3_599_999, "0", "ignored",
                    "50" if index < 2 else None,
                ]
                for index, open_time in enumerate(opens)
            }

            def handle(request):
                if request.url.path.endswith("/fundingRate"):
                    funding_calls.append(request)
                    return httpx.Response(200, json=[])
                params = request.url.params
                start_ms = int(params["startTime"])
                calls.append(start_ms)
                row = by_open[start_ms]
                return httpx.Response(200, json=[row[:9] if row[9] is None else row])

            done = set()
            async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
                for expected_open in opens:
                    assert await history.backfill(engine, client, done, pages=1, now=now) == 1
                    assert calls[-1] == _ms(expected_open)
                    assert not funding_calls
                assert ("ETHUSDT", "1h", "taker") in done
                done.add(("ETHUSDT", "funding"))
                assert await history.backfill(engine, client, done, pages=1, now=now) == 0
                assert calls == [_ms(open_time) for open_time in opens]

            async with engine.connect() as connection:
                stored = list(await connection.execute(
                    select(candles.c.taker_buy_volume)
                    .where(candles.c.symbol == "ETHUSDT", candles.c.timeframe == "1h")
                    .order_by(candles.c.open_ts)
                ))
            assert [row[0] for row in stored] == [Decimal("50"), Decimal("50"), None]
        finally:
            await engine.dispose()

    asyncio.run(exercise(replay_database))


@compose
def test_funding_backfill_start_resume_idempotence_gaps_and_errors(replay_database, monkeypatch, caplog):
    async def exercise(dsn):
        engine = create_async_engine(dsn)
        try:
            start_ms = _ms(history.FUNDING_START)
            base_page = [
                _funding_row(start_ms, "0.001"),
                _funding_row(start_ms + 8 * 60 * 60 * 1000, "-0.001"),
                {"fundingTime": "invalid", "fundingRate": "0.5"},
                _funding_row(start_ms + 9 * 60 * 60 * 1000, "NaN"),
            ]
            monkeypatch.setattr(market, "SYMBOLS", ("BTCUSDT",))
            calls = []
            urls = []

            def repeated_page(request):
                calls.append(dict(request.url.params))
                urls.append((request.url.host, request.url.path))
                return httpx.Response(200, json=base_page)

            done = set()
            async with httpx.AsyncClient(transport=httpx.MockTransport(repeated_page)) as client:
                assert await history.backfill_funding(engine, client, done, pages=10) == 1
                assert calls == [{"symbol": "BTCUSDT", "startTime": str(start_ms), "limit": "1000"}]
                assert urls[0] == ("fapi.binance.com", "/fapi/v1/fundingRate")
                assert await history.backfill_funding(engine, client, done, pages=10) == 1
                assert calls[1]["startTime"] == str(start_ms + 8 * 60 * 60 * 1000 + 1)
            async with engine.connect() as connection:
                stored = list(await connection.execute(
                    select(funding_rates).where(funding_rates.c.symbol == "BTCUSDT")
                    .order_by(funding_rates.c.funding_time)
                ))
            assert len(stored) == 2
            assert [row.rate for row in stored] == [Decimal("0.001"), Decimal("-0.001")]

            last_ms = _ms(stored[-1].funding_time)
            async with engine.begin() as connection:
                await connection.execute(insert(funding_rates).values({
                    "symbol": "ETHUSDT",
                    "funding_time": datetime.fromtimestamp(start_ms / 1000, UTC),
                    "rate": Decimal("0.0002"),
                }))
            resumed = []

            def resume_page(request):
                resumed.append(dict(request.url.params))
                return httpx.Response(200, json=[_funding_row(last_ms + 8 * 60 * 60 * 1000, "0.0003")])

            monkeypatch.setattr(market, "SYMBOLS", ("ETHUSDT",))
            async with httpx.AsyncClient(transport=httpx.MockTransport(resume_page)) as client:
                assert await history.backfill_funding(engine, client, set(), pages=10) == 1
            assert resumed[0]["startTime"] == str(start_ms + 1)
            assert len(resumed) == 1

            gap_before = history.FUNDING_START + timedelta(days=100)
            gap_after = gap_before + timedelta(hours=12)
            async with engine.begin() as connection:
                await connection.execute(insert(funding_rates), [
                    {"symbol": "BNBUSDT", "funding_time": gap_before, "rate": Decimal("0.0001")},
                    {"symbol": "BNBUSDT", "funding_time": gap_after, "rate": Decimal("0.0002")},
                ])
            gap_calls = []

            def empty_gap(request):
                gap_calls.append(dict(request.url.params))
                return httpx.Response(200, json=[])

            monkeypatch.setattr(market, "SYMBOLS", ("BNBUSDT",))
            done = set()
            async with httpx.AsyncClient(transport=httpx.MockTransport(empty_gap)) as client:
                assert await history.backfill_funding(engine, client, done, pages=1) == 1
                assert ("BNBUSDT", "funding", gap_before) in done
                assert await history.backfill_funding(engine, client, done, pages=1) == 1
            assert gap_calls[0]["startTime"] == str(_ms(gap_before) + 1)
            assert gap_calls[0]["endTime"] == str(_ms(gap_after) - 1)
            assert sum("endTime" in call for call in gap_calls) == 1

            monkeypatch.setattr(market, "SYMBOLS", ("XRPUSDT",))
            no_perp_done = set()
            async with httpx.AsyncClient(transport=httpx.MockTransport(
                lambda _request: httpx.Response(400, json={"code": -1121, "msg": "Invalid symbol"}),
            )) as client:
                assert await history.backfill_funding(engine, client, no_perp_done, pages=1) == 1
            assert ("XRPUSDT", "funding") in no_perp_done

            monkeypatch.setattr(market, "SYMBOLS", ("SOLUSDT",))
            empty_done = set()
            async with httpx.AsyncClient(transport=httpx.MockTransport(
                lambda _request: httpx.Response(200, json=[]),
            )) as client:
                assert await history.backfill_funding(engine, client, empty_done, pages=1) == 1
            assert ("SOLUSDT", "funding") in empty_done

            monkeypatch.setattr(market, "SYMBOLS", ("ADAUSDT",))
            error_done = set()
            async with httpx.AsyncClient(transport=httpx.MockTransport(
                lambda _request: httpx.Response(500),
            )) as client:
                assert await history.backfill_funding(engine, client, error_done, pages=1) == 1
            assert ("ADAUSDT", "funding") not in error_done
            assert "Funding backfill failed symbol=ADAUSDT" in caplog.text
        finally:
            await engine.dispose()

    asyncio.run(exercise(replay_database))


def _research_rows(symbol, start, count):
    rows, prints = [], []
    previous = 100.0
    offset = 0.7 if symbol == "ETHUSDT" else 0.0
    for index in range(count):
        opened = start + index * DAY
        close = previous * (1 + 0.003 * math.sin(index * 0.37 + offset) + 0.0005 * math.cos(index * 0.11))
        rows.append({
            **_candle_row(
                opened,
                symbol=symbol,
                interval="1d",
                taker=Decimal("20") + Decimal(index % 5) * Decimal("10"),
                price=str(close),
            ),
            "open": Decimal(str(previous)),
            "high": Decimal(str(max(previous, close) * 1.01)),
            "low": Decimal(str(min(previous, close) * 0.99)),
        })
        prints.append({
            "symbol": symbol,
            "funding_time": opened + DAY - timedelta(milliseconds=1),
            "rate": Decimal(str((index % 7 - 3) * 0.0001)),
        })
        previous = close
    return rows, prints


@compose
def test_research_workers_attach_funding_and_run_non_price_features(replay_database, monkeypatch):
    async def exercise(dsn):
        engine = create_async_engine(dsn)
        start = datetime(2023, 1, 1, tzinfo=UTC)
        try:
            candles_to_insert, prints_to_insert = [], []
            for symbol in ("BTCUSDT", "ETHUSDT"):
                rows, prints = _research_rows(symbol, start, 220)
                candles_to_insert.extend(rows)
                prints_to_insert.extend(prints)
            async with engine.begin() as connection:
                await connection.execute(insert(candles), candles_to_insert)
                await connection.execute(insert(funding_rates), prints_to_insert)

            study_request = StudyRequest.model_validate({
                "symbols": ["BTCUSDT"],
                "interval": "1d",
                "features": [
                    {"name": "taker_buy_ratio", "period": 1},
                    {"name": "funding_rate", "period": 1},
                ],
                "horizons": [1],
            })
            study_finished = []

            async def claim_study(_engine, _study_id):
                return study_request

            async def finish_study(_engine, _study_id, *, result=None, error=None):
                study_finished.append((result, error))

            monkeypatch.setattr(worker.studies, "claim_study", claim_study)
            monkeypatch.setattr(worker.studies, "finish_study", finish_study)
            attached_symbols = []
            original_attach = worker.attach_funding

            async def track_attach(connection, symbol, interval, rows):
                attached = await original_attach(connection, symbol, interval, rows)
                assert all("funding" in row for row in attached)
                attached_symbols.append(symbol)
                return attached

            monkeypatch.setattr(worker, "attach_funding", track_attach)
            study_id = str(uuid4())
            await worker.run_study({"engine": engine}, study_id)
            assert study_finished[0][1] is None
            assert {
                row["feature"] for row in study_finished[0][0]["rows"]
            } == {"taker_buy_ratio", "funding_rate"}
            assert attached_symbols == ["BTCUSDT"]

            async def run_request(request):
                finished = []

                async def claim_run(_engine, _run_id):
                    return request

                async def finish_run(_engine, _run_id, *, result=None, error=None):
                    finished.append((result, error))

                monkeypatch.setattr(worker.runs, "claim_run", claim_run)
                monkeypatch.setattr(worker.runs, "finish_run", finish_run)
                await worker.run_backtest({"engine": engine}, str(uuid4()))
                return finished[0]

            monkeypatch.setattr(worker.robustness, "analyse", lambda *args, **kwargs: None)
            composite_result, composite_error = await run_request(BacktestRequest.model_validate({
                "symbol": "BTCUSDT",
                "interval": "1d",
                "composite": {
                    "score": {
                        "components": [{"feature": "funding_rate", "period": 1}],
                    },
                    "zscore_bars": 10,
                },
                "walk_forward": {
                    "train_bars": 100,
                    "test_bars": 30,
                    "objective": "return",
                    "grid": {"zscore_bars": [10]},
                },
            }))
            assert composite_error is None and composite_result["composite"]["folds"]

            logistic_result, logistic_error = await run_request(BacktestRequest.model_validate({
                "symbol": "BTCUSDT",
                "interval": "1d",
                "logistic": {
                    "features": [{"feature": "funding_rate", "period": 1}],
                    "horizon": 1,
                },
                "walk_forward": {
                    "train_bars": 100,
                    "test_bars": 30,
                    "objective": "return",
                    "grid": {"zscore_bars": [10]},
                },
            }))
            assert logistic_error is None and logistic_result["logistic"]["folds"]

            rotation_result, rotation_error = await run_request(BacktestRequest.model_validate({
                "symbol": "BTCUSDT",
                "interval": "1d",
                "rotation": {
                    "symbols": ["BTCUSDT", "ETHUSDT"],
                    "feature": "funding_rate",
                    "period": 1,
                    "top_k": 1,
                    "rebalance_bars": 7,
                },
            }))
            assert rotation_error is None and rotation_result["rotation"]["feature"] == "funding_rate"
            assert attached_symbols == ["BTCUSDT", "BTCUSDT", "BTCUSDT", "BTCUSDT", "ETHUSDT"]
        finally:
            await engine.dispose()

    asyncio.run(exercise(replay_database))


def test_plain_sma_worker_output_matches_pre_a5_bytes(monkeypatch):
    start = datetime(2024, 1, 1, tzinfo=UTC)
    price = 100.0
    bars = []
    for index in range(120):
        opened = price
        close = opened * (1 + 0.004 * math.sin(index * 0.31) + 0.0015)
        bars.append({
            "exchange": "binance",
            "market": "spot",
            "symbol": "BTCUSDT",
            "timeframe": "1d",
            "open_ts": start + timedelta(days=index),
            "open": Decimal(str(opened)),
            "high": Decimal(str(max(opened, close) * 1.01)),
            "low": Decimal(str(min(opened, close) * 0.99)),
            "close": Decimal(str(close)),
            "volume": Decimal("100"),
            "is_closed": True,
            "signal": 0,
        })
        price = close
    request = BacktestRequest.model_validate({
        "symbol": "BTCUSDT",
        "interval": "1d",
        "strategy": "sma_cross",
        "params": {"fast": 3, "slow": 8},
        "starting_capital": "10000.00",
        "fee_rate": "0.001",
    })

    class Engine:
        class Connection:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *_):
                return None

        def connect(self):
            return self.Connection()

    finished = []

    async def claim_run(_engine, _run_id):
        return request

    async def finish_run(_engine, _run_id, *, result=None, error=None):
        finished.append((result, error))

    async def load_bars(_connection, _request):
        return bars, worker.coverage_of(bars, "1d")

    async def unexpected_funding(*_args, **_kwargs):
        raise AssertionError("plain backtests must not attach funding")

    monkeypatch.setattr(worker.runs, "claim_run", claim_run)
    monkeypatch.setattr(worker.runs, "finish_run", finish_run)
    monkeypatch.setattr(worker, "load_bars", load_bars)
    monkeypatch.setattr(worker, "attach_funding", unexpected_funding)
    asyncio.run(worker.run_backtest({"engine": Engine()}, str(uuid4())))

    result, error = finished[0]
    assert error is None
    assert verify_manifest(
        result.pop("manifest"), config=request.model_dump(mode="json"), data_sha256=result["summary"]["input_sha256"],
    ) == []
    assert result.pop("research_lab") is None
    encoded = json.dumps(result, sort_keys=True, separators=(",", ":")).encode()
    assert hashlib.sha256(encoded).hexdigest() == "f3f0c6357589bc9ce73fd199b9b6490da742fbcdc900b3ea2a0bcca2603a3690"
