import asyncio
import random
from datetime import datetime, timedelta, timezone
from decimal import Decimal, localcontext
from os import environ
from time import monotonic, sleep
from types import SimpleNamespace
from uuid import UUID

import httpx
import pytest
from pydantic import ValidationError
from sqlalchemy import delete, insert, select

from backend.coin_backtest import simulate_coin
from backend.database import backtests, candles, create_engine
from backend.manifest import verify_manifest
from backend.schemas import BacktestRequest, parameter_grid
from backend.strategies import consensus_exit, consensus_votes, decide, indicators, signal
from backend.walk_forward import _efficiency, fold_starts, research_approval, research_approval_detail, segment_costs, verdict, walk_forward
from quanttrading.engine import ACCOUNTING

STRATEGIES = {
    "sma_cross": {"fast": 3, "slow": 8},
    "rsi_reversion": {"period": 5, "oversold": 40, "overbought": 60},
    "ma_deviation": {"period": 6, "entry_pct": 2, "exit_pct": 0, "stop_pct": 9},
    "breakout": {"period": 6, "exit_period": 3},
    "momentum": {"period": 4, "entry_pct": 2, "exit_pct": 1},
}
COSTS = dict(
    allocation_pct=Decimal("100"), fee_rate=Decimal("0.001"),
    starting_capital=Decimal("10000"), source_label="binance-spot:BTCUSDT:1h",
)


def bars(closes):
    start = datetime(2024, 1, 1, tzinfo=timezone.utc)
    prices = [Decimal(str(close)) for close in closes]
    return [
        {
            "open_ts": start + timedelta(hours=index),
            "open": prices[max(index - 1, 0)],
            "high": max(prices[max(index - 1, 0)], close),
            "low": min(prices[max(index - 1, 0)], close),
            "close": close,
            "volume": Decimal("1"),
        }
        for index, close in enumerate(prices)
    ]


def random_closes(count, seed=7):
    generator = random.Random(seed)
    price, closes = 100.0, []
    for _ in range(count):
        price *= 1 + generator.gauss(0, 0.03)
        closes.append(round(price, 2))
    return closes


def search(strategy="sma_cross", **walk):
    walk = {"train_bars": 60, "test_bars": 20, "grid": {"fast": [2, 3, 5], "slow": [8, 13, 21]}, **walk}
    return BacktestRequest(symbol="BTCUSDT", interval="1h", strategy=strategy, walk_forward=walk)


def run(series, request):
    return walk_forward(
        series, strategy=request.strategy, params=request.params,
        search=request.walk_forward, interval=request.interval, **COSTS,
    )


@pytest.mark.parametrize("strategy", STRATEGIES)
def test_precomputed_indicators_decide_exactly_like_signal(strategy):
    params = STRATEGIES[strategy]
    closes = [Decimal(str(close)) for close in random_closes(120)]
    with localcontext(ACCOUNTING):
        values = indicators(strategy, params, closes)
        actions = set()
        for index in range(len(closes)):
            for position_open in (False, True):
                expected = signal(strategy, params, closes[:index + 1], position_open)
                assert decide(strategy, params, values[index], closes[index], position_open) == expected
                actions.add(expected)
    assert actions == {None, "BUY", "SELL"}


@pytest.mark.parametrize(
    ("strategy", "params"),
    [(name, params) for name in STRATEGIES for params in ({}, STRATEGIES[name])],
)
def test_rolling_bot_window_matches_precomputed_backtest_signals(strategy, params):
    closes = [Decimal(str(close)) for close in random_closes(800, seed=23)]
    with localcontext(ACCOUNTING):
        values = indicators(strategy, params, closes)
        for index in range(500, len(closes)):
            window = closes[index - 499:index + 1]
            for position_open in (False, True):
                expected = signal(strategy, params, window, position_open)
                actual = decide(strategy, params, values[index], closes[index], position_open)
                assert actual == expected, (strategy, index, position_open)


@pytest.mark.parametrize("in_sample", [Decimal("0"), Decimal("-0.1")])
def test_efficiency_requires_positive_in_sample_sharpe(in_sample):
    efficiency = _efficiency(in_sample, Decimal("0.8"))
    report = {"out_of_sample_sharpe": "0.8", "efficiency": efficiency, "profitable_folds": 2, "folds": [{}, {}]}

    assert efficiency is None
    assert verdict(report) == "weak"


