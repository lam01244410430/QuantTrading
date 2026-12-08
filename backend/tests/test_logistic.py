import asyncio
import math
import random
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from backend import bots, logistic, worker
from backend.composite import rolling_zscores
from backend.features import compute as compute_feature
from backend.schemas import (
    BacktestRequest,
    LogisticFeature,
    LogisticStrategy,
    STUDY_FEATURE_PERIODS,
    WalkForwardRequest,
)


def make_bars(size, returns=None, volumes=None):
    returns = returns or [0.002 * math.sin(index * 0.71) for index in range(size)]
    volumes = volumes or [100 + 25 * math.sin(index * 0.37) for index in range(size)]
    price = 100.0
    start = datetime(2020, 1, 1, tzinfo=timezone.utc)
    bars = []
    for index in range(size):
        open_price = price
        close = open_price * (1 + returns[index])
        bars.append({
            "open_ts": start + timedelta(days=index),
            "open": f"{open_price:.8f}",
            "high": f"{max(open_price, close) * 1.01:.8f}",
            "low": f"{min(open_price, close) * 0.99:.8f}",
            "close": f"{close:.8f}",
            "volume": f"{volumes[index]:.8f}",
        })
        price = close
    return bars


def make_strategy(**overrides):
    values = {
        "features": [{"feature": "momentum", "period": 1}],
        "horizon": 1,
        "l2": "0.1",
        "entry": "0.55",
        "exit": "0.50",
    }
    values.update(overrides)
    return LogisticStrategy.model_validate(values)


def make_search(train=100, test=50, grid=None):
    return WalkForwardRequest.model_validate({
        "train_bars": train,
        "test_bars": test,
        "objective": "return",
        "grid": {"zscore_bars": grid or [10]},
    })


def make_request(**overrides):
    values = {
        "symbol": "BTCUSDT",
        "interval": "1d",
        "logistic": make_strategy(),
        "walk_forward": make_search(train=50, test=10),
    }
    values.update(overrides)
    return BacktestRequest.model_validate(values)


def run_logistic(bars, strategy=None, search=None):
    return logistic.walk_forward_logistic(
        bars,
        logistic=strategy or make_strategy(),
        search=search or make_search(),
        interval="1d",
        allocation_pct=Decimal("100"),
        fee_rate=Decimal("0"),
        starting_capital=Decimal("10000"),
        source_label="test:BTCUSDT:1d",
    )


def test_training_indices_apply_purge_embargo_and_defined_sample_filter():
    horizon = 2
    start, end = 3, 18
    stop = end - 2 * horizon - 1
    x_defined = [False, False, True] + [True] * (len(range(start, end)) - 1)
    labels = [0] * len(x_defined)

    assert logistic.training_indices(x_defined, labels, start, end, horizon) == list(
        range(max(start, 2), stop)
    )
    x_defined[7] = False
    labels[8] = None
    assert logistic.training_indices(x_defined, labels, start, end, horizon) == [
        index for index in range(max(start, 2), stop)
        if x_defined[index] and labels[index] is not None
    ]


