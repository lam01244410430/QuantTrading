"""Step 1c factor fixtures: F14 dollar_turnover_median + F15 btc_lag_response.

Registered in docs/research-quant-upgrade-step1c-registration.md, section 3:
both features are new in backend/features.py, F15 is computed through the
shared cross-section path (features.compute_cross_section, also used by
composite.component_features for panel and rotation), and the fixtures must
prove no look-ahead, BTC timestamp misalignment handling, missing input,
degenerate rank, the two-component intersection, and that genuine zero
volume is a valid F14 input.
"""

import math
from datetime import datetime, timedelta, timezone

import pytest

from backend.composite import component_features, cross_section_component_zscores
from backend.features import compute, compute_cross_section
from backend.schemas import CompositeComponent

START = datetime(2021, 1, 1, tzinfo=timezone.utc)


def make_bars(closes, volumes=None):
    return [
        {
            "open_ts": START + timedelta(days=index),
            "open": close,
            "high": close + 1,
            "low": close - 1,
            "close": close,
            "volume": 10 if volumes is None else volumes[index],
        }
        for index, close in enumerate(closes)
    ]


def closes_from_returns(start, returns):
    closes = [start]
    for value in returns:
        closes.append(closes[-1] * math.exp(value))
    return closes


def btc_alt_series(bars_count=70):
    """BTC returns vary; ALT returns are exactly 0.4*r_BTC[j] + 0.3*r_BTC[j-1]."""
    btc_returns = [0.01 * math.sin(index) + 0.005 * math.cos(index * 0.7) for index in range(1, bars_count)]
    alt_returns = [0.0] * bars_count
    for j in range(1, bars_count):
        lagged = btc_returns[j - 2] if j >= 2 else 0.0
        alt_returns[j] = 0.4 * btc_returns[j - 1] + 0.3 * lagged
    return {
        "BTCUSDT": make_bars(closes_from_returns(100.0, btc_returns)),
        "ALTUSDT": make_bars(closes_from_returns(10.0, alt_returns[1:])),
    }, btc_returns


# --- F14: dollar_turnover_median -------------------------------------------


def test_dollar_turnover_median_matches_hand_calculation():
    bars = make_bars([10] * 28, volumes=list(range(1, 29)))
    # Products 10, 20, ..., 280; median of 28 = mean of 140 and 150.
    assert compute("dollar_turnover_median", 28, bars)[27] == pytest.approx(145.0)
    odd = make_bars([10, 10, 10], volumes=[3, 1, 2])
    assert compute("dollar_turnover_median", 3, odd)[2] == pytest.approx(20.0)


def test_dollar_turnover_median_warmup_is_null():
    bars = make_bars([10] * 30)
    values = compute("dollar_turnover_median", 28, bars)
    assert values[:27] == [None] * 27
    assert values[27] is not None


def test_dollar_turnover_median_zero_volume_is_valid():
    bars = make_bars([10] * 30, volumes=[0] * 30)
    assert compute("dollar_turnover_median", 28, bars)[27:] == [0.0, 0.0, 0.0]


@pytest.mark.parametrize(
    "mutate",
    [
        lambda bars: bars[10].update(close=0),
        lambda bars: bars[10].update(close=-5),
        lambda bars: bars[10].update(close=float("nan")),
        lambda bars: bars[10].update(volume=None),
        lambda bars: bars[10].update(volume=-1),
        lambda bars: bars[10].update(volume=float("nan")),
        lambda bars: bars[10].pop("volume"),
    ],
)
def test_dollar_turnover_median_invalid_input_is_null(mutate):
    bars = make_bars([10] * 30)
    mutate(bars)
    assert compute("dollar_turnover_median", 28, bars)[27] is None


def test_dollar_turnover_median_has_no_lookahead():
    source = make_bars([10 + index for index in range(40)])
    changed = [dict(bar) for bar in source]
    for bar in changed[31:]:
        bar.update(open=9999, high=9999, low=1, close=1, volume=9999)
    assert compute("dollar_turnover_median", 28, source)[30] == compute(
        "dollar_turnover_median", 28, changed
    )[30]
    truncated = compute("dollar_turnover_median", 28, source[:31])
    assert truncated[30] == compute("dollar_turnover_median", 28, source)[30]


def test_compute_cross_section_f14_matches_compute():
    series = {
        "BTCUSDT": make_bars([10 + index for index in range(40)]),
        "ETHUSDT": make_bars([20 + index for index in range(40)]),
    }
    values = compute_cross_section("dollar_turnover_median", 28, series)
    for symbol in series:
        assert values[symbol] == compute("dollar_turnover_median", 28, series[symbol])


# --- F15: btc_lag_response ---------------------------------------------------


def test_btc_lag_response_matches_hand_calculation():
    series, btc_returns = btc_alt_series()
    values = compute_cross_section("btc_lag_response", 56, series)
    # Score at t is c * r_BTC[t] with c = 0.3 by construction.
    assert values["ALTUSDT"][60] == pytest.approx(0.3 * btc_returns[59], abs=1e-9)
    assert values["ALTUSDT"][58] == pytest.approx(0.3 * btc_returns[57], abs=1e-9)


def test_btc_lag_response_first_defined_at_58_and_btc_is_zero():
    series, _ = btc_alt_series()
    values = compute_cross_section("btc_lag_response", 56, series)
    assert values["ALTUSDT"][:58] == [None] * 58
    assert values["ALTUSDT"][58] is not None
    assert values["BTCUSDT"][:58] == [None] * 58
    assert values["BTCUSDT"][58] == 0.0


