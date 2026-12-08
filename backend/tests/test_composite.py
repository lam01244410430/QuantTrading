from datetime import datetime, timedelta, timezone
from decimal import Decimal
from math import fsum, sqrt
import random
from time import perf_counter
from pydantic import ValidationError
import pytest

from backend import composite as composite_engine
from backend.composite import (
    component_features,
    estimate_cross_section_ics,
    estimate_time_series_ics,
    equal_weights,
    rolling_zscores,
    time_series_component_zscores,
    time_series_scores,
    walk_forward_composite,
    weights_from_ics,
)
from backend.schemas import (
    BacktestRequest, CompositeComponent, CompositeScore, CompositeStrategy, RotationRequest,
    WalkForwardRequest,
)


def components():
    return [
        {"feature": "momentum", "period": 20},
        {"feature": "volatility", "period": 20, "direction": "low"},
    ]


def make_bars(count, returns=None, volumes=None):
    returns = returns or [0.002 * ((index % 9) - 4) for index in range(count)]
    volumes = volumes or [float((index * 17) % 23 + 1) for index in range(count)]
    base = datetime(2020, 1, 1, tzinfo=timezone.utc)
    price = 100.0
    bars = []
    for index in range(count):
        next_price = price * (1 + returns[index])
        bars.append({
            "open_ts": base + timedelta(days=index),
            "open": price,
            "high": max(price, next_price) * 1.001,
            "low": min(price, next_price) * 0.999,
            "close": next_price,
            "volume": volumes[index],
        })
        price = next_price
    return bars


def predictive_bars(count, seed=27):
    generator = random.Random(seed)
    returns = []
    previous = 0.02
    for _ in range(count):
        previous = 0.7 * previous + generator.uniform(-0.004, 0.004)
        returns.append(previous)
    volumes = [generator.randint(10, 1000) for _ in range(count)]
    return make_bars(count, returns, volumes)


def _reference_rolling_zscores(values, window):
    scores = [None] * len(values)
    for index in range(window - 1, len(values)):
        defined = values[index - window + 1:index + 1]
        if any(value is None for value in defined):
            continue
        if all(value == defined[0] for value in defined):
            scores[index] = 0.0
            continue
        mean = fsum(defined) / window
        deviation = sqrt(fsum((value - mean) ** 2 for value in defined) / (window - 1))
        scores[index] = 0.0 if deviation == 0 else (defined[-1] - mean) / deviation
    return scores


def test_rolling_zscores_matches_python_reference_with_gaps_and_constant_runs():
    generator = random.Random(84017)
    values = [generator.uniform(-10, 10) for _ in range(1400)]
    values[100:620] = [7.25] * 520
    for index in (21, 45, 704, 899, 1207):
        values[index] = None

    for window in (10, 37, 500):
        expected = _reference_rolling_zscores(values, window)
        actual = rolling_zscores(values, window)
        assert [value is None for value in actual] == [value is None for value in expected]
        assert [value == 0.0 for value in actual] == [value == 0.0 for value in expected]
        for actual_value, expected_value in zip(actual, expected, strict=True):
            if expected_value is not None and expected_value != 0.0:
                assert abs(actual_value - expected_value) <= 1e-12


def _assert_sharpe_strings_have_four_decimal_places(report):
    values = [
        report.in_sample_sharpe,
        report.out_of_sample_sharpe,
        report.sharpe_variance,
    ]
    values.extend(
        segment.sharpe
        for fold in report.folds
        for segment in (fold.in_sample, fold.out_of_sample)
    )
    for value in values:
        if value is not None:
            assert len(value.partition(".")[2]) <= 4


def single(**overrides):
    return BacktestRequest(
        symbol="BTCUSDT",
        composite={"score": {"components": components()}, **overrides},
    )


def rotation(**overrides):
    values = {
        "symbols": ["BTCUSDT", "ETHUSDT", "BNBUSDT"],
        "feature": "composite",
        "composite": {"components": components()},
    }
    values.update(overrides)
    return RotationRequest(**values)


def test_composite_component_and_score_defaults_and_limits():
    score = CompositeScore.model_validate({"components": components()})
    assert score.weighting == "equal"
    assert score.ic_horizon == 5
    assert score.components[0].direction == "high"

    for bad in (
        {"components": []},
        {"components": components() * 4},
        {"components": [components()[0], components()[0]]},
        {"components": [{"feature": "rsi", "period": 101}]},
        {"components": [{"feature": "momentum", "period": True}]},
        {"components": components(), "weighting": "inverse_volatility"},
        {"components": components(), "ic_horizon": 0},
        {"components": components(), "extra": True},
    ):
        with pytest.raises(ValidationError):
            CompositeScore.model_validate(bad)