def test_fold_model_is_independent_of_embargoed_bars_and_reads_last_label_open():
    bars = make_bars(500, [0.01 if index % 3 else -0.008 for index in range(500)])
    horizon = 5
    train_end = 200
    cutoff = train_end - horizon
    original = run_logistic(
        bars,
        make_strategy(horizon=horizon, l2="0.5"),
        make_search(train=100, test=50),
    )

    later_mutation = [dict(bar) for bar in bars]
    for index in range(cutoff, len(later_mutation)):
        bar = later_mutation[index]
        open_price = float(bar["open"]) * 1.4
        close = float(bar["close"]) * 1.35
        bar.update({
            "open_ts": bar["open_ts"] + timedelta(days=10_000),
            "open": f"{open_price:.8f}",
            "high": f"{max(open_price, close) * 1.05:.8f}",
            "low": f"{min(open_price, close) * 0.95:.8f}",
            "close": f"{close:.8f}",
            "volume": f"{float(bar['volume']) * 9:.8f}",
        })
    changed_later = run_logistic(
        later_mutation,
        make_strategy(horizon=horizon, l2="0.5"),
        make_search(train=100, test=50),
    )
    fold = 2
    assert (
        original.logistic.folds[fold].intercept,
        original.logistic.folds[fold].coefficients,
    ) == (
        changed_later.logistic.folds[fold].intercept,
        changed_later.logistic.folds[fold].coefficients,
    )

    label_mutation = [dict(bar) for bar in bars]
    last_sample = train_end - 2 * horizon - 2
    target_open_index = train_end - horizon - 1
    denominator = float(label_mutation[last_sample + 1]["open"])
    altered_open = denominator * 0.5
    close = float(label_mutation[target_open_index]["close"])
    label_mutation[target_open_index].update({
        "open": f"{altered_open:.8f}",
        "high": f"{max(altered_open, close) * 1.01:.8f}",
        "low": f"{min(altered_open, close) * 0.99:.8f}",
    })
    changed_label = run_logistic(
        label_mutation,
        make_strategy(horizon=horizon, l2="0.5"),
        make_search(train=100, test=50),
    )
    assert original.logistic.folds[fold].coefficients != changed_label.logistic.folds[fold].coefficients


def _python_gradient_descent(X, y, l2):
    width = len(X[0]) + 1
    coefficients = [0.0] * width
    step = 0.1
    for _ in range(100_000):
        gradient = [0.0] * width
        for row, label in zip(X, y, strict=True):
            linear = coefficients[0] + sum(
                coefficients[index + 1] * value for index, value in enumerate(row)
            )
            probability = 1 / (1 + math.exp(-linear))
            gradient[0] += probability - label
            for index, value in enumerate(row, start=1):
                gradient[index] += (probability - label) * value
        gradient = [value / len(y) for value in gradient]
        for index in range(1, width):
            gradient[index] += l2 * coefficients[index]
        update = [step * value for value in gradient]
        coefficients = [value - change for value, change in zip(coefficients, update, strict=True)]
        if max(abs(value) for value in update) < 1e-13:
            break
    return coefficients


def test_newton_fit_has_small_gradient_and_matches_independent_descent():
    X = [
        [-1.4, 0.2], [-0.9, 0.8], [-0.3, -0.4], [0.1, 0.6],
        [0.7, -0.8], [1.0, 0.4], [1.5, -0.2], [0.5, 1.1],
    ]
    y = [0, 0, 0, 0, 1, 1, 1, 1]
    l2 = 0.4
    fitted = logistic.fit_logistic(X, y, l2)
    assert fitted is not None
    intercept, betas = fitted
    gradient = [0.0] * (len(betas) + 1)
    for row, label in zip(X, y, strict=True):
        probability = 1 / (1 + math.exp(-(intercept + sum(
            beta * value for beta, value in zip(betas, row, strict=True)
        ))))
        gradient[0] += probability - label
        for index, value in enumerate(row, start=1):
            gradient[index] += (probability - label) * value
    gradient = [value / len(y) for value in gradient]
    for index, beta in enumerate(betas, start=1):
        gradient[index] += l2 * beta
    assert max(abs(value) for value in gradient) < 1e-9

    reference = _python_gradient_descent(X, y, l2)
    assert max(
        abs(left - right)
        for left, right in zip([intercept, *betas], reference, strict=True)
    ) < 1e-6


def test_regularized_fit_is_finite_and_shrinks_separable_coefficients():
    X = [[-3.0], [-2.0], [-1.0], [1.0], [2.0], [3.0]]
    y = [0, 0, 0, 1, 1, 1]
    fits = [logistic.fit_logistic(X, y, value) for value in (0.0001, 0.01, 1.0)]
    assert all(fit is not None for fit in fits)
    norms = [abs(fit[1][0]) for fit in fits]
    assert all(math.isfinite(value) for fit in fits for value in (fit[0], *fit[1]))
    assert norms[0] > norms[1] > norms[2]
    assert logistic.fit_logistic([[1.0], [2.0]], [0, 1], 0.1) is None
    assert logistic.fit_logistic([[1.0], [2.0], [3.0], [4.0]], [1, 1, 1, 1], 0.1) is None


