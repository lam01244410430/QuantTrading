from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_DOWN
from time import perf_counter

import pytest
from pydantic import ValidationError

from backend.rotation import rotation_anchor, simulate_rotation, walk_forward_rotation
from backend.schemas import BacktestRequest, RotationReport, RotationRequest, WalkForwardRequest, rotation_parameter_grid
from backend.sizing import atr_share

START = datetime(2024, 1, 1, tzinfo=timezone.utc)
CAPITAL = Decimal("10000")
COSTS = {
    "allocation_pct": Decimal("100"),
    "fee_rate": Decimal("0"),
    "starting_capital": CAPITAL,
    "interval": "1d",
    "slippage_bps": Decimal("0"),
}
SYMBOLS = ["BTCUSDT", "ETHUSDT", "BNBUSDT"]


def test_rotation_report_defaults_missing_decisions_for_older_results():
    report = RotationReport.model_validate({
        "feature": "momentum",
        "period": 20,
        "direction": "high",
        "top_k": 1,
        "absolute_filter": False,
        "regime_sma": None,
        "average_holdings": "1.0000",
        "cash_rebalances": 0,
        "held_rebalances": {"BTCUSDT": 1},
        "last_selection": ["BTCUSDT"],
    })

    assert report.decisions is None


def bars(closes, spread=1):
    rows = []
    for index, close in enumerate(closes):
        opened = closes[max(index - 1, 0)]
        rows.append({
            "open_ts": START + timedelta(days=index),
            "open": Decimal(str(opened)),
            "high": Decimal(str(max(opened, close) + spread)),
            "low": Decimal(str(min(opened, close) - spread)),
            "close": Decimal(str(close)),
            "volume": Decimal("10"),
        })
    return rows


def growing(rate, count=80, start=100):
    values = [float(start)]
    for _ in range(count - 1):
        values.append(round(values[-1] * (1 + rate), 4))
    return values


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


def request(**overrides):
    return RotationRequest(
        symbols=overrides.pop("symbols", SYMBOLS),
        feature=overrides.pop("feature", "momentum"),
        period=overrides.pop("period", 2),
        **overrides,
    )


def simulate(series, rotation=None, **options):
    return simulate_rotation(series, rotation=rotation or request(), **(COSTS | options))


def _close_series(result):
    return [Decimal(point.equity) for point in result.equity_curve]


def _equal_weight_reference(series, anchor, rebalance_bars):
    symbols = list(series)
    positions = {symbol: Decimal("0") for symbol in symbols}
    cash = CAPITAL
    curve = [CAPITAL]
    quantum = Decimal("0.000001")
    for index in range(len(series[symbols[0]]) - 1):
        if index >= anchor and (index - anchor) % rebalance_bars == 0:
            equity = cash + sum(
                (positions[symbol] * series[symbol][index]["close"] for symbol in symbols),
                Decimal("0"),
            )
            target = equity / len(symbols)
            for symbol in symbols:
                value = positions[symbol] * series[symbol][index]["close"]
                if value > target:
                    price = series[symbol][index + 1]["open"]
                    quantity = min(
                        positions[symbol],
                        ((value - target) / price).quantize(quantum, rounding=ROUND_DOWN),
                    )
                    positions[symbol] -= quantity
                    cash += quantity * price
            for symbol in symbols:
                value = positions[symbol] * series[symbol][index]["close"]
                if value < target:
                    price = series[symbol][index + 1]["open"]
                    quantity = ((min(cash, target - value)) / price).quantize(
                        quantum, rounding=ROUND_DOWN,
                    )
                    positions[symbol] += quantity
                    cash -= quantity * price
        next_equity = cash + sum(
            (positions[symbol] * series[symbol][index + 1]["close"] for symbol in symbols),
            Decimal("0"),
        )
        curve.append(next_equity)
    return curve


def test_equal_weight_rotation_matches_an_independent_next_open_reference():
    series = {
        "BTCUSDT": bars(growing(0.012)),
        "ETHUSDT": bars(growing(-0.004, start=80)),
        "BNBUSDT": bars(growing(0.002, start=150)),
    }
    rotation = request(top_k=3, rebalance_bars=5)
    result = simulate(series, rotation)
    reference = _equal_weight_reference(series, anchor=2, rebalance_bars=5)
    assert len(result.equity_curve) == len(reference)
    for actual, expected in zip(_close_series(result), reference, strict=True):
        assert abs(actual - expected) / expected < Decimal("0.000001")