def test_start_trades_only_from_that_bar_with_earlier_bars_as_warm_up():
    series = bars(random_closes(80))
    whole = simulate_coin(series, strategy="sma_cross", params=STRATEGIES["sma_cross"], **COSTS)
    late = simulate_coin(series, strategy="sma_cross", params=STRATEGIES["sma_cross"], start=40, **COSTS)
    start_time = int(series[40]["open_ts"].timestamp())
    assert late.summary.bars == 40 and late.equity_curve[0].time == start_time
    assert Decimal(late.equity_curve[0].equity) == Decimal("10000")
    assert late.fills and all(fill.signal_time >= start_time for fill in late.fills)
    # The first entry needs no warm-up of its own: it is the whole run's first cross after `start`.
    crosses = [fill for fill in whole.fills if fill.side == "BUY" and fill.signal_time >= start_time]
    assert late.fills[0].fill_time == crosses[0].fill_time


def test_folds_end_on_the_newest_bar_and_never_overlap_their_test_windows():
    assert fold_starts(79, 60, 20) == []
    assert fold_starts(80, 60, 20) == [0]
    assert fold_starts(135, 60, 20) == [15, 35, 55]
    assert fold_starts(135, 60, 20)[-1] + 60 + 20 == 135


def test_grid_keeps_fixed_parameters_and_drops_invalid_sets():
    grid = parameter_grid("sma_cross", {"fast": 7, "slow": 25}, {"fast": [30, 5, 5], "slow": [25, 10]})
    assert grid == [{"fast": 5, "slow": 10}, {"fast": 5, "slow": 25}]
    assert parameter_grid("rsi_reversion", {"oversold": 20}, {"period": [7]}) == [
        {"period": 7, "oversold": 20, "overbought": 70},
    ]


@pytest.mark.parametrize("walk", [
    {"grid": {"window": [3]}},
    {"grid": {"fast": [50], "slow": [10]}},
    {"grid": {"fast": []}},
    {"grid": {"fast": [2.5]}},
    {"train_bars": 10, "grid": {"fast": [2]}},
    {"train_bars": 500, "test_bars": 10, "grid": {"fast": list(range(2, 22)), "slow": list(range(30, 50))}},
])
def test_request_rejects_bad_or_oversized_searches(walk):
    with pytest.raises(ValidationError):
        search(**walk)
    with pytest.raises(ValidationError):
        BacktestRequest(symbol="SYNTH", walk_forward={"grid": {"fast": [2]}})


def test_request_validates_combined_sets_and_window_limits():
    fixed = {"symbol": "BTCUSDT", "interval": "1h", "strategy": "sma_cross", "params": {"fast": 30}}
    with pytest.raises(ValidationError):
        BacktestRequest(**fixed)
    request = BacktestRequest(**fixed, walk_forward={"grid": {"slow": [40, 60]}})
    assert request.params == {"fast": 30, "slow": 25}
    for walk in (
        {"train_bars": 100, "grid": {"slow": [60]}},
        {"train_bars": 600, "test_bars": 450, "grid": {"slow": [40]}},
        {"grid": {"slow": [20]}},
    ):
        with pytest.raises(ValidationError):
            BacktestRequest(**fixed, walk_forward=walk)
    with pytest.raises(ValidationError):
        BacktestRequest(**{**fixed, "params": {"fast": 30, "period": 5}}, walk_forward={"grid": {"slow": [40]}})


def test_a_test_window_return_stops_at_its_own_last_bar():
    series = bars(random_closes(135))
    result = run(series, search())
    curve = [Decimal(point.equity) for point in result.equity_curve]
    for number, fold in enumerate(result.walk_forward.folds):
        first, last = max(number * 20 - 1, 0), number * 20 + 19
        assert fold.test_end == result.equity_curve[last].time
        assert abs(Decimal(fold.out_of_sample.return_pct) - (curve[last] / curve[first] - 1) * 100) < Decimal("0.0001")


def test_report_is_stitched_from_test_windows_only_and_is_deterministic():
    series = bars(random_closes(135))
    request = search()
    result = run(series, request)
    report = result.walk_forward
    assert result == run(series, request)
    assert report.combinations == 9 and len(report.folds) == 3
    first_test = int(series[75]["open_ts"].timestamp())
    assert result.summary.bars == 60 and result.equity_curve[0].time == first_test
    assert [fold.test_start for fold in report.folds] == [
        int(series[index]["open_ts"].timestamp()) for index in (75, 95, 115)
    ]
    assert report.folds[0].train_start == int(series[15]["open_ts"].timestamp())
    assert all(fill.signal_time >= first_test for fill in result.fills)
    assert sum(fold.out_of_sample.fills for fold in report.folds) == len(result.fills)
    growth = Decimal("1")
    for fold in report.folds:
        growth *= 1 + Decimal(fold.out_of_sample.return_pct) / 100
    assert abs(growth - Decimal(result.summary.final_equity) / 10000) < Decimal("0.0001")
    assert report.profitable_folds == sum(Decimal(fold.out_of_sample.return_pct) > 0 for fold in report.folds)