def test_one_class_fold_has_no_model_and_closes_carried_position(monkeypatch):
    returns = [0.01 if index % 2 else -0.01 for index in range(51)]
    returns.extend([0.01] * (200 - len(returns)))
    bars = make_bars(200, returns)
    original_fit = logistic.fit_logistic

    def controlled_fit(X, y, l2):
        if len(set(y)) < 2:
            return original_fit(X, y, l2)
        return 8.0, [0.0]

    monkeypatch.setattr(logistic, "fit_logistic", controlled_fit)
    strategy = make_strategy(horizon=1, entry="0.55", exit="0.50")
    result = run_logistic(bars, strategy, make_search(train=50, test=50))

    no_model = result.logistic.folds[1]
    assert no_model.intercept is None
    assert no_model.coefficients is None
    assert no_model.test_samples == 0
    assert no_model.test_accuracy is None and no_model.test_log_loss is None
    assert [fill.side for fill in result.fills] == ["BUY", "SELL"]
    assert result.fills[1].signal_time == bars[99]["open_ts"].timestamp()
    assert result.fills[1].fill_time == bars[100]["open_ts"].timestamp()


def test_planted_signal_has_largest_positive_coefficient_and_beats_baseline():
    rng = random.Random(701)
    volumes = [rng.uniform(40, 160) for _ in range(1200)]
    flat = make_bars(1200, [0.0] * 1200, volumes)
    feature_values = compute_feature("volume_ratio", 5, flat)
    score = rolling_zscores(feature_values, 20)
    returns = [0.0] * len(flat)
    for index in range(len(returns) - 1):
        returns[index + 1] = 0.01 if score[index] is not None and score[index] > 0 else -0.01
    bars = make_bars(1200, returns, volumes)
    strategy = make_strategy(
        features=[
            {"feature": "volume_ratio", "period": 5},
            {"feature": "momentum", "period": 2},
        ],
        horizon=1,
        l2="0.1",
        entry="0.55",
        exit="0.50",
    )
    result = run_logistic(bars, strategy, make_search(train=200, test=100))
    coefficients = result.logistic.folds[-1].coefficients
    assert coefficients is not None
    assert abs(float(coefficients[0])) > abs(float(coefficients[1]))
    assert float(coefficients[0]) > 0
    assert float(result.logistic.test_log_loss) < float(result.logistic.baseline_log_loss)
    growth = Decimal(1)
    for fold in result.walk_forward.folds:
        growth *= Decimal(1) + Decimal(fold.out_of_sample.return_pct) / 100
    assert growth > 1


def test_logistic_results_are_deterministic_json():
    bars = make_bars(300)
    first = run_logistic(bars, make_strategy(horizon=1), make_search(train=100, test=50))
    second = run_logistic(bars, make_strategy(horizon=1), make_search(train=100, test=50))
    assert first.model_dump(mode="json") == second.model_dump(mode="json")


def test_logistic_walk_forward_sharpe_strings_have_at_most_four_decimals():
    result = run_logistic(
        make_bars(450),
        make_strategy(horizon=1),
        make_search(train=100, test=50),
    )
    report = result.walk_forward
    values = (
        report.in_sample_sharpe,
        report.out_of_sample_sharpe,
        report.sharpe_variance,
    )
    assert any(value is not None for value in values)
    for value in values:
        if value is not None:
            assert len(value.partition(".")[2]) <= 4


@pytest.mark.parametrize(
    ("feature", "period"),
    [
        (feature, boundary)
        for feature, bounds in STUDY_FEATURE_PERIODS.items()
        for boundary in bounds
    ],
)
def test_logistic_feature_accepts_each_supported_period_boundary(feature, period):
    assert LogisticFeature(feature=feature, period=period).period == period


