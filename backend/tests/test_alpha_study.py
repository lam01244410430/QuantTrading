import math
import random
from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from backend.alpha_study import (
    _forward_returns,
    _statistics,
    _spearman,
    _time_series_spread,
    _cross_section_spread,
    benjamini_hochberg,
    study,
    student_t_p_value,
)
from backend.schemas import StudyRequest


def make_bars(closes, opens=None):
    start = datetime(2024, 1, 1, tzinfo=timezone.utc)
    return [
        {
            "open_ts": start + timedelta(days=index),
            "open": (opens or closes)[index],
            "high": closes[index] + 1,
            "low": closes[index] - 1,
            "close": closes[index],
            "volume": 100 + index,
        }
        for index in range(len(closes))
    ]


def request(symbols=("BTCUSDT",), *, feature="momentum", period=1, horizons=(1,), split=70):
    return StudyRequest.model_validate({
        "symbols": list(symbols),
        "interval": "1d",
        "features": [{"name": feature, "period": period}],
        "horizons": list(horizons),
        "split_pct": split,
    })


def row(report, mode="time_series"):
    return next(item for item in report.rows if item.mode == mode)


def test_forward_target_uses_next_open_then_open_h_bars_later():
    target = _forward_returns(make_bars([1, 2, 3, 4, 5], [100, 102, 110, 115, 125]), 2)
    assert target == pytest.approx([115 / 102 - 1, 125 / 110 - 1, None, None, None])


def test_in_sample_target_ends_before_split_boundary():
    closes = [10 + index * index for index in range(12)]
    result = study({"BTCUSDT": make_bars(closes)}, request(period=1, horizons=(2,), split=70))
    # k=floor(12*.7)=8; target t+3 must be at or before bar 7, so t=0..4.
    # Momentum's first value is null, leaving four in-sample observations.
    assert row(result).in_sample.samples == 4


def test_spearman_uses_average_ranks_for_ties():
    assert _spearman([1, 1, 2], [2, 2, 1]) == pytest.approx(-1)
    assert _spearman([1, 1, 2], [1, 2, 3]) == pytest.approx(math.sqrt(0.75))


def test_single_symbol_time_series_ic_is_plain_spearman():
    closes = [10, 12, 11, 15, 13, 18, 14, 22, 19, 25, 23, 29]
    bars = make_bars(closes)
    result = study({"BTCUSDT": bars}, request(period=1, horizons=(1,), split=70))
    targets = _forward_returns(bars, 1)
    indexes = [index for index in range(6) if targets[index] is not None]
    expected = _spearman(
        [closes[index] / closes[index - 1] - 1 for index in indexes if index > 0],
        [targets[index] for index in indexes if index > 0],
    )
    assert float(row(result).in_sample.ic) == pytest.approx(expected, abs=0.00005)


def test_cross_section_is_absent_with_fewer_than_three_symbols():
    bars = make_bars([10 + index * index for index in range(20)])
    result = study(
        {"BTCUSDT": bars, "ETHUSDT": bars},
        request(("BTCUSDT", "ETHUSDT"), period=1, horizons=(1,)),
    )
    assert all(item.mode != "cross_section" for item in result.rows)


def test_student_t_two_sided_probability_uses_student_distribution():
    assert student_t_p_value(2.0, 10) == pytest.approx(0.07339, abs=1e-4)


def test_non_overlapping_sample_uses_horizon_stride_from_segment_start():
    records = [(index, float(index)) for index in range(5, 12)]
    actual = _statistics(records, horizon=3, segment_start=5)
    selected = [5.0, 8.0, 11.0]
    mean = sum(selected) / 3
    sample_deviation = math.sqrt(sum((value - mean) ** 2 for value in selected) / 2)
    expected = mean / (sample_deviation / math.sqrt(3))
    assert float(actual["t_stat"]) == pytest.approx(expected, abs=0.00005)


def test_constant_records_have_null_t_statistic_and_p_value():
    actual = _statistics([(index, 0.5) for index in range(3)], horizon=1, segment_start=0)

    assert actual["t_stat"] is None
    assert actual["p_value"] is None


