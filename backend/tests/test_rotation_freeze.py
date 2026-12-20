from datetime import datetime, timedelta, timezone

import pytest

from backend.research_lab import (
    evaluate_rotation_holdout,
    freeze_rotation_lab,
    series_fingerprint_v2,
)
from backend.schemas import RotationRequest, WalkForwardRequest

SYMBOLS = ("BTCUSDT", "ETHUSDT", "BNBUSDT")


def rotation_series(count=90):
    start = datetime(2024, 1, 1, tzinfo=timezone.utc)
    series = {}
    for position, symbol in enumerate(SYMBOLS):
        rows = []
        for index in range(count):
            drift = 0.15 + position * 0.04
            wave = ((index * (position + 2)) % 9 - 4) * 0.03
            price = 50 + position * 20 + index * drift + wave
            rows.append({
                "open_ts": start + timedelta(days=index),
                "open": price,
                "high": price + 1,
                "low": max(0.1, price - 1),
                "close": price + 0.2,
                "volume": 1000,
                "taker_buy_volume": 500,
            })
        series[symbol] = rows
    return series


def rotation():
    return RotationRequest.model_validate({
        "symbols": list(SYMBOLS),
        "feature": "momentum",
        "period": 3,
        "direction": "high",
        "top_k": 1,
        "rebalance_bars": 3,
        "weighting": "equal",
        "absolute_filter": False,
    })


def search():
    return WalkForwardRequest.model_validate({
        "train_bars": 50,
        "test_bars": 10,
        "objective": "sharpe",
        "grid": {"period": [3, 5]},
    })


def costs():
    return {
        "allocation_pct": "90",
        "fee_rate": "0.001",
        "starting_capital": "10000",
        "slippage_bps": "5",
    }


def freeze(series):
    return freeze_rotation_lab(
        series,
        rotation=rotation(),
        search=search(),
        costs=costs(),
        comparator={"id": "R2b-60", "period": 60, "rebalance_bars": 7},
        policy_version="test-policy-v1",
    )


def test_freeze_rotation_lab_records_deterministic_policy_clock_and_comparator():
    prefix = {symbol: bars[:70] for symbol, bars in rotation_series().items()}
    artifact, result = freeze(prefix)
    repeat, _repeat_result = freeze(prefix)

    assert artifact == repeat
    assert artifact["frozen_params"]["rebalance_bars"] == 3
    assert artifact["frozen_params"]["top_k"] == 1
    assert artifact["frozen_params"]["period"] in (3, 5)
    assert artifact["prefix_bars"] == 70
    assert artifact["train_test_clock"]["fold_starts"] == [0, 10]
    assert artifact["train_test_clock"]["first_test_index"] == 50
    assert artifact["rebalance_anchor"] == {
        "rule": "fold_test_open",
        "phase": "reset_each_fold",
        "expression": "fold_start + train_bars",
    }
    assert artifact["policy_version"] == "test-policy-v1"
    assert artifact["comparator"]["id"] == "R2b-60"
    assert result.walk_forward is not None
    assert artifact["selection_counts"]


def test_series_fingerprint_changes_with_input_and_optional_data_explicit():
    series = rotation_series(3)
    original = series_fingerprint_v2(series, interval="1d")
    changed = {symbol: [dict(row) for row in bars] for symbol, bars in series.items()}
    changed["BTCUSDT"][0]["close"] += 1

    assert series_fingerprint_v2(changed, interval="1d") != original
    changed = {symbol: [dict(row) for row in bars] for symbol, bars in series.items()}
    changed["BTCUSDT"][0]["taker_buy_volume"] = None
    assert series_fingerprint_v2(changed, interval="1d") != original


def test_evaluate_rotation_holdout_runs_frozen_tuple_once_and_verifies_prefix():
    series = rotation_series()
    prefix = {symbol: bars[:70] for symbol, bars in series.items()}
    frozen, _freeze_result = freeze(prefix)

    artifact, result = evaluate_rotation_holdout(series, frozen=frozen, start=70, end=90)

    assert artifact["frozen_sha256"] == frozen["sha256"]
    assert artifact["frozen_params"] == frozen["frozen_params"]
    assert artifact["start_index"] == 70
    assert artifact["end_index"] == 90
    assert artifact["result_sha256"]
    assert result.summary.bars == 20


def test_evaluate_rotation_holdout_fails_closed_on_prefix_mismatch():
    series = rotation_series()
    prefix = {symbol: bars[:70] for symbol, bars in series.items()}
    frozen, _freeze_result = freeze(prefix)
    series["ETHUSDT"][10] = {**series["ETHUSDT"][10], "close": series["ETHUSDT"][10]["close"] + 1}

    with pytest.raises(ValueError, match="prefix hash mismatch"):
        evaluate_rotation_holdout(series, frozen=frozen, start=70, end=90)


def test_evaluate_rotation_holdout_rejects_tampered_or_invalid_bounds():
    series = rotation_series()
    prefix = {symbol: bars[:70] for symbol, bars in series.items()}
    frozen, _freeze_result = freeze(prefix)
    tampered = dict(frozen)
    tampered["frozen_params"] = {**frozen["frozen_params"], "period": 4}

    with pytest.raises(ValueError, match="invalid frozen rotation artifact"):
        evaluate_rotation_holdout(series, frozen=tampered, start=70, end=90)
    with pytest.raises(ValueError, match="invalid holdout bounds"):
        evaluate_rotation_holdout(series, frozen=frozen, start=60, end=90)

def test_evaluate_rotation_holdout_rejects_unavailable_requested_end():
    series = rotation_series()
    prefix = {symbol: bars[:70] for symbol, bars in series.items()}
    frozen, _freeze_result = freeze(prefix)
    start = datetime(2024, 1, 1, tzinfo=timezone.utc) + timedelta(days=70)
    too_late = datetime(2024, 1, 1, tzinfo=timezone.utc) + timedelta(days=91)

    with pytest.raises(ValueError, match="invalid holdout bounds"):
        evaluate_rotation_holdout(series, frozen=frozen, start=start, end=too_late)