def test_chosen_parameters_do_not_depend_on_bars_after_their_train_window():
    closes = random_closes(135)
    request = search()
    original = run(bars(closes), request).walk_forward.folds
    for boundary, fold in zip((75, 95, 115), range(3)):
        changed = closes[:boundary] + [close * 3 for close in reversed(closes[boundary:])]
        folds = run(bars(changed), request).walk_forward.folds
        assert [item.params for item in folds[:fold + 1]] == [item.params for item in original[:fold + 1]]
        assert [item.in_sample for item in folds[:fold + 1]] == [item.in_sample for item in original[:fold + 1]]
        assert [item.out_of_sample for item in folds[:fold]] == [item.out_of_sample for item in original[:fold]]


def test_each_fold_picks_the_grid_point_with_the_best_train_objective():
    series = bars(random_closes(135))
    for objective in ("sharpe", "return"):
        request = search(objective=objective)
        report = run(series, request).walk_forward
        for start, fold in zip((15, 35, 55), report.folds):
            scores = {}
            for candidate in parameter_grid("sma_cross", request.params, request.walk_forward.grid):
                metrics = simulate_coin(
                    series[:start + 60], strategy="sma_cross", params=candidate, start=start, **COSTS,
                ).metrics
                value = metrics.sharpe if objective == "sharpe" else metrics.return_pct
                scores[tuple(candidate.values())] = Decimal(value or "0")
            assert scores[tuple(fold.params.values())] == max(scores.values())


def test_verdict_needs_an_out_of_sample_edge_in_most_windows():
    report = {"out_of_sample_sharpe": "0.9", "efficiency": "0.6", "profitable_folds": 2, "folds": [{}, {}, {}]}
    assert verdict(report) == "good"
    assert verdict({**report, "profitable_folds": 1}) == "weak"
    assert verdict({**report, "efficiency": None}) == "weak"
    assert verdict({**report, "out_of_sample_sharpe": "0"}) == "bad"
    assert verdict({**report, "out_of_sample_sharpe": None}) == "bad"


def _approval_run(now, *, fold_count=4, fills=3, sharpe="1", efficiency="0.6", profitable=None,
                  fee_rate="0.001", slippage_bps="5", created_at=None, test_end=None):
    return {
        "request": {"fee_rate": fee_rate, "slippage_bps": slippage_bps},
        "result": {
            "walk_forward": {
                "out_of_sample_sharpe": sharpe, "efficiency": efficiency,
                "profitable_folds": fold_count if profitable is None else profitable,
                "folds": [
                    {"test_end": int((test_end or now).timestamp()), "out_of_sample": {"fills": fills}}
                    for _ in range(fold_count)
                ],
            },
            "robustness": {"trials": 6, "deflated_sharpe": "0.6000"},
        },
        "created_at": created_at or now,
    }


def test_research_approval_requires_good_verdict():
    now = datetime.now(timezone.utc)
    assert research_approval(_approval_run(now, sharpe="0"), now) == "research_not_approved"


def test_research_approval_requires_four_folds():
    now = datetime.now(timezone.utc)
    assert research_approval(_approval_run(now, fold_count=3), now) == "research_too_few_folds"


def test_research_approval_requires_ten_out_of_sample_fills():
    now = datetime.now(timezone.utc)
    assert research_approval(_approval_run(now, fills=2), now) == "research_too_few_trades"


@pytest.mark.parametrize(("fee_rate", "slippage_bps"), [("0.0009", "5"), ("0.001", "4.99")])
def test_research_approval_requires_realistic_costs(fee_rate, slippage_bps):
    now = datetime.now(timezone.utc)
    run = _approval_run(now, fee_rate=fee_rate, slippage_bps=slippage_bps)
    assert research_approval(run, now) == "research_no_costs"


@pytest.mark.parametrize("stale_field", ["created_at", "test_end"])
def test_research_approval_requires_a_recent_run_and_last_fold(stale_field):
    now = datetime.now(timezone.utc)
    changes = {stale_field: now - timedelta(days=31)}
    assert research_approval(_approval_run(now, **changes), now) == "research_stale"


