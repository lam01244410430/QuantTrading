import math

import pytest

from backend.features import compute


def bars(closes=(10, 11, 12, 11, 13, 14)):
    return [
        {
            "close": close,
            "high": close + 1,
            "low": close - 1,
            "volume": (index + 1) * 10,
        }
        for index, close in enumerate(closes)
    ]


@pytest.mark.parametrize(
    ("name", "period", "expected"),
    [
        ("momentum", 2, 0.2),
        ("volatility", 2, abs(math.log(12 / 11) - math.log(11 / 10)) / math.sqrt(2)),
        (
            "vol_adj_momentum",
            2,
            0.2 / (abs(math.log(12 / 11) - math.log(11 / 10)) / math.sqrt(2)),
        ),
        ("ma_gap", 2, 12 / 11.5 - 1),
        ("rsi", 2, 100.0),
        ("range_position", 2, 2 / 3),
        ("volume_ratio", 2, 2.0),
        ("atr_share", 2, 1 / 6),
    ],
)
def test_feature_values_match_hand_calculation(name, period, expected):
    assert compute(name, period, bars())[2] == pytest.approx(expected)


@pytest.mark.parametrize(
    ("name", "period", "first_defined"),
    [
        ("momentum", 3, 3),
        ("volatility", 3, 3),
        ("vol_adj_momentum", 3, 3),
        ("ma_gap", 3, 2),
        ("rsi", 3, 3),
        ("range_position", 3, 2),
        ("volume_ratio", 3, 3),
        ("atr_share", 3, 3),
    ],
)
def test_feature_warmup_is_null(name, period, first_defined):
    values = compute(name, period, bars())
    assert values[:first_defined] == [None] * first_defined
    assert values[first_defined] is not None


@pytest.mark.parametrize(
    ("name", "period"),
    [
        ("momentum", 3),
        ("volatility", 3),
        ("vol_adj_momentum", 3),
        ("ma_gap", 3),
        ("rsi", 3),
        ("range_position", 3),
        ("volume_ratio", 3),
        ("atr_share", 3),
    ],
)
def test_feature_has_no_lookahead(name, period):
    source = bars(tuple(10 + index for index in range(12)))
    changed = [dict(bar) for bar in source]
    for bar in changed[7:]:
        bar.update(open=9999, high=9999, low=1, close=1, volume=9999)
    assert compute(name, period, source)[6] == compute(name, period, changed)[6]


def test_zero_range_and_zero_volume_mean_are_null():
    flat = [
        {"close": 10, "high": 10, "low": 10, "volume": 0}
        for _ in range(5)
    ]
    assert compute("range_position", 2, flat)[1:] == [None] * 4
    assert compute("volume_ratio", 2, flat)[2:] == [None] * 3
    assert compute("vol_adj_momentum", 2, flat)[2:] == [None] * 3


def test_flat_price_returns_have_exactly_zero_volatility():
    source = bars((100, 110, 90, 90, 90, 90, 90))

    volatility = compute("volatility", 3, source)
    vol_adj_momentum = compute("vol_adj_momentum", 3, source)

    assert volatility[5:] == [0.0, 0.0]
    assert vol_adj_momentum[5:] == [None, None]


def test_volume_ratio_is_null_after_rolling_window_becomes_zero():
    source = bars((10, 11, 12, 13, 14, 15, 16))
    for bar, volume in zip(source, (0.1, 0.2, 0.3, 0, 0, 0, 1)):
        bar["volume"] = volume

    assert compute("volume_ratio", 3, source)[6] is None
