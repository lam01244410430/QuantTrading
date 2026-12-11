"""Step 1 continuation factor fixtures: F16 sell_pressure_absorption + F17 entry_weekday_relative_return.

Specified in docs/research-quant-upgrade-step1-continuation-draft.md,
section 2(b): both features are new in backend/features.py, F17 is
computed through the shared cross-section path
(features.compute_cross_section, also used by
composite.component_features for panel and rotation), and the fixtures
must prove hand calculation, no look-ahead, UTC-weekday-grid behaviour,
timestamp misalignment handling, breadth, missing input, warm-up, even
and odd medians, and the two-component intersection. All bars are
synthetic; no real data and no database are used.
"""

from datetime import datetime, timedelta, timezone

import pytest

from backend.composite import component_features, cross_section_component_zscores
from backend.features import compute, compute_cross_section
from backend.schemas import CompositeComponent

START = datetime(2021, 1, 1, tzinfo=timezone.utc)


def make_bars(opens, closes=None, volumes=None, takers=None):
    bars = []
    for index, open_price in enumerate(opens):
        close_price = open_price if closes is None else closes[index]
        bars.append(
            {
                "open_ts": START + timedelta(days=index),
                "open": open_price,
                "high": (close_price if close_price is not None else 0) + 1,
                "low": (close_price if close_price is not None else 0) - 1,
                "close": close_price,
                "volume": 10 if volumes is None else volumes[index],
                "taker_buy_volume": 5 if takers is None else takers[index],
            }
        )
    return bars


def jump_series(symbol_count=8, jump_weeks=(0, 7, 14, 21, 28)):
    """Flat opens (100) except S0 jumps to 110 three bars after each entry in `jump_weeks`.

    At t=55 the entry grid is e = 49, 42, 35, 28, 21, 14, 7, 0, so S0 has
    r = 0.10 at the jump weeks and 0 elsewhere; every other symbol has
    r = 0 at every week.
    """
    series = {}
    for number in range(symbol_count):
        opens = [100.0] * 60
        if number == 0:
            for entry in jump_weeks:
                opens[entry + 3] = 110.0
        series[f"S{number}"] = make_bars(opens)
    return series


# --- F16: sell_pressure_absorption -------------------------------------------


def test_sell_pressure_absorption_matches_hand_calculation():
    opens = [100.0] * 14
    closes = [110.0] * 14
    takers = [0, 10, 20, 30, 40, 50, 60, 70, 80, 90, 100, 0, 10, 20]
    bars = make_bars(opens, closes=closes, volumes=[100] * 14, takers=takers)
    # s = max(0, 1 - 2T/100): 1, .8, .6, .4, .2, 0, 0, 0, 0, 0, 0, 1, .8, .6.
    assert compute("sell_pressure_absorption", 14, bars)[13] == pytest.approx(
        5.4 / 14
    )
    short = make_bars(
        [100.0, 100.0, 100.0],
        closes=[110.0, 110.0, 90.0],
        volumes=[100, 100, 100],
        takers=[0, 50, 0],
    )
    # s = 1, 0, 0 (C <= O gives 0 even with T = 0).
    assert compute("sell_pressure_absorption", 3, short)[2] == pytest.approx(1 / 3)


def test_sell_pressure_absorption_warmup_is_null():
    bars = make_bars([100.0] * 20, closes=[110.0] * 20)
    values = compute("sell_pressure_absorption", 14, bars)
    assert values[:13] == [None] * 13
    assert values[13] is not None


def test_sell_pressure_absorption_zero_is_valid_signal():
    bars = make_bars([100.0] * 20, closes=[90.0] * 20, takers=[0] * 20)
    assert compute("sell_pressure_absorption", 14, bars)[13:] == [0.0] * 7


@pytest.mark.parametrize(
    "mutate",
    [
        lambda bars: bars[5].update(volume=0),
        lambda bars: bars[5].update(taker_buy_volume=101),
        lambda bars: bars[5].update(close=90, taker_buy_volume=101),
        lambda bars: bars[5].pop("taker_buy_volume"),
        lambda bars: bars[5].update(taker_buy_volume=None),
        lambda bars: bars[5].update(close=0),
        lambda bars: bars[5].update(close=-5),
        lambda bars: bars[5].update(close=float("nan")),
        lambda bars: bars[5].pop("open"),
        lambda bars: bars[5].update(open=0),
        lambda bars: bars[5].update(volume=-1),
    ],
)
def test_sell_pressure_absorption_invalid_input_is_null(mutate):
    bars = make_bars([100.0] * 20, closes=[110.0] * 20)
    mutate(bars)
    assert compute("sell_pressure_absorption", 14, bars)[13] is None