@pytest.mark.parametrize("direction", ["high", "low"])
def test_one_component_composite_matches_a2_momentum_rotation(direction):
    series = {
        "BTCUSDT": bars(growing(0.012, count=80)),
        "ETHUSDT": bars(growing(-0.004, count=80, start=80)),
        "BNBUSDT": bars(growing(0.002, count=80, start=150)),
    }
    plain = request(period=20, direction=direction, top_k=2, rebalance_bars=7)
    composite = request(
        feature="composite",
        period=None,
        composite={
            "components": [{"feature": "momentum", "period": 20, "direction": direction}],
            "weighting": "equal",
        },
        top_k=2,
        rebalance_bars=7,
    )

    expected = simulate(series, plain)
    actual = simulate(series, composite)

    assert [fill.model_dump(mode="json") for fill in actual.fills] == [
        fill.model_dump(mode="json") for fill in expected.fills
    ]
    assert _close_series(actual) == _close_series(expected)


def test_all_opposing_rotation_ic_weights_hold_every_symbol_in_cash():
    closes = {symbol: [100.0] for symbol in SYMBOLS}
    positive = [0.03, 0.02, 0.01]
    negative = [-0.03, -0.02, -0.01]
    for index in range(79):
        changes = positive if index % 2 == 0 else negative
        for symbol, change in zip(SYMBOLS, changes, strict=True):
            closes[symbol].append(closes[symbol][-1] * (1 + change))
    series = {symbol: bars(values) for symbol, values in closes.items()}
    rotation = request(
        feature="composite",
        period=None,
        composite={
            "components": [{"feature": "momentum", "period": 1}],
            "weighting": "ic",
            "ic_horizon": 1,
        },
        top_k=2,
        rebalance_bars=1,
    )
    search = WalkForwardRequest(
        train_bars=50,
        test_bars=10,
        objective="return",
        grid={"top_k": [2], "rebalance_bars": [1]},
    )

    result = walk_forward_rotation(
        series,
        rotation=rotation,
        search=search,
        interval="1d",
        allocation_pct=CAPITAL,
        fee_rate=Decimal("0"),
        starting_capital=CAPITAL,
        slippage_bps=Decimal("0"),
    )

    assert result.composite.weights == ["0"]
    assert all(fold.weights == ["0"] for fold in result.composite.folds)
    assert not result.fills
    assert all(Decimal(point.cash) == CAPITAL for point in result.equity_curve)


def test_top_one_holds_the_dominant_coin_and_opens_with_one_signal_buy():
    series = {
        "BTCUSDT": bars(growing(0.04)),
        "ETHUSDT": bars(growing(0.01)),
        "BNBUSDT": bars(growing(-0.01)),
    }
    result = simulate(series, request(top_k=1, rebalance_bars=5))
    assert [(fill.symbol, fill.side, fill.kind) for fill in result.fills] == [
        ("BTCUSDT", "BUY", "signal"),
    ]
    price = series["BTCUSDT"][3]["open"]
    quantity = Decimal(result.fills[0].units)
    expected = [
        CAPITAL if index < 3 else CAPITAL - quantity * price + quantity * series["BTCUSDT"][index]["close"]
        for index in range(len(series["BTCUSDT"]))
    ]
    for actual, held in zip(_close_series(result), expected, strict=True):
        assert actual == held


def test_slipped_rebalance_trim_does_not_buy_back_the_selected_coin():
    series = {
        "BTCUSDT": bars(growing(0.1, count=12)),
        "ETHUSDT": bars([100] * 12),
    }
    rotation = request(symbols=list(series), top_k=2, rebalance_bars=1)
    result = simulate(series, rotation, slippage_bps=Decimal("100"))
    decision_time = int(series["BTCUSDT"][3]["open_ts"].timestamp())
    fills = [
        fill for fill in result.fills
        if fill.symbol == "BTCUSDT" and fill.signal_time == decision_time
    ]
    assert len(fills) == 1
    assert fills[0].side == "SELL"