def test_composite_strategy_thresholds_and_strict_fields():
    strategy = CompositeStrategy.model_validate({"score": {"components": components()}})
    assert (strategy.zscore_bars, strategy.entry, strategy.exit) == (100, "0.5", "0")
    for bad in (
        {"score": {"components": components()}, "zscore_bars": 9},
        {"score": {"components": components()}, "zscore_bars": 501},
        {"score": {"components": components()}, "entry": ".5"},
        {"score": {"components": components()}, "entry": "0.555"},
        {"score": {"components": components()}, "entry": "3.01"},
        {"score": {"components": components()}, "exit": "-3.01"},
        {"score": {"components": components()}, "entry": "0", "exit": "0.01"},
        {"score": {"components": components()}, "extra": True},
    ):
        with pytest.raises(ValidationError):
            CompositeStrategy.model_validate(bad)


def test_single_coin_composite_request_accepts_null_round_trip():
    request = BacktestRequest(
        symbol="BTCUSDT",
        strategy=None,
        params=None,
        portfolio=None,
        rotation=None,
        risk_pct=None,
        composite={"score": {"components": components()}},
    )
    assert BacktestRequest.model_validate(request.model_dump(mode="json")) == request


def test_single_coin_composite_exclusive_fields_synth_and_ic_rules():
    for key, value in (
        ("strategy", "momentum"),
        ("params", {}),
        ("portfolio", {"symbols": ["BTCUSDT"]}),
        ("rotation", {"symbols": ["BTCUSDT", "ETHUSDT"], "feature": "momentum", "period": 20}),
        ("risk_pct", "1"),
    ):
        with pytest.raises(ValidationError, match="composite"):
            BacktestRequest(
                symbol="BTCUSDT",
                composite={"score": {"components": components()}},
                **{key: value},
            )
    with pytest.raises(ValidationError, match="composite"):
        BacktestRequest(composite={"score": {"components": components()}})
    with pytest.raises(ValidationError, match="IC weighting requires walk-forward"):
        BacktestRequest(
            symbol="BTCUSDT",
            composite={"score": {"components": components(), "weighting": "ic"}},
        )


def test_single_coin_composite_walk_forward_grid_and_train_rules():
    base = {"symbol": "BTCUSDT", "composite": {"score": {"components": components()}}}
    valid = BacktestRequest(
        **base,
        walk_forward={
            "train_bars": 100,
            "test_bars": 10,
            "grid": {"zscore_bars": [20, 10, 20]},
        },
    )
    assert valid.walk_forward.grid == {"zscore_bars": [20, 10, 20]}

    invalid = (
        {"train_bars": 77, "test_bars": 10, "grid": {"zscore_bars": [20]}},
        {"train_bars": 83, "test_bars": 10, "grid": {"zscore_bars": [20]},
         "score": {"components": components(), "weighting": "ic"}},
        {"train_bars": 100, "test_bars": 10, "grid": {"period": [20]}},
        {"train_bars": 100, "test_bars": 10, "grid": {"zscore_bars": [9]}},
        {"train_bars": 700, "test_bars": 10, "grid": {"zscore_bars": list(range(10, 30))}},
    )
    for walk_forward in invalid:
        score = walk_forward.pop("score", {"components": components()})
        with pytest.raises(ValidationError):
            BacktestRequest(
                symbol="BTCUSDT",
                composite={"score": score},
                walk_forward=walk_forward,
            )

    with pytest.raises(ValidationError, match="IC horizon and boundary bars"):
        BacktestRequest(
            symbol="BTCUSDT",
            composite={"score": {"components": components(), "weighting": "ic"}},
            walk_forward={
                "train_bars": 83,
                "test_bars": 10,
                "grid": {"zscore_bars": [20]},
            },
        )