def test_sell_pressure_absorption_has_no_lookahead():
    source = make_bars(
        [100.0 + index for index in range(40)],
        closes=[110.0 + index for index in range(40)],
    )
    changed = [dict(bar) for bar in source]
    for bar in changed[15:]:
        bar.update(open=9999, close=1, volume=9999, taker_buy_volume=9999)
    assert compute("sell_pressure_absorption", 14, source)[14] == compute(
        "sell_pressure_absorption", 14, changed
    )[14]
    truncated = compute("sell_pressure_absorption", 14, source[:15])
    assert truncated[14] == compute("sell_pressure_absorption", 14, source)[14]


# --- F17: entry_weekday_relative_return ---------------------------------------


def test_entry_weekday_relative_return_matches_hand_calculation():
    series = jump_series()
    values = compute_cross_section("entry_weekday_relative_return", 56, series)
    # S0 diffs: 0, 0, 0, .10, .10, .10, .10, .10 -> median .10.
    assert values["S0"][55] == pytest.approx(0.10)
    assert values["S1"][55] == pytest.approx(0.0)


def test_entry_weekday_relative_return_odd_universe_median():
    series = {}
    for number in range(9):
        opens = [100.0] * 60
        for entry in (0, 7, 14, 21, 28):
            opens[entry + 3] = 110.0 if number == 8 else 102.0
        series[f"S{number}"] = make_bars(opens)
    values = compute_cross_section("entry_weekday_relative_return", 56, series)
    # At each jump week r = [.02 x 8, .10]; median of 9 is .02, so S8's
    # diff is .08 in 5 weeks and 0 in 3 weeks -> median .08.
    assert values["S8"][55] == pytest.approx(0.08)
    assert values["S0"][55] == pytest.approx(0.0)


def test_entry_weekday_relative_return_first_defined_at_55():
    series = jump_series()
    values = compute_cross_section("entry_weekday_relative_return", 56, series)
    assert values["S0"][:55] == [None] * 55
    assert values["S0"][55] is not None
    short = {symbol: bars[:40] for symbol, bars in jump_series().items()}
    short_values = compute_cross_section("entry_weekday_relative_return", 56, short)
    assert all(value is None for values in short_values.values() for value in values)


def test_entry_weekday_relative_return_has_no_lookahead():
    series = {
        symbol: [dict(bar) for bar in bars]
        for symbol, bars in jump_series(symbol_count=10).items()
    }
    changed = {
        symbol: [dict(bar) for bar in bars] for symbol, bars in series.items()
    }
    for bars in changed.values():
        for bar in bars[53:]:
            bar.update(open=9999, close=1, volume=9999)
    before = compute_cross_section("entry_weekday_relative_return", 56, series)
    after = compute_cross_section("entry_weekday_relative_return", 56, changed)
    assert before["S0"][55] == after["S0"][55]
    ranking_before = sorted(series, key=lambda symbol: before[symbol][55])
    ranking_after = sorted(series, key=lambda symbol: after[symbol][55])
    assert ranking_before == ranking_after
    truncated = {symbol: bars[:56] for symbol, bars in series.items()}
    assert (
        compute_cross_section("entry_weekday_relative_return", 56, truncated)["S0"][55]
        == before["S0"][55]
    )


def test_entry_weekday_relative_return_weekday_shift_does_not_change_scores():
    series = jump_series(symbol_count=10)
    shifted = {}
    for symbol, bars in series.items():
        shifted[symbol] = [
            dict(bar, open_ts=bar["open_ts"] + timedelta(days=1)) for bar in bars
        ]
    # The entry bar at index 0 moves from Friday to Saturday, and the
    # scored bar at index 55 from Thursday to Friday.
    assert series["S0"][0]["open_ts"].weekday() != shifted["S0"][0]["open_ts"].weekday()
    assert series["S0"][55]["open_ts"].weekday() != shifted["S0"][55]["open_ts"].weekday()
    before = compute_cross_section("entry_weekday_relative_return", 56, series)
    after = compute_cross_section("entry_weekday_relative_return", 56, shifted)
    assert before == after


def test_entry_weekday_relative_return_entry_open_change_moves_score():
    series = jump_series()
    series["S0"][3] = dict(series["S0"][3], open=100.0)
    values = compute_cross_section("entry_weekday_relative_return", 56, series)
    # S0 now jumps in 4 weeks, not 5: diffs .10 x 4, 0 x 4 -> median .05.
    assert values["S0"][55] == pytest.approx(0.05)


def test_entry_weekday_relative_return_misaligned_timestamps_raise():
    series = jump_series()
    series["S1"][30] = dict(
        series["S1"][30],
        open_ts=series["S1"][30]["open_ts"] + timedelta(days=1),
    )
    with pytest.raises(ValueError, match="misaligned"):
        compute_cross_section("entry_weekday_relative_return", 56, series)