def test_logistic_strategy_schema_rules_and_explicit_nulls():
    six = [
        {"feature": feature, "period": STUDY_FEATURE_PERIODS[feature][0]}
        for feature in list(STUDY_FEATURE_PERIODS)[:6]
    ]
    assert len(make_strategy(features=six).features) == 6
    assert make_strategy(horizon=1, l2="0.0001", entry="0.50", exit="0.01")
    assert make_strategy(horizon=100, l2="100", entry="0.99", exit="0.99")

    invalid = [
        {"features": []},
        {"features": six + [{"feature": "momentum", "period": 1}]},
        {"features": [
            {"feature": "momentum", "period": 1},
            {"feature": "momentum", "period": 1},
        ]},
        {"features": [{"feature": "momentum", "period": 0}]},
        {"features": [{"feature": "momentum", "period": 501}]},
        {"horizon": 0},
        {"horizon": 101},
        {"l2": "0.0000"},
        {"l2": "100.0001"},
        {"l2": "0.00001"},
        {"entry": "0.49"},
        {"entry": "1.00"},
        {"entry": "-0.50"},
        {"exit": "0.00"},
        {"exit": "1.00"},
        {"exit": "-0.01"},
        {"entry": "0.50", "exit": "0.51"},
        {"unexpected": True},
    ]
    for values in invalid:
        with pytest.raises(ValidationError):
            make_strategy(**values)

    for field in ("features", "horizon", "l2", "entry", "exit"):
        with pytest.raises(ValidationError):
            LogisticStrategy.model_validate({
                "features": [{"feature": "momentum", "period": 1}],
                field: None,
            })
    with pytest.raises(ValidationError):
        LogisticFeature.model_validate({"feature": "momentum", "period": None})


def test_logistic_request_validation_covers_restrictions_grid_train_and_budget():
    with pytest.raises(ValidationError):
        make_request(logistic={
            "features": [{"feature": "momentum", "period": 1}],
            "zscore_bars": 10,
        })
    assert make_search(train=900, test=10, grid=[500]).grid["zscore_bars"] == [500]
    with pytest.raises(ValidationError, match="logistic: train bars must cover"):
        make_request(walk_forward={
            "train_bars": 900, "test_bars": 10, "grid": {"zscore_bars": [500]},
        })
    with pytest.raises(ValidationError, match="logistic: walk-forward is required"):
        BacktestRequest(symbol="BTCUSDT", logistic=make_strategy())
    with pytest.raises(ValidationError, match="logistic: SYNTH does not accept"):
        BacktestRequest(logistic=make_strategy(), walk_forward=make_search(train=50, test=10))

    forbidden = {
        "strategy": "momentum",
        "params": {"period": 5},
        "portfolio": {"symbols": ["BTCUSDT"]},
        "rotation": {"symbols": ["BTCUSDT", "ETHUSDT"], "feature": "momentum", "period": 10},
        "risk_pct": "1",
        "composite": {
            "score": {"components": [{"feature": "momentum", "period": 1}]},
        },
    }
    for key, value in forbidden.items():
        with pytest.raises(ValidationError, match="logistic: cannot be combined"):
            make_request(**{key: value})

    with pytest.raises(ValidationError, match="logistic: walk-forward grid accepts"):
        make_request(walk_forward={
            "train_bars": 50, "test_bars": 10, "grid": {"period": [10]},
        })
    with pytest.raises(ValidationError, match="logistic: zscore_bars grid values"):
        make_request(walk_forward={
            "train_bars": 50, "test_bars": 10, "grid": {"zscore_bars": [9]},
        })
    long_strategy = make_strategy(
        features=[{"feature": "momentum", "period": 50}],
        horizon=30,
    )
    with pytest.raises(ValidationError, match="logistic: train bars must cover"):
        make_request(
            logistic=long_strategy,
            walk_forward={"train_bars": 359, "test_bars": 10, "grid": {"zscore_bars": [100]}},
        )
    assert make_request(
        logistic=long_strategy,
        walk_forward={"train_bars": 360, "test_bars": 10, "grid": {"zscore_bars": [100]}},
    )

    end = 10_000 * 86_400
    base = {
        "symbol": "BTCUSDT",
        "start_time": 0,
        "end_time": end,
        "logistic": make_strategy(horizon=1),
    }
    assert BacktestRequest.model_validate({
        **base,
        "walk_forward": {
            "train_bars": 50, "test_bars": 10, "grid": {"zscore_bars": [10, 11]},
        },
    })
    with pytest.raises(ValidationError, match="125,000 simulation budget"):
        BacktestRequest.model_validate({
            **base,
            "walk_forward": {
                "train_bars": 50, "test_bars": 10, "grid": {"zscore_bars": [10, 11, 12]},
            },
        })

    for field in ("starting_capital", "fee_rate", "allocation_pct"):
        with pytest.raises(ValidationError):
            make_request(**{field: None})