def test_composite_rotation_rules_and_null_round_trip():
    request = BacktestRequest(
        symbol="BTCUSDT",
        rotation={
            "symbols": ["BTCUSDT", "ETHUSDT", "BNBUSDT"],
            "feature": "composite",
            "composite": {"components": components()},
        },
    )
    assert request.rotation.period is None
    assert BacktestRequest.model_validate(request.model_dump(mode="json")) == request

    for bad in (
        {"period": 20},
        {"direction": "low"},
        {"absolute_filter": True},
        {"composite": None},
    ):
        with pytest.raises(ValidationError, match="composite"):
            rotation(**bad)
    with pytest.raises(ValidationError, match="period is required"):
        RotationRequest(symbols=["BTCUSDT", "ETHUSDT"], feature="momentum")
    with pytest.raises(ValidationError, match="score is required"):
        RotationRequest(symbols=["BTCUSDT", "ETHUSDT"], feature="composite")
    with pytest.raises(ValidationError, match="requires the composite feature"):
        RotationRequest(
            symbols=["BTCUSDT", "ETHUSDT"], feature="momentum", period=20,
            composite={"components": components()},
        )


def test_composite_rotation_walk_forward_rules_and_ic_requirements():
    base = {
        "symbol": "BTCUSDT",
        "rotation": {
            "symbols": ["BTCUSDT", "ETHUSDT", "BNBUSDT"],
            "feature": "composite",
            "composite": {"components": components()},
        },
    }
    valid = BacktestRequest(
        **base,
        walk_forward={
            "train_bars": 100,
            "test_bars": 10,
            "grid": {"rebalance_bars": [7], "top_k": [1, 2]},
        },
    )
    assert valid.walk_forward.grid == {"rebalance_bars": [7], "top_k": [1, 2]}
    for grid in ({"period": [20]}, {"zscore_bars": [20]}):
        with pytest.raises(ValidationError):
            BacktestRequest(
                **base,
                walk_forward={"train_bars": 100, "test_bars": 10, "grid": grid},
            )
    with pytest.raises(ValidationError, match="IC weighting requires walk-forward"):
        BacktestRequest(
            symbol="BTCUSDT",
            rotation={
                "symbols": ["BTCUSDT", "ETHUSDT", "BNBUSDT"],
                "feature": "composite",
                "composite": {"components": components(), "weighting": "ic"},
            },
        )
    with pytest.raises(ValidationError, match="at least 3 symbols"):
        BacktestRequest(
            symbol="BTCUSDT",
            rotation={
                "symbols": ["BTCUSDT", "ETHUSDT"],
                "feature": "composite",
                "composite": {"components": components(), "weighting": "ic"},
            },
            walk_forward={"train_bars": 100, "test_bars": 10, "grid": {"top_k": [1]}},
        )
    with pytest.raises(ValidationError, match="IC train bars"):
        BacktestRequest(
            symbol="BTCUSDT",
            rotation={
                "symbols": ["BTCUSDT", "ETHUSDT", "BNBUSDT"],
                "feature": "composite",
                "composite": {
                    "components": components(),
                    "weighting": "ic",
                    "ic_horizon": 50,
                },
            },
            walk_forward={"train_bars": 50, "test_bars": 10, "grid": {"top_k": [1]}},
        )


def test_composite_feature_does_not_expand_a1_feature_literal():
    from backend.schemas import StudyFeatureName

    assert "composite" not in StudyFeatureName.__args__


def test_time_series_score_is_direction_times_independent_sample_zscore():
    bars = make_bars(80)
    component = CompositeComponent(feature="momentum", period=3, direction="low")
    features = component_features({"BTCUSDT": bars}, [component])
    raw = features[("momentum", 3)]["BTCUSDT"]
    window = 10
    zscores = time_series_component_zscores(
        features, [component], "BTCUSDT", window,
    )
    scores = time_series_scores(zscores, [component], [1.0])
    index = 50
    sample = [float(value) for value in raw[index - window + 1:index + 1]]
    mean = fsum(sample) / window
    std = sqrt(fsum((value - mean) ** 2 for value in sample) / (window - 1))
    expected = -(sample[-1] - mean) / std
    assert scores[index] == pytest.approx(expected, abs=1e-15)
    assert rolling_zscores(raw, window)[index] == pytest.approx(-scores[index], abs=1e-15)


def test_ic_weights_ignore_bars_at_or_after_train_end():
    bars = make_bars(180)
    component = CompositeComponent(feature="momentum", period=2, direction="high")

    def weights_for(series):
        values = component_features({"BTCUSDT": series}, [component])
        zscores = time_series_component_zscores(values, [component], "BTCUSDT", 10)
        ics = estimate_time_series_ics(
            series, zscores, [component], start=30, end=100, horizon=5,
        )
        return weights_from_ics(ics)

    original = weights_for(bars)
    changed = [dict(bar) for bar in bars]
    for index in range(100, len(changed)):
        changed[index].update({
            "open": 1000 + index,
            "high": 1100 + index,
            "low": 900 + index,
            "close": 1050 + index,
            "volume": 100000 + index,
        })
    assert weights_for(changed) == original
    changed_at_boundary = [dict(bar) for bar in bars]
    changed_at_boundary[100]["open"] *= 100
    assert weights_for(changed_at_boundary) == original