def test_entry_weekday_relative_return_length_mismatch_raises():
    series = jump_series()
    short = dict(series)
    short["S1"] = series["S1"][:-1]
    with pytest.raises(ValueError, match="aligned"):
        compute_cross_section("entry_weekday_relative_return", 56, short)
    with pytest.raises(ValueError, match="unknown feature"):
        compute_cross_section("not_a_feature", 56, series)
    with pytest.raises(ValueError, match="whole number of weeks"):
        compute_cross_section("entry_weekday_relative_return", 55, series)
    with pytest.raises(ValueError, match="between 7 and 500"):
        compute_cross_section("entry_weekday_relative_return", 6, series)


def test_entry_weekday_relative_return_breadth_below_eight_is_null():
    few = jump_series(symbol_count=7)
    values = compute_cross_section("entry_weekday_relative_return", 56, few)
    assert all(value is None for series in values.values() for value in series)
    series = jump_series(symbol_count=10)
    for symbol in ("S7", "S8", "S9"):
        series[symbol][0] = dict(series[symbol][0], open=None)
    values = compute_cross_section("entry_weekday_relative_return", 56, series)
    # Only 7 finite returns at entry e = 0, so no symbol scores at t = 55.
    assert all(values[symbol][55] is None for symbol in series)


def test_entry_weekday_relative_return_missing_week_price_is_null_for_symbol_only():
    series = jump_series(symbol_count=10)
    series["S0"][3] = dict(series["S0"][3], open=None)
    values = compute_cross_section("entry_weekday_relative_return", 56, series)
    assert values["S0"][55] is None
    # 9 finite returns remain at e = 0, so the other symbols still score.
    assert values["S1"][55] == pytest.approx(0.0)
    # A missing end open (O[e+3]) for one week nulls only that symbol too.
    series = jump_series(symbol_count=10)
    series["S0"][10] = dict(series["S0"][10], open=None)
    values = compute_cross_section("entry_weekday_relative_return", 56, series)
    assert values["S0"][55] is None
    assert values["S1"][55] == pytest.approx(0.0)


def test_compute_entry_weekday_relative_return_direct_raises():
    bars = make_bars([100.0] * 60)
    with pytest.raises(ValueError, match="compute_cross_section"):
        compute("entry_weekday_relative_return", 56, bars)


# --- Shared path: panel and rotation use component_features -----------------


def test_component_features_shares_one_computation():
    series = jump_series(symbol_count=10)
    components = [
        CompositeComponent(feature="sell_pressure_absorption", period=14, direction="high"),
        CompositeComponent(feature="entry_weekday_relative_return", period=56, direction="high"),
    ]
    values = component_features(series, components)
    assert values[("sell_pressure_absorption", 14)] == {
        symbol: compute("sell_pressure_absorption", 14, bars)
        for symbol, bars in series.items()
    }
    assert values[("entry_weekday_relative_return", 56)] == compute_cross_section(
        "entry_weekday_relative_return", 56, series
    )
    zscores = cross_section_component_zscores(
        values, components, list(series), len(series["S0"])
    )
    # At t = 55 both components are defined for every symbol.
    assert all(
        zscores[component][symbol][55] is not None
        for component in range(2)
        for symbol in series
    )


def test_component_features_two_component_intersection():
    series = jump_series(symbol_count=10)
    # S0 loses its F17 value (missing open inside the entry grid) but keeps F16.
    series["S0"][3] = dict(series["S0"][3], open=None)
    components = [
        CompositeComponent(feature="sell_pressure_absorption", period=14, direction="high"),
        CompositeComponent(feature="entry_weekday_relative_return", period=56, direction="high"),
    ]
    values = component_features(series, components)
    assert values[("sell_pressure_absorption", 14)]["S0"][55] is not None
    assert values[("entry_weekday_relative_return", 56)]["S0"][55] is None
    zscores = cross_section_component_zscores(
        values, components, list(series), len(series["S0"])
    )
    assert zscores[0]["S0"][55] is None
    assert zscores[1]["S0"][55] is None
    assert zscores[0]["S1"][55] is not None
    assert zscores[1]["S1"][55] is not None


def test_new_feature_schema_periods():
    assert CompositeComponent(feature="sell_pressure_absorption", period=14).period == 14
    assert CompositeComponent(
        feature="entry_weekday_relative_return", period=56
    ).period == 56
    assert CompositeComponent(feature="sell_pressure_absorption", period=1).period == 1
    with pytest.raises(ValueError):
        CompositeComponent(feature="sell_pressure_absorption", period=0)
    with pytest.raises(ValueError):
        CompositeComponent(feature="sell_pressure_absorption", period=501)
    with pytest.raises(ValueError):
        CompositeComponent(feature="entry_weekday_relative_return", period=6)
    with pytest.raises(ValueError):
        CompositeComponent(feature="entry_weekday_relative_return", period=501)
    with pytest.raises(ValueError):
        CompositeComponent(feature="sell_pressure_absorption", period=14, direction="up")