def test_btc_lag_response_has_no_lookahead():
    series, _ = btc_alt_series()
    changed = {
        symbol: [dict(bar) for bar in bars] for symbol, bars in series.items()
    }
    for bars in changed.values():
        for bar in bars[61:]:
            bar.update(open=9999, high=9999, low=1, close=1, volume=9999)
    before = compute_cross_section("btc_lag_response", 56, series)
    after = compute_cross_section("btc_lag_response", 56, changed)
    assert before["ALTUSDT"][60] == after["ALTUSDT"][60]
    truncated = {
        symbol: bars[:61] for symbol, bars in series.items()
    }
    assert (
        compute_cross_section("btc_lag_response", 56, truncated)["ALTUSDT"][60]
        == before["ALTUSDT"][60]
    )


def test_btc_lag_response_misaligned_btc_timestamps_raise():
    series, _ = btc_alt_series()
    series["BTCUSDT"][30] = dict(
        series["BTCUSDT"][30],
        open_ts=series["BTCUSDT"][30]["open_ts"] + timedelta(days=1),
    )
    with pytest.raises(ValueError, match="misaligned"):
        compute_cross_section("btc_lag_response", 56, series)


def test_btc_lag_response_missing_reference_or_length_raises():
    series, _ = btc_alt_series()
    with pytest.raises(ValueError, match="reference symbol"):
        compute_cross_section(
            "btc_lag_response", 56, {"ALTUSDT": series["ALTUSDT"]}
        )
    short = dict(series)
    short["ALTUSDT"] = series["ALTUSDT"][:-1]
    with pytest.raises(ValueError, match="aligned"):
        compute_cross_section("btc_lag_response", 56, short)


def test_btc_lag_response_degenerate_rank_is_null():
    flat_btc = make_bars([100.0] * 70)
    series = {"BTCUSDT": flat_btc, "ALTUSDT": make_bars([10 + index for index in range(70)])}
    values = compute_cross_section("btc_lag_response", 56, series)
    assert values["ALTUSDT"] == [None] * 70
    assert values["BTCUSDT"] == [None] * 70


@pytest.mark.parametrize(
    "mutate",
    [
        lambda series: series["ALTUSDT"][30].update(close=0),
        lambda series: series["ALTUSDT"][30].update(close=float("nan")),
        lambda series: series["BTCUSDT"][30].update(close=0),
        lambda series: series["BTCUSDT"][30].update(close=float("nan")),
    ],
)
def test_btc_lag_response_missing_input_is_null(mutate):
    series, _ = btc_alt_series()
    mutate(series)
    values = compute_cross_section("btc_lag_response", 56, series)
    assert values["ALTUSDT"][60] is None


def test_compute_btc_lag_response_direct_raises():
    bars = make_bars([10 + index for index in range(70)])
    with pytest.raises(ValueError, match="compute_cross_section"):
        compute("btc_lag_response", 56, bars)
    with pytest.raises(ValueError, match="unknown feature"):
        compute("not_a_feature", 56, bars)


# --- Shared path: panel and rotation use component_features -----------------


def test_component_features_shares_one_computation():
    series, _ = btc_alt_series()
    series["ETHUSDT"] = make_bars(
        closes_from_returns(20.0, [0.002 * index for index in range(1, 70)])
    )
    components = [
        CompositeComponent(feature="dollar_turnover_median", period=28, direction="high"),
        CompositeComponent(feature="btc_lag_response", period=56, direction="high"),
    ]
    values = component_features(series, components)
    assert values[("dollar_turnover_median", 28)] == compute_cross_section(
        "dollar_turnover_median", 28, series
    )
    assert values[("btc_lag_response", 56)] == compute_cross_section(
        "btc_lag_response", 56, series
    )
    zscores = cross_section_component_zscores(
        values, components, list(series), len(series["BTCUSDT"])
    )
    # At t=58 both components are defined for BTC/ALT/ETH, so z-scores exist.
    assert all(zscores[component][symbol][58] is not None for component in range(2) for symbol in series)


def test_component_features_two_component_intersection():
    series, _ = btc_alt_series()
    # ALT loses its F15 value (bad close inside the fit window) but keeps F14.
    series["ALTUSDT"][30] = dict(series["ALTUSDT"][30], close=0)
    components = [
        CompositeComponent(feature="dollar_turnover_median", period=28, direction="high"),
        CompositeComponent(feature="btc_lag_response", period=56, direction="high"),
    ]
    values = component_features(series, components)
    assert values[("dollar_turnover_median", 28)]["ALTUSDT"][60] is not None
    assert values[("btc_lag_response", 56)]["ALTUSDT"][60] is None
    zscores = cross_section_component_zscores(
        values, components, list(series), len(series["BTCUSDT"])
    )
    assert zscores[0]["ALTUSDT"][60] is None
    assert zscores[1]["ALTUSDT"][60] is None
    assert zscores[0]["BTCUSDT"][60] is not None


def test_new_feature_schema_periods():
    assert CompositeComponent(
        feature="dollar_turnover_median", period=28
    ).period == 28
    assert CompositeComponent(feature="btc_lag_response", period=56).period == 56
    with pytest.raises(ValueError):
        CompositeComponent(feature="dollar_turnover_median", period=1)
    with pytest.raises(ValueError):
        CompositeComponent(feature="btc_lag_response", period=501)