def test_ic_sign_constraint_and_zero_weights_produce_no_score():
    component_rows = [
        CompositeComponent(feature="momentum", period=2, direction="high"),
        CompositeComponent(feature="volatility", period=3, direction="low"),
    ]
    weights = weights_from_ics([-0.4, -0.1])
    assert weights == [0.0, 0.0]
    assert time_series_scores([[0.1, 0.2], [0.3, 0.4]], component_rows, weights) == [None, None]
    assert weights_from_ics([0.5, -0.1]) == [1.0, 0.0]
    assert weights_from_ics([1e-17]) == [0.0]
    assert weights_from_ics([1e-17, 0.2]) == [0.0, 1.0]
    assert equal_weights(component_rows) == [0.5, 0.5]


def test_planted_predictive_component_wins_ic_and_walk_forward_is_positive_and_deterministic():
    bars = predictive_bars(450)
    composite = CompositeStrategy(
        score={
            "components": [
                {"feature": "momentum", "period": 1},
                {"feature": "volume_ratio", "period": 2},
            ],
            "weighting": "ic",
            "ic_horizon": 1,
        },
        zscore_bars=10,
        entry="0",
        exit="-3",
    )
    search = WalkForwardRequest.model_validate({
        "train_bars": 100,
        "test_bars": 50,
        "objective": "return",
        "grid": {"zscore_bars": [10]},
    })
    options = {
        "composite": composite,
        "search": search,
        "interval": "1d",
        "allocation_pct": "100",
        "fee_rate": "0",
        "starting_capital": "10000",
        "source_label": "test:1d",
    }
    first = walk_forward_composite(bars, **options)
    second = walk_forward_composite(bars, **options)
    assert float(first.composite.weights[0]) > float(first.composite.weights[1])
    assert Decimal(first.summary.net_pnl) > 0
    assert first.model_dump(mode="json") == second.model_dump(mode="json")


def test_composite_walk_forward_sharpe_strings_have_at_most_four_decimals():
    bars = predictive_bars(450)
    composite = CompositeStrategy(
        score={
            "components": [
                {"feature": "momentum", "period": 1},
                {"feature": "volume_ratio", "period": 2},
            ],
            "weighting": "ic",
            "ic_horizon": 1,
        },
        zscore_bars=10,
        entry="0",
        exit="-3",
    )
    search = WalkForwardRequest(
        train_bars=100,
        test_bars=50,
        objective="return",
        grid={"zscore_bars": [10]},
    )
    result = walk_forward_composite(
        bars,
        composite=composite,
        search=search,
        interval="1d",
        allocation_pct=Decimal("100"),
        fee_rate=Decimal("0"),
        starting_capital=Decimal("10000"),
        source_label="test:1d",
    )
    assert result.walk_forward.out_of_sample_sharpe is not None
    _assert_sharpe_strings_have_four_decimal_places(result.walk_forward)


def test_nonpositive_ic_weights_prevent_entries_and_close_on_an_undefined_score():
    from backend.composite import _decision

    bars = predictive_bars(250)
    composite = CompositeStrategy(
        score={
            "components": [{"feature": "momentum", "period": 1, "direction": "low"}],
            "weighting": "ic",
            "ic_horizon": 1,
        },
        zscore_bars=10,
        entry="0",
        exit="-1",
    )
    result = walk_forward_composite(
        bars,
        composite=composite,
        search=WalkForwardRequest(
            train_bars=100,
            test_bars=50,
            objective="return",
            grid={"zscore_bars": [10]},
        ),
        interval="1d",
        allocation_pct="100",
        fee_rate="0",
        starting_capital="10000",
        source_label="test:1d",
    )
    assert result.composite.weights == ["0"]
    assert all(fold.weights == ["0"] and fold.ics[0] is not None for fold in result.composite.folds)
    assert not any(fill.side == "BUY" for fill in result.fills)
    assert _decision(None, True, entry=0, exit=-1) == "SELL"