def test_benjamini_hochberg_known_example():
    assert benjamini_hochberg([0.01, 0.04, 0.03, 0.5]) == pytest.approx(
        [0.04, 0.053333, 0.053333, 0.5], abs=1e-6,
    )


def test_time_series_spread_uses_in_sample_cutoffs():
    values = {"BTCUSDT": [0, 1, 2, 3, 4, 5]}
    targets = {"BTCUSDT": [-0.1, -0.05, 0, 0.02, 0.1, 0.2]}
    spread = _time_series_spread(values, targets, {"BTCUSDT": (1, 4)}, 0, 6)
    assert spread == pytest.approx(22.5)


def test_cross_section_spread_uses_floor_one_third_buckets():
    values = {
        "BTCUSDT": [1],
        "ETHUSDT": [2],
        "BNBUSDT": [3],
    }
    targets = {
        "BTCUSDT": [-0.1],
        "ETHUSDT": [0],
        "BNBUSDT": [0.2],
    }
    assert _cross_section_spread(values, targets, 0, 1) == pytest.approx(30)


def _straddling_tie_data(order=("BTCUSDT", "ETHUSDT", "BNBUSDT", "SOLUSDT", "XRPUSDT", "ADAUSDT")):
    features = {"BTCUSDT": 1, "ETHUSDT": 2, "BNBUSDT": 2, "SOLUSDT": 2, "XRPUSDT": 4, "ADAUSDT": 5}
    targets = {"BTCUSDT": 0.0, "ETHUSDT": 0.2, "BNBUSDT": 0.4, "SOLUSDT": 0.6, "XRPUSDT": 0.8, "ADAUSDT": 1.0}
    return (
        {symbol: [features[symbol]] for symbol in order},
        {symbol: [targets[symbol]] for symbol in order},
    )


def test_cross_section_spread_fractionally_allocates_straddling_ties():
    values, targets = _straddling_tie_data()

    assert _cross_section_spread(values, targets, 0, 1) == pytest.approx(70)


def test_cross_section_spread_is_independent_of_symbol_order():
    values, targets = _straddling_tie_data()
    order = tuple(reversed(values))
    permuted_values, permuted_targets = _straddling_tie_data(order)

    assert _cross_section_spread(permuted_values, permuted_targets, 0, 1) == pytest.approx(
        _cross_section_spread(values, targets, 0, 1),
    )


def _planted_series(seed=5, count=1500):
    rng = random.Random(seed)
    series = {}
    for symbol_index, symbol in enumerate(("BTCUSDT", "ETHUSDT", "BNBUSDT", "SOLUSDT", "XRPUSDT")):
        closes = [
            math.exp(
                0.0001 * index
                + 0.06 * math.sin(index / 15 + symbol_index * 0.17)
                + 0.01 * math.sin(index / 5 + symbol_index)
            )
            for index in range(count)
        ]
        momentum = [None] * count
        for index in range(20, count):
            momentum[index] = closes[index] / closes[index - 20] - 1
        opens = [closes[0]]
        for index in range(1, count):
            signal_index = index - 2
            signal = momentum[signal_index] if signal_index >= 0 and momentum[signal_index] is not None else 0
            opens.append(opens[-1] * (1 + 0.4 * signal + rng.gauss(0, 0.00015)))
        series[symbol] = make_bars(closes, opens)
    return series


def test_planted_momentum_signal_is_confirmed():
    result = study(_planted_series(), request(
        ("BTCUSDT", "ETHUSDT", "BNBUSDT", "SOLUSDT", "XRPUSDT"),
        period=20, horizons=(1,), split=70,
    ))
    assert any(item.verdict == "confirmed" for item in result.rows)


def test_random_walk_does_not_produce_a_confirmed_row():
    rng = random.Random(42)
    series = {}
    symbols = ("BTCUSDT", "ETHUSDT", "BNBUSDT", "SOLUSDT", "XRPUSDT")
    for symbol in symbols:
        closes, opens = [100.0], [100.0]
        for _ in range(1499):
            closes.append(closes[-1] * math.exp(rng.gauss(0, 0.01)))
            opens.append(opens[-1] * math.exp(rng.gauss(0, 0.01)))
        series[symbol] = make_bars(closes, opens)
    result = study(series, request(symbols, period=20, horizons=(1,), split=70))
    assert all(item.verdict != "confirmed" for item in result.rows)