def test_mutating_bars_after_a_decision_does_not_change_fills_through_next_open():
    source = {
        symbol: bars(growing(rate, start=start))
        for symbol, rate, start in (
            ("BTCUSDT", 0.02, 100), ("ETHUSDT", 0.01, 80), ("BNBUSDT", -0.005, 120),
        )
    }
    changed = {symbol: [dict(row) for row in rows] for symbol, rows in source.items()}
    boundary = 25
    for rows in changed.values():
        for row in rows[boundary + 1:]:
            row["close"] *= Decimal("2")
            row["high"] *= Decimal("2")
            row["low"] *= Decimal("2")
            row["volume"] *= Decimal("3")
    rotation = request(top_k=1, rebalance_bars=1)
    before = simulate(source, rotation)
    after = simulate(changed, rotation)
    cutoff = int(source["BTCUSDT"][boundary + 1]["open_ts"].timestamp())
    prior = lambda result: [fill.model_dump() for fill in result.fills if fill.fill_time <= cutoff]
    assert prior(before) == prior(after)


def test_tied_values_keep_request_symbol_order_and_low_direction_selects_lowest():
    tied = {symbol: bars([100] * 60) for symbol in SYMBOLS}
    result = simulate(tied, request(top_k=1, rebalance_bars=1))
    assert result.fills[0].symbol == SYMBOLS[0]

    rising = {
        "BTCUSDT": bars(growing(0.04)),
        "ETHUSDT": bars(growing(0.01)),
        "BNBUSDT": bars(growing(-0.03)),
    }
    low = simulate(rising, request(top_k=1, direction="low", rebalance_bars=10))
    assert low.fills[0].symbol == "BNBUSDT"


def test_absolute_filter_can_leave_the_whole_portfolio_in_cash():
    falling = {symbol: bars(growing(-0.02)) for symbol in SYMBOLS}
    result = simulate(
        falling,
        request(top_k=2, absolute_filter=True, rebalance_bars=1),
    )
    assert not result.fills
    assert result.rotation.cash_rebalances > 0
    assert all(Decimal(point.cash) == CAPITAL for point in result.equity_curve)


def test_btc_regime_exit_sells_at_next_open_and_counts_cash_rebalance():
    series = {
        "BTCUSDT": bars([100, 90, 120, 70, 60, 55, 50, 45]),
        "ETHUSDT": bars([100, 101, 103, 104, 105, 106, 107, 108]),
    }
    rotation = request(symbols=["BTCUSDT", "ETHUSDT"], top_k=2, rebalance_bars=1, regime_sma=2)
    result = simulate(series, rotation)
    buys = [fill for fill in result.fills if fill.side == "BUY"]
    closes = [fill for fill in result.fills if fill.side == "SELL"]
    assert buys and all(fill.kind == "signal" for fill in buys)
    assert closes and all(fill.kind == "signal" for fill in closes)
    assert result.rotation.cash_rebalances > 0
    assert result.rotation.last_selection == []


def test_inverse_volatility_weights_and_unfilled_cash_for_fewer_than_k():
    series = {
        "BTCUSDT": bars(growing(0.02, count=50), spread=1),
        "ETHUSDT": bars(growing(0.01, count=50, start=100), spread=2),
        "BNBUSDT": bars(growing(-0.01, count=50), spread=4),
    }
    rotation = request(
        top_k=3, weighting="inverse_volatility", absolute_filter=True, rebalance_bars=50,
    )
    result = simulate(series, rotation)
    initial = [fill for fill in result.fills if fill.kind == "signal" and fill.side == "BUY"]
    assert [fill.symbol for fill in initial] == ["BTCUSDT", "ETHUSDT"]
    btc_inverse = Decimal("1") / atr_share(series["BTCUSDT"][:15])
    eth_inverse = Decimal("1") / atr_share(series["ETHUSDT"][:15])
    expected_btc = CAPITAL * Decimal(2) / 3 * btc_inverse / (btc_inverse + eth_inverse)
    expected_eth = CAPITAL * Decimal(2) / 3 * eth_inverse / (btc_inverse + eth_inverse)
    assert abs(Decimal(initial[0].notional) - expected_btc) < Decimal("0.001")
    assert abs(Decimal(initial[1].notional) - expected_eth) < Decimal("0.001")
    assert result.rotation.average_holdings == "2.0000"
    assert CAPITAL / 4 < Decimal(result.equity_curve[15].cash) < CAPITAL / 2