def test_composite_walk_forward_closes_existing_position_when_weights_drop_to_zero(monkeypatch):
    bars = make_bars(260, returns=[0.001 if index % 2 else 0.002 for index in range(260)])

    def controlled_ics(_bars, _zscores, _components, *, start, **_kwargs):
        return [0.5 if start == 10 else -0.5]

    monkeypatch.setattr(composite_engine, "estimate_time_series_ics", controlled_ics)
    result = walk_forward_composite(
        bars,
        composite=CompositeStrategy(
            score={
                "components": [{"feature": "momentum", "period": 1}],
                "weighting": "ic",
                "ic_horizon": 1,
            },
            zscore_bars=10,
            entry="-0.5",
            exit="-1.5",
        ),
        search=WalkForwardRequest(
            train_bars=100,
            test_bars=50,
            objective="return",
            grid={"zscore_bars": [10]},
        ),
        interval="1d",
        allocation_pct="100",
        fee_rate="0",
        starting_capital="10000",
        source_label="test:1d",
    )

    assert [(fill.side, fill.signal_time, fill.fill_time) for fill in result.fills] == [
        ("BUY", int(bars[110]["open_ts"].timestamp()), int(bars[111]["open_ts"].timestamp())),
        ("SELL", int(bars[159]["open_ts"].timestamp()), int(bars[160]["open_ts"].timestamp())),
    ]
    assert [fold.weights for fold in result.composite.folds] == [["1.0000"], ["0"], ["0"]]


def test_train_fold_without_any_component_ic_pair_fails():
    bars = make_bars(120)
    for bar in bars:
        bar["high"] = bar["close"]
        bar["low"] = bar["close"]
    component = CompositeComponent(feature="range_position", period=2)
    values = component_features({"BTCUSDT": bars}, [component])
    zscores = time_series_component_zscores(values, [component], "BTCUSDT", 10)
    with pytest.raises(ValueError, match="insufficient_data"):
        estimate_time_series_ics(
            bars, zscores, [component], start=0, end=100, horizon=5,
        )


def test_cross_section_ic_weights_reject_a_train_fold_without_three_valid_symbols():
    bars = {"BTCUSDT": make_bars(100)}
    component = CompositeComponent(feature="momentum", period=1)
    values = component_features(bars, [component])
    with pytest.raises(ValueError, match="insufficient_data"):
        estimate_cross_section_ics(
            bars, values, [component], start=0, end=90, horizon=5,
        )


def test_single_coin_composite_walk_forward_uses_125k_budget():
    composite = CompositeStrategy(
        score=CompositeScore(components=[CompositeComponent(feature="momentum", period=2)]),
        zscore_bars=10,
    )
    with pytest.raises(ValidationError, match="125,000 simulation budget"):
        BacktestRequest(
            symbol="BTCUSDT",
            interval="1d",
            start_time=0,
            end_time=864_000_000,
            composite=composite,
            walk_forward=WalkForwardRequest(
                train_bars=50,
                test_bars=10,
                objective="return",
                grid={"zscore_bars": [10, 11, 12]},
            ),
        )


def test_single_coin_composite_ic_walk_forward_largest_budget_benchmark():
    bars = make_bars(10_000)
    composite = CompositeStrategy(
        score=CompositeScore(
            components=[
                CompositeComponent(feature="momentum", period=2),
                CompositeComponent(feature="volatility", period=2, direction="low"),
                CompositeComponent(feature="vol_adj_momentum", period=2),
                CompositeComponent(feature="ma_gap", period=2),
                CompositeComponent(feature="rsi", period=2),
                CompositeComponent(feature="range_position", period=2),
            ],
            weighting="ic",
            ic_horizon=5,
        ),
        zscore_bars=10,
        entry="0",
        exit="0",
    )
    grid = [10, 21]
    search = WalkForwardRequest(
        train_bars=50,
        test_bars=10,
        objective="return",
        grid={"zscore_bars": grid},
    )
    start_time = int(bars[0]["open_ts"].timestamp())
    end_time = int((bars[0]["open_ts"] + timedelta(days=len(bars))).timestamp())
    BacktestRequest(
        symbol="BTCUSDT",
        interval="1d",
        start_time=start_time,
        end_time=end_time,
        composite=composite,
        walk_forward=search,
    )

    started = perf_counter()
    result = walk_forward_composite(
        bars,
        composite=composite,
        search=search,
        interval="1d",
        allocation_pct=Decimal("100"),
        fee_rate=Decimal("0"),
        starting_capital=Decimal("10000"),
        source_label="benchmark:1d",
    )
    elapsed = perf_counter() - started
    print(
        f"single-coin composite WF: 10,000 bars, 6 components, "
        f"{len(grid)} candidates, 995 folds, 99,500 budget units: {elapsed:.3f}s"
    )
    assert result.walk_forward.combinations == len(grid)
    assert elapsed < 10
