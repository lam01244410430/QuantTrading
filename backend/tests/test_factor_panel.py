import math
from datetime import datetime, timedelta, timezone

import pytest

from backend import features
from backend.alpha_study import (
    _forward_returns,
    _newey_west,
    _sample_deviation,
    holm_adjusted,
    select_discovery_factors,
    study_factor_panel,
)

SYMBOLS = (
    "BTCUSDT", "ETHUSDT", "BNBUSDT", "SOLUSDT", "XRPUSDT",
    "DOGEUSDT", "ADAUSDT", "TRXUSDT", "LINKUSDT", "AVAXUSDT",
)


def make_series(count=20):
    start = datetime(2024, 1, 1, tzinfo=timezone.utc)
    series = {}
    for position, symbol in enumerate(SYMBOLS):
        rows = []
        for index in range(count):
            wave = ((index * (position + 3)) % 7 - 3) * 0.01
            open_price = 100 + position * 8 + index * (0.2 + position * 0.015) + wave
            rows.append({
                "symbol": symbol,
                "open_ts": start + timedelta(days=index),
                "open": open_price,
                "high": open_price + 1,
                "low": open_price - 1,
                "close": open_price + 0.1 + wave,
                "volume": 100,
            })
        series[symbol] = rows
    return series


def install_feature_values(monkeypatch, series, transform=None):
    targets = {
        symbol: _forward_returns(bars, 3)
        for symbol, bars in series.items()
    }

    def compute(_name, _period, bars):
        symbol = bars[0]["symbol"]
        values = targets[symbol]
        if transform is not None:
            return transform(symbol, values)
        position = SYMBOLS.index(symbol) + 1
        return [
            None if value is None else value + ((index % 3) - 1) * position * 0.0002
            for index, value in enumerate(values)
        ]

    monkeypatch.setattr(features, "compute", compute)
    return targets


def panel(series, directions=("high",), end=20):
    hypotheses = [
        (f"F{index + 1:02d}", "momentum", 1, direction)
        for index, direction in enumerate(directions)
    ]
    return study_factor_panel(
        series,
        hypotheses,
        [{"name": "discovery", "start_index": 0, "end_index": end}],
        horizon=3,
    )


def test_factor_panel_measures_signed_grid_icir_hac_coverage_and_adjustments(monkeypatch):
    series = make_series()
    install_feature_values(monkeypatch, series)

    result = panel(series, ("high", "low"))
    segment = result["segments"][0]
    high, low = segment["rows"]

    assert segment["segment"]["name"] == "discovery"
    assert high["n_all"] == 16
    assert high["n_eff"] == 6
    assert high["coverage"] == 1
    assert high["min_symbols"] == high["max_symbols"] == 10
    assert high["raw_ic"] > 0.3
    assert high["signed_ic"] > 0.3
    assert high["icir"] > 0
    assert high["hit_rate"] > 0.5
    assert high["t_stat"] is not None
    assert high["hac_lrv"] > 0
    assert 0 <= high["p_value"] <= 1
    assert 0 <= high["q_value"] <= 1
    assert 0 <= high["holm_p"] <= 1
    assert low["signed_ic"] == pytest.approx(-high["signed_ic"])
    assert low["icir"] == pytest.approx(-high["icir"])


def test_factor_panel_excludes_tail_labels_and_accepts_utc_datetime_segments(monkeypatch):
    series = make_series()
    install_feature_values(monkeypatch, series)

    result = study_factor_panel(
        series,
        [{"id": "F01", "name": "momentum", "period": 1, "direction": "high"}],
        [{
            "start": datetime(2024, 1, 1, tzinfo=timezone.utc),
            "end": datetime(2024, 1, 20, tzinfo=timezone.utc),
        }],
        horizon=3,
    )
    row = result["segments"][0]["rows"][0]

    assert result["segments"][0]["segment"]["start_index"] == 0
    assert result["segments"][0]["segment"]["end_index"] == 19
    assert row["n_eff"] == 5
    assert row["coverage"] == 1


def test_factor_panel_accepts_snapshot_ms_windows_and_reports_exclusive_end(monkeypatch):
    series = make_series()
    install_feature_values(monkeypatch, series)
    start = datetime(2024, 1, 1, tzinfo=timezone.utc)
    end = datetime(2024, 1, 20, tzinfo=timezone.utc)

    result = study_factor_panel(
        series,
        [{"id": "F01", "feature": "momentum", "period": 1, "direction": "high"}],
        [{"start_ms": int(start.timestamp() * 1000), "end_ms": int(end.timestamp() * 1000)}],
        horizon=3,
    )

    segment = result["segments"][0]["segment"]
    assert segment["start_index"] == 0
    assert segment["end_index"] == 19
    assert segment["end_ms"] == int(end.timestamp() * 1000)