def test_partial_rebalance_fill_kind_and_signal_open_close_kinds():
    series = {
        "BTCUSDT": bars(growing(0.05, count=80)),
        "ETHUSDT": bars(growing(0.005, count=80)),
        "BNBUSDT": bars(growing(0.001, count=80)),
    }
    result = simulate(series, request(top_k=3, rebalance_bars=1))
    assert any(fill.kind == "signal" and fill.side == "BUY" for fill in result.fills)
    assert any(fill.kind == "rebalance" for fill in result.fills)

    reversal = {
        symbol: bars([100, 105, 110, 115, 120, 118, 115, 110, 105, 100, 95, 90, 85, 80])
        for symbol in SYMBOLS
    }
    closed = simulate(reversal, request(top_k=2, absolute_filter=True, rebalance_bars=1))
    assert any(fill.kind == "signal" and fill.side == "SELL" for fill in closed.fills)


def _walk_request(series, *, grid=None, objective="return"):
    return BacktestRequest(
        symbol="BTCUSDT",
        interval="1d",
        rotation={
            "symbols": list(series),
            "feature": "momentum",
            "period": 2,
            "top_k": 1,
            "rebalance_bars": 1,
        },
        walk_forward={
            "train_bars": 60,
            "test_bars": 20,
            "objective": objective,
            "grid": grid or {"top_k": [1, 2]},
        },
    )