def test_research_approval_accepts_good_recent_costed_run():
    now = datetime.now(timezone.utc)
    run = _approval_run(now)
    assert research_approval(run, now) is None
    run["result"]["history"] = None
    assert research_approval(run, now) is None


def test_research_approval_rejects_a_run_with_missing_candles():
    now = datetime.now(timezone.utc)
    run = _approval_run(now)
    run["result"]["history"] = {"missing_bars": 1}
    assert research_approval(run, now) == "research_data_gap"


@pytest.mark.parametrize("robustness", [
    None, {"trials": 6, "deflated_sharpe": None}, {"deflated_sharpe": "0.6000"},
    {"trials": 0, "deflated_sharpe": "0.6000"}, {"trials": 6, "deflated_sharpe": "NaN"},
])
def test_research_approval_requires_deflated_sharpe_and_trials(robustness):
    now = datetime.now(timezone.utc)
    run = _approval_run(now)
    if robustness is None:
        del run["result"]["robustness"]
    else:
        run["result"]["robustness"] = robustness
    assert research_approval(run, now) == "research_no_deflated_sharpe"


@pytest.mark.parametrize(("probability", "reason"), [
    ("0.3980", "research_deflated_sharpe_low"), ("0.5000", "research_deflated_sharpe_low"),
    ("0.5999", "research_deflated_sharpe_low"), ("0.6000", None),
])
def test_research_approval_uses_the_deflated_sharpe_threshold(probability, reason):
    now = datetime.now(timezone.utc)
    run = _approval_run(now)
    run["result"]["robustness"]["deflated_sharpe"] = probability

    assert research_approval(run, now) == reason
    detail = research_approval_detail(run, now)
    assert detail["approved"] is (reason is None)
    assert detail["reason"] == reason
    checks = detail["checks"]
    assert checks["trials"] == 6
    assert checks["deflated_sharpe"] == probability
    assert checks["min_deflated_sharpe"] == "0.6"
    assert (checks["verdict"], checks["data_gap"], checks["folds"], checks["fills"]) == ("good", False, 4, 12)
    assert checks["costs"]["passed"] and checks["freshness"]["passed"]


def test_research_approval_checks_freshness_before_deflated_sharpe():
    now = datetime.now(timezone.utc)
    run = _approval_run(now, created_at=now - timedelta(days=31))
    del run["result"]["robustness"]

    assert research_approval(run, now) == "research_stale"


def test_consensus_has_no_votes_or_exits_without_enough_closed_bars():
    closes = [Decimal("100")] * 10
    assert consensus_votes(closes) == []
    assert not consensus_exit(["sma_cross", "rsi_reversion", "ma_deviation"], closes)


def test_too_few_bars_is_insufficient_data():
    with pytest.raises(ValueError, match="insufficient_data"):
        run(bars(random_closes(79)), search())