def test_constant_nonbinary_ic_grid_has_no_false_significance():
    values = [0.123456789123456] * 3

    assert _sample_deviation(values) == 0.0
    assert _newey_west(values, 3) == (None, 0.0)


def test_factor_panel_requires_minimum_cross_section(monkeypatch):
    series = make_series()

    def only_seven_valid(symbol, values):
        if symbol in {"BTCUSDT", "ETHUSDT", "BNBUSDT"}:
            return [None for _ in values]
        return values

    install_feature_values(monkeypatch, series, transform=only_seven_valid)
    result = panel(series)
    row = result["segments"][0]["rows"][0]

    assert row["n_all"] == 0
    assert row["n_eff"] == 0
    assert row["coverage"] == 0
    assert row["p_value"] is None
    assert row["q_value"] == 1


def test_factor_panel_constant_vector_is_missing_not_zero(monkeypatch):
    series = make_series()
    install_feature_values(monkeypatch, series, transform=lambda _symbol, values: [0.1 for _ in values])

    row = panel(series)["segments"][0]["rows"][0]

    assert row["n_all"] == 0
    assert row["n_eff"] == 0
    assert row["signed_ic"] is None
    assert row["icir"] is None
    assert row["p_value"] is None


def test_newey_west_matches_registered_formula():
    t_stat, long_run_variance = _newey_west([1, 2, 3, 4], 3)

    assert long_run_variance == pytest.approx(1.0625)
    assert t_stat == pytest.approx(2.5 / math.sqrt(1.0625 / 4))


def test_newey_west_is_undefined_for_zero_or_negative_long_run_variance():
    assert _newey_west([0.5, 0.5, 0.5], 3) == (None, 0.0)


def test_holm_adjusted_known_example_and_monotone_enforcement():
    assert holm_adjusted([0.01, 0.02, 0.2]) == pytest.approx([0.03, 0.04, 0.2])
    assert holm_adjusted([None, 0.01]) == pytest.approx([1, 0.02])


def test_newey_west_preserves_grid_holes_instead_of_compressing_observations():
    values = [1.0, 2.0]
    compressed_t, compressed_lrv = _newey_west(values, 1)
    spaced_t, spaced_lrv = _newey_west(values, 1, positions=[0, 2])

    assert compressed_lrv == pytest.approx(0.125)
    assert compressed_t is not None
    assert spaced_lrv == pytest.approx(0.25)
    assert spaced_t is not None
    assert spaced_lrv != pytest.approx(compressed_lrv)


def factor_row(identifier, feature, icir, *, signed_ic=0.04, q_value=0.01):
    return {
        "id": identifier,
        "feature": feature,
        "period": 20,
        "direction": "high",
        "signed_ic": signed_ic,
        "icir": icir,
        "n_eff": 150,
        "coverage": 1,
        "q_value": q_value,
    }


def test_select_discovery_factors_family_tiebreak_ranking_and_cap():
    rows = [
        factor_row("F02", "momentum", 0.30),
        factor_row("F01", "momentum", 0.30),
        factor_row("F03", "ma_gap", 0.40),
        factor_row("F05", "volatility", 0.20),
        factor_row("F07", "funding_rate", 0.25),
    ]

    result = select_discovery_factors(rows)

    assert result["status"] == "pass"
    assert result["family_winners"] == {
        "funding_rate": "F07",
        "ma_gap": "F03",
        "momentum": "F01",
        "volatility": "F05",
    }
    assert result["selected_ids"] == ["F03", "F01", "F07"]


def test_select_discovery_factors_marks_insufficient_factors_and_failed_rows():
    rows = [
        factor_row("F01", "momentum", 0.30),
        factor_row("F03", "ma_gap", 0.40, q_value=0.2),
        factor_row("F05", "volatility", 0.20, signed_ic=0.01),
    ]

    result = select_discovery_factors(rows)

    assert result["status"] == "insufficient_factors"
    assert result["selected_ids"] == ["F01"]
    assert result["eligible_ids"] == ["F01"]