def test_logistic_worker_dispatches_and_bots_refuse_research_link(monkeypatch):
    request = make_request()
    bars = make_bars(60)

    class Engine:
        def connect(self):
            return self

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return None

    finished = []

    async def claim_run(_engine, _run_id):
        return request

    async def load_bars(_connection, _request):
        return bars, None

    async def finish_run(_engine, _run_id, *, result=None, error=None):
        finished.append((result, error))

    monkeypatch.setattr(worker.runs, "claim_run", claim_run)
    monkeypatch.setattr(worker.runs, "finish_run", finish_run)
    monkeypatch.setattr(worker, "load_bars", load_bars)
    monkeypatch.setattr(worker.robustness, "analyse", lambda *args, **kwargs: None)
    asyncio.run(worker.run_backtest({"engine": Engine()}, str(uuid4())))
    assert finished[0][1] is None
    assert finished[0][0]["logistic"]["folds"]

    run = {
        "request": {"logistic": {"features": [{"feature": "momentum", "period": 1}]}},
        "result": {},
        "created_at": datetime.now(timezone.utc),
    }

    class QueryResult:
        def mappings(self):
            return self

        def first(self):
            return run

    class Connection:
        async def execute(self, *_args, **_kwargs):
            return QueryResult()

    with pytest.raises(HTTPException) as error:
        asyncio.run(bots._check_research(
            Connection(), "researcher", {"research_run_id": uuid4()},
        ))
    assert error.value.status_code == 409
    assert error.value.detail == "research_mismatch"


def test_logistic_walk_forward_budget_benchmark_under_eight_seconds():
    rng = random.Random(25025)
    size = 10_000
    bars = make_bars(
        size,
        [0.001 * math.sin(index * 0.07) + 0.0004 * math.cos(index * 0.11) for index in range(size)],
        [100 + rng.random() * 50 for _ in range(size)],
    )
    strategy = make_strategy(
        features=[
            {"feature": feature, "period": 2}
            for feature in (
                "momentum", "rsi", "volatility", "volume_ratio", "range_position", "ma_gap",
            )
        ],
        horizon=5,
        l2="0.1",
    )
    search = make_search(train=50, test=10, grid=[10, 11])
    assert make_request(
        logistic=strategy,
        walk_forward=search,
        start_time=0,
        end_time=size * 86_400,
    )
    started = time.perf_counter()
    result = run_logistic(bars, strategy, search)
    elapsed = time.perf_counter() - started
    print(f"logistic walk-forward benchmark: {elapsed:.3f}s (2 candidates, 99,500 budget units)")
    assert len(result.logistic.folds) == 995
    assert elapsed < 8


def test_logistic_worst_valid_grid_benchmark_under_ten_seconds():
    grid = [round(10 + index * (440 - 10) / 19) for index in range(20)]
    features = [
        {"feature": feature, "period": STUDY_FEATURE_PERIODS[feature][0]}
        for feature in list(STUDY_FEATURE_PERIODS)[:6]
    ]
    strategy = make_strategy(features=features, horizon=1)
    search = make_search(train=892, test=500, grid=grid)
    size = search.train_bars + 7 * search.test_bars
    bars = make_bars(size)
    request = make_request(
        logistic=strategy,
        walk_forward=search,
        start_time=0,
        end_time=size * 86_400,
    )
    assert len(grid) == 20 and grid[0] == 10 and grid[-1] == 440
    assert request

    started = time.perf_counter()
    result = run_logistic(bars, strategy, search)
    elapsed = time.perf_counter() - started
    print(
        f"logistic worst-grid WF: {size} bars, train=892, test=500, 20 candidates "
        f"(10–440), 6 features, 7 folds, 124,880 budget units: {elapsed:.3f}s"
    )
    assert len(result.logistic.folds) == 7
    assert elapsed < 10