@pytest.mark.skipif(not environ.get("QT_TEST_API_URL"), reason="requires Compose API")
def test_compose_walk_forward_run():
    base = datetime(2000, 1, 1, tzinfo=timezone.utc)
    rows = bars(random_closes(100))
    for index, row in enumerate(rows):
        row.update(exchange="binance", market="spot", symbol="ETHUSDT", timeframe="1h",
                   signal=0, is_closed=True, open_ts=base + timedelta(hours=index))
    stamps = [row["open_ts"] for row in rows]
    original_rows = []
    seeded = False
    client = None
    headers = None
    run_ids = []

    async def with_engine(action):
        engine = create_engine()
        try:
            return await action(engine)
        finally:
            await engine.dispose()

    async def seed(engine):
        nonlocal seeded
        async with engine.begin() as connection:
            original_rows.extend(dict(row) for row in (
                await connection.execute(select(candles).where(
                    candles.c.symbol == "ETHUSDT", candles.c.timeframe == "1h",
                ))
            ).mappings())
            await connection.execute(delete(candles).where(
                candles.c.symbol == "ETHUSDT", candles.c.timeframe == "1h",
            ))
            await connection.execute(insert(candles), rows)
        seeded = True

    async def restore(engine):
        async with engine.begin() as connection:
            await connection.execute(delete(backtests).where(backtests.c.id.in_(run_ids)))
            await connection.execute(delete(candles).where(
                candles.c.symbol == "ETHUSDT", candles.c.timeframe == "1h",
                candles.c.open_ts.in_(stamps),
            ))
            if original_rows:
                await connection.execute(insert(candles), original_rows)

    try:
        asyncio.run(with_engine(seed))
        client = httpx.Client(base_url=environ["QT_TEST_API_URL"] + "/api/v1", timeout=10)
        login = client.post("/auth/login", json={
            "username": environ["QT_ADMIN_USERNAME"], "password": environ["QT_ADMIN_PASSWORD"],
        })
        assert login.status_code == 200
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
        for walk, expected in (
            ({"train_bars": 60, "test_bars": 20, "grid": {"fast": [2, 3], "slow": [8, 13]}}, "succeeded"),
            ({"train_bars": 90, "test_bars": 20, "grid": {"fast": [2]}}, "failed"),
        ):
            response = client.post("/backtests", headers=headers, json={
                "symbol": "ETHUSDT", "interval": "1h", "strategy": "sma_cross", "walk_forward": walk,
            })
            assert response.status_code == 202
            rid = response.json()["id"]
            run_ids.append(UUID(rid))
            deadline = monotonic() + 20
            while True:
                detail = client.get(f"/backtests/{rid}", headers=headers).json()
                if detail["status"] in {"succeeded", "failed"} or monotonic() >= deadline:
                    break
                sleep(0.1)
            assert detail["status"] == expected
            if expected == "succeeded":
                assert detail["request"]["walk_forward"]["train_bars"] == 60
                assert detail["result"]["summary"]["bars"] == 40
                assert len(detail["result"]["walk_forward"]["folds"]) == 2
                assert detail["result"]["walk_forward"]["combinations"] == 4
                assert verify_manifest(
                    detail["result"]["manifest"], config=detail["request"],
                    data_sha256=detail["result"]["summary"]["input_sha256"],
                ) == []
            else:
                assert detail["error"] == "insufficient_data"
        rejected = client.post("/backtests", headers=headers, json={
            "symbol": "ETHUSDT", "interval": "1h", "strategy": "sma_cross",
            "walk_forward": {"grid": {"period": [3]}},
        })
        assert rejected.status_code == 422
    finally:
        try:
            if client is not None and headers is not None:
                client.post("/auth/logout", headers=headers)
        finally:
            try:
                if client is not None:
                    client.close()
            finally:
                if seeded:
                    asyncio.run(with_engine(restore))


def test_sized_train_windows_see_the_bars_before_them(monkeypatch):
    from backend import walk_forward as module
    calls = []

    def spy(rows, **kwargs):
        calls.append((len(rows), kwargs["start"]))
        return simulate_coin(rows, **kwargs)
    monkeypatch.setattr(module, "simulate_coin", spy)
    request = search()
    walk_forward(
        bars(random_closes(135)), strategy=request.strategy, params=request.params,
        search=request.walk_forward, interval=request.interval, risk_pct=Decimal("1"), **COSTS,
    )
    # Folds start at 15, 35, 55: each train run gets 14 earlier bars and trades from its own first bar.
    assert calls[0] == (60 + 14, 14) and (60 + 14, 14) in calls[9:18]


def test_fold_costs_cover_exactly_the_window_fills():
    series = bars(random_closes(135))
    request = search()
    result = walk_forward(
        series, strategy=request.strategy, params=request.params,
        search=request.walk_forward, interval=request.interval, **COSTS, slippage_bps=Decimal("5"),
    )
    folds = result.walk_forward.folds
    assert sum(fold.out_of_sample.fills for fold in folds) == len(result.fills) > 0
    fees = sum(Decimal(fold.out_of_sample.fees) for fold in folds)
    turnover = sum(Decimal(fold.out_of_sample.turnover) for fold in folds)
    assert abs(fees - sum(Decimal(fill.fee) for fill in result.fills)) < Decimal("0.0001")
    assert abs(turnover - sum(Decimal(fill.notional) for fill in result.fills)) < Decimal("0.0001")
    for fold in folds:
        segment = fold.out_of_sample
        assert abs(Decimal(segment.slippage_cost) - Decimal(segment.turnover) * 5 / 10000) < Decimal("0.0001")
        assert segment.funding_pnl is None
        assert fold.in_sample.fees is not None and fold.in_sample.turnover_pct is not None


def test_segment_costs_are_relative_to_the_window_start_equity():
    fill = SimpleNamespace(fee="1", notional="1000")
    costs = segment_costs([fill, fill], Decimal("5000"), Decimal("10"), Decimal("-0.5"))
    values = {key: Decimal(value) for key, value in costs.items()}
    assert values["fees"] == 2 and values["turnover"] == 2000 and values["turnover_pct"] == 40
    assert values["slippage_cost"] == 2 and values["funding_pnl"] == Decimal("-0.5")
    # fees 2 + slippage 2 + funding paid 0.5 = 4.5 on 5000
    assert values["cost_pct"] == Decimal("0.09")