def test_walk_forward_training_is_causal_and_ties_choose_first_grid_point():
    flat = {symbol: bars([100] * 135) for symbol in SYMBOLS}
    request_model = _walk_request(flat, grid={"top_k": [2, 1]})
    result = walk_forward_rotation(
        flat,
        rotation=request_model.rotation,
        search=request_model.walk_forward,
        interval="1d",
        **{key: value for key, value in COSTS.items() if key != "interval"},
    )
    report = result.walk_forward
    assert report.combinations == 2
    assert [fold.params["top_k"] for fold in report.folds] == [1, 1, 1]
    starts = [fold.test_start for fold in report.folds]
    first_test = int((starts[0] - int(START.timestamp())) // 86400)
    expected_rebalances = len(flat["BTCUSDT"]) - first_test - 1
    assert result.rotation.decisions == expected_rebalances
    assert result.portfolio.rebalances == sum(fill.kind == "rebalance" for fill in result.fills)
    assert result.fills[0].signal_time == starts[0]
    assert all(
        following.test_start == previous.test_end + 86400
        for previous, following in zip(report.folds, report.folds[1:], strict=False)
    )

    source = {
        symbol: bars(growing(rate, count=135, start=start))
        for symbol, rate, start in (
            ("BTCUSDT", 0.012, 100), ("ETHUSDT", 0.009, 80), ("BNBUSDT", -0.004, 120),
        )
    }
    baseline = walk_forward_rotation(
        source, rotation=request_model.rotation, search=request_model.walk_forward, interval="1d",
        **{key: value for key, value in COSTS.items() if key != "interval"},
    ).walk_forward.folds
    for fold_index, fold in enumerate(baseline):
        changed = {symbol: [dict(row) for row in rows] for symbol, rows in source.items()}
        train_boundary = int((datetime.fromtimestamp(fold.test_start, timezone.utc) - START).total_seconds() // 86400)
        for rows in changed.values():
            for row in rows[train_boundary:]:
                row["close"] *= Decimal("4")
                row["high"] *= Decimal("4")
                row["low"] *= Decimal("4")
        mutated = walk_forward_rotation(
            changed, rotation=request_model.rotation, search=request_model.walk_forward, interval="1d",
            **{key: value for key, value in COSTS.items() if key != "interval"},
        ).walk_forward.folds
        assert mutated[fold_index].params == fold.params


def test_walk_forward_rejects_periods_without_train_feature_history():
    series = {symbol: bars(growing(0.01, count=80)) for symbol in SYMBOLS}
    rotation = request(period=70)
    search = WalkForwardRequest(
        train_bars=60,
        test_bars=20,
        objective="return",
        grid={"period": [70]},
    )
    with pytest.raises(ValueError, match="insufficient_data"):
        walk_forward_rotation(
            series,
            rotation=rotation,
            search=search,
            interval="1d",
            **{key: value for key, value in COSTS.items() if key != "interval"},
        )


def test_rotation_is_deterministic_and_feature_cache_covers_grid_periods():
    series = {symbol: bars(growing(0.01 * (index + 1))) for index, symbol in enumerate(SYMBOLS)}
    rotation = request()
    assert rotation_anchor(series, rotation) == 2
    request_model = _walk_request(series, grid={"period": [2, 3], "top_k": [1]})
    first = walk_forward_rotation(
        series, rotation=request_model.rotation, search=request_model.walk_forward, interval="1d",
        **{key: value for key, value in COSTS.items() if key != "interval"},
    )
    second = walk_forward_rotation(
        series, rotation=request_model.rotation, search=request_model.walk_forward, interval="1d",
        **{key: value for key, value in COSTS.items() if key != "interval"},
    )
    assert first == second
    assert first.walk_forward.combinations == 2


def test_rotation_walk_forward_sharpe_strings_have_at_most_four_decimals():
    series = {}
    for symbol, rate, phase in (
        ("BTCUSDT", 0.004, 0),
        ("ETHUSDT", 0.003, 2),
        ("BNBUSDT", 0.002, 4),
    ):
        closes = [100.0]
        for index in range(134):
            movement = rate + (((index + phase) % 7) - 3) * 0.0015
            closes.append(closes[-1] * (1 + movement))
        series[symbol] = bars(closes)
    request_model = _walk_request(series)
    result = walk_forward_rotation(
        series,
        rotation=request_model.rotation,
        search=request_model.walk_forward,
        interval="1d",
        **{key: value for key, value in COSTS.items() if key != "interval"},
    )
    assert result.walk_forward.out_of_sample_sharpe is not None
    _assert_sharpe_strings_have_four_decimal_places(result.walk_forward)


def test_rotation_request_validation_and_sorted_walk_forward_grid():
    valid = request()
    assert valid.direction == "high" and valid.top_k == 2 and valid.rebalance_bars == 7
    assert rotation_parameter_grid(valid, {"top_k": [2, 1, 2], "period": [3, 2]}) == [
        {"period": 2, "top_k": 1, "rebalance_bars": 7},
        {"period": 2, "top_k": 2, "rebalance_bars": 7},
        {"period": 3, "top_k": 1, "rebalance_bars": 7},
        {"period": 3, "top_k": 2, "rebalance_bars": 7},
    ]
    for bad in (
        {"symbols": ["BTCUSDT", "BTCUSDT"]},
        {"top_k": 4},
        {"feature": "volatility", "period": 1},
        {"feature": "volatility", "period": 501},
        {"feature": "volatility", "period": 10, "absolute_filter": True},
        {"symbols": ["ETHUSDT", "BNBUSDT"], "regime_sma": 20},
        {"unknown": 1},
    ):
        with pytest.raises(ValidationError):
            request(**bad)

    with pytest.raises(ValidationError):
        BacktestRequest(symbol="BTCUSDT", rotation={**valid.model_dump(), "symbols": ["ETHUSDT", "BTCUSDT"]})
    for forbidden in (
        {"strategy": "momentum"},
        {"params": {}},
        {"portfolio": {"symbols": ["BTCUSDT", "ETHUSDT"]}},
        {"risk_pct": "1"},
        {"symbol": "SYNTH"},
    ):
        with pytest.raises(ValidationError):
            BacktestRequest(symbol=forbidden.pop("symbol", "BTCUSDT"), rotation=valid, **forbidden)
    with pytest.raises(ValidationError, match="coin backtests require a strategy"):
        BacktestRequest(symbol="BTCUSDT")


def test_rotation_allows_explicit_null_fields_and_round_trips():
    req = BacktestRequest(
        symbol="BTCUSDT",
        rotation=request(),
        strategy=None,
        params=None,
        portfolio=None,
        risk_pct=None,
    )
    assert req.rotation is not None
    assert BacktestRequest.model_validate(req.model_dump(mode="json")) == req


def test_rotation_walk_forward_rejects_invalid_grid_and_budget():
    rotation = request()
    with pytest.raises(ValidationError, match="train bars must be at least twice the longest indicator period"):
        BacktestRequest(
            symbol="BTCUSDT",
            rotation=request(period=20),
            walk_forward={
                "train_bars": 50,
                "test_bars": 10,
                "grid": {"period": [26]},
            },
        )
    for grid in (
        {"fast": [2]},
        {"period": [0]},
        {"top_k": [4]},
        {"rebalance_bars": [501]},
        {"period": list(range(1, 26))},
    ):
        with pytest.raises(ValidationError):
            BacktestRequest(
                symbol="BTCUSDT", rotation=rotation,
                walk_forward={"train_bars": 50, "test_bars": 10, "grid": grid},
            )
    with pytest.raises(ValidationError):
        RotationRequest(**{**rotation.model_dump(), "symbols": SYMBOLS * 3 + ["BTCUSDT"]})
    symbols = [
        "BTCUSDT", "ETHUSDT", "BNBUSDT", "SOLUSDT", "XRPUSDT",
        "DOGEUSDT", "ADAUSDT", "TRXUSDT", "LINKUSDT", "AVAXUSDT",
    ]
    with pytest.raises(ValidationError, match="budget"):
        BacktestRequest(
            symbol="BTCUSDT",
            rotation={**rotation.model_dump(), "symbols": symbols},
            start_time=0,
            end_time=1000 * 86400,
            walk_forward={
                "train_bars": 900, "test_bars": 10,
                "grid": {"period": [2, 3], "top_k": list(range(1, 11))},
            },
        )


def test_rotation_composite_ic_walk_forward_largest_budget_benchmark():
    symbols = [
        "BTCUSDT", "ETHUSDT", "BNBUSDT", "SOLUSDT", "XRPUSDT",
        "DOGEUSDT", "ADAUSDT", "TRXUSDT", "LINKUSDT", "AVAXUSDT",
    ]
    series = {}
    for symbol_index, symbol in enumerate(symbols):
        price = 100.0 + symbol_index * 5
        closes = [price]
        for index in range(1, 10_000):
            rate = (((index * 17 + symbol_index * 23) % 101) - 50) * 0.0005
            rate += (symbol_index - 4) * 0.0001
            price *= 1 + rate
            closes.append(price)
        series[symbol] = bars(closes)

    rotation = request(
        symbols=symbols,
        feature="composite",
        period=None,
        composite={
            "components": [
                {"feature": "momentum", "period": 2},
                {"feature": "volatility", "period": 2, "direction": "low"},
                {"feature": "vol_adj_momentum", "period": 2},
                {"feature": "ma_gap", "period": 2},
                {"feature": "rsi", "period": 2},
                {"feature": "range_position", "period": 2},
            ],
            "weighting": "ic",
            "ic_horizon": 5,
        },
        top_k=2,
        rebalance_bars=1,
    )
    search = WalkForwardRequest(
        train_bars=50,
        test_bars=10,
        objective="return",
        grid={"top_k": [1, 2], "rebalance_bars": [1]},
    )
    BacktestRequest(
        symbol=symbols[0],
        interval="1d",
        start_time=int(START.timestamp()),
        end_time=int((START + timedelta(days=10_000)).timestamp()),
        rotation=rotation,
        walk_forward=search,
    )

    started = perf_counter()
    result = walk_forward_rotation(
        series,
        rotation=rotation,
        search=search,
        interval="1d",
        allocation_pct=Decimal("100"),
        fee_rate=Decimal("0"),
        starting_capital=CAPITAL,
        slippage_bps=Decimal("0"),
    )
    elapsed = perf_counter() - started
    print(
        f"rotation composite IC WF: 10 symbols x 10,000 bars, 6 components, "
        f"2 combinations, 995 folds, 995,000 budget units: {elapsed:.3f}s"
    )
    assert result.walk_forward.combinations == 2
    assert elapsed < 20