def test_study_is_deterministic_and_sorted_by_verdict_then_oos_ic():
    bars = make_bars([math.exp(index / 20) * (1 + math.sin(index / 3) / 10) for index in range(100)])
    params = StudyRequest.model_validate({
        "symbols": ["BTCUSDT"],
        "interval": "1d",
        "features": [{"name": "momentum", "period": 2}, {"name": "volatility", "period": 3}],
        "horizons": [1, 3],
        "split_pct": 70,
    })
    first = study({"BTCUSDT": bars}, params)
    second = study({"BTCUSDT": bars}, params)
    assert first.model_dump(mode="json") == second.model_dump(mode="json")
    verdict_order = {"confirmed": 0, "in_sample_only": 1, "none": 2}
    expected = sorted(
        first.rows,
        key=lambda item: (
            verdict_order[item.verdict],
            -(abs(float(item.out_of_sample.ic)) if item.out_of_sample.ic is not None else -1),
        ),
    )
    assert first.rows == expected


@pytest.mark.parametrize(
    "payload",
    [
        {"symbols": ["BTCUSDT", "BTCUSDT"]},
        {"symbols": ["BTCUSDT"] * 11},
        {"horizons": [1, 1]},
        {"horizons": [1, 2, 3, 4, 5]},
        {"features": [{"name": "rsi", "period": 101}]},
        {"features": [{"name": "volatility", "period": 1}]},
        {"interval": "1w"},
        {"features": [{"name": "momentum", "period": 1}], "unexpected": True},
        {"split_pct": 49},
    ],
)
def test_request_validation_rejects_limits_duplicates_periods_and_extra_keys(payload):
    body = {
        "symbols": ["BTCUSDT"],
        "interval": "1d",
        "features": [{"name": "momentum", "period": 1}],
        "horizons": [1],
        **payload,
    }
    with pytest.raises(ValidationError):
        StudyRequest.model_validate(body)


def test_request_validation_enforces_feature_and_date_range_limits():
    with pytest.raises(ValidationError):
        StudyRequest.model_validate({
            "symbols": ["BTCUSDT"],
            "interval": "1d",
            "features": [{"name": "momentum", "period": 1}] * 9,
            "horizons": [1],
        })
    with pytest.raises(ValidationError):
        StudyRequest.model_validate({
            "symbols": ["BTCUSDT"],
            "interval": "1d",
            "features": [{"name": "momentum", "period": 1}],
            "horizons": [1],
            "start_time": 0,
        })
    with pytest.raises(ValidationError, match="at most 10000 bars"):
        StudyRequest.model_validate({
            "symbols": ["BTCUSDT"],
            "interval": "1d",
            "features": [{"name": "momentum", "period": 1}],
            "horizons": [1],
            "start_time": 0,
            "end_time": 10001 * 86400,
        })


def test_request_budget_uses_date_range_bars(monkeypatch):
    monkeypatch.setattr("backend.schemas.STUDY_BUDGET", 1000)
    with pytest.raises(ValidationError, match="calculation budget"):
        StudyRequest.model_validate({
            "symbols": ["BTCUSDT"],
            "interval": "1d",
            "features": [{"name": "momentum", "period": 1}],
            "horizons": [1],
            "start_time": 0,
            "end_time": 2000 * 86400,
        })


def test_request_accepts_exact_maximum_budget():
    features = [
        {"name": name, "period": 1 if name == "momentum" else 2}
        for name in ("momentum", "volatility", "vol_adj_momentum", "ma_gap", "rsi", "range_position", "volume_ratio", "atr_share")
    ]
    body = {
        "symbols": ["BTCUSDT", "ETHUSDT", "BNBUSDT", "SOLUSDT", "XRPUSDT", "DOGEUSDT", "ADAUSDT", "TRXUSDT", "LINKUSDT", "AVAXUSDT"],
        "interval": "1d",
        "features": features,
        "horizons": [1, 5, 20, 100],
        "start_time": 0,
        "end_time": 10000 * 86400,
    }
    assert StudyRequest.model_validate(body)
