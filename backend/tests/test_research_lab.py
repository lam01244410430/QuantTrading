from datetime import datetime, timedelta
from decimal import Decimal
from hashlib import sha256
from itertools import product

import pytest

from backend import research_lab as lab
from backend.coin_backtest import canonical_csv_bytes, simulate_coin
from backend.schemas import BacktestResult
from backend.sizing import ATR_PERIOD
from backend.tests.test_walk_forward import COSTS, bars, random_closes, run, search

HOLDOUT = 60
SIMULATION = {**COSTS, "slippage_bps": Decimal("5")}


def experiment(series, holdout_bars=HOLDOUT, cost_scenarios=None):
    request = search()
    return lab.research_lab(
        series, strategy=request.strategy, params=request.params, search=request.walk_forward,
        interval=request.interval, holdout_bars=holdout_bars, cost_scenarios=cost_scenarios, **SIMULATION,
    )


def test_holdout_changes_never_change_selection_or_walk_forward_folds():
    closes = random_closes(200)
    series = bars(closes)
    changed = bars(closes[:-HOLDOUT] + [close * 3 for close in reversed(closes[-HOLDOUT:])])
    original = experiment(series, cost_scenarios=[])
    altered = experiment(changed, cost_scenarios=[])
    report = original.research_lab

    assert report.frozen_params == altered.research_lab.frozen_params
    assert report.walk_forward == original.walk_forward == altered.walk_forward
    assert original.equity_curve == altered.equity_curve
    assert original.fills == altered.fills
    assert report.holdout != altered.research_lab.holdout
    assert report.frozen_data_sha256 == altered.research_lab.frozen_data_sha256
    assert report.frozen_data_sha256 == sha256(canonical_csv_bytes(series[:-HOLDOUT])).hexdigest()
    assert datetime.fromisoformat(report.frozen_at).utcoffset() == timedelta(0)
    assert BacktestResult.model_validate_json(original.model_dump_json()) == original


def test_changing_training_bars_can_change_the_selection():
    series = bars(random_closes(200))
    changed = bars(random_closes(60, seed=1)) + series[60:]
    original = experiment(series, cost_scenarios=[]).research_lab
    altered = experiment(changed, cost_scenarios=[]).research_lab

    assert original.walk_forward.folds[0].params != altered.walk_forward.folds[0].params
    assert original.frozen_params != altered.frozen_params
    assert original.frozen_data_sha256 != altered.frozen_data_sha256


@pytest.mark.parametrize(("selections", "winner"), [([2, 3, 2, 5], 2), ([2, 3, 2, 3, 5], 3)])
def test_freeze_uses_the_mode_and_chooses_the_latest_fold_among_ties(monkeypatch, selections, winner):
    series = bars(random_closes(220))
    result = run(series[:-HOLDOUT], search())
    report = result.walk_forward
    folds = [
        fold.model_copy(update={"params": {"fast": fast, "slow": 8}})
        for fold, fast in zip(report.folds, selections)
    ]
    result = result.model_copy(update={"walk_forward": report.model_copy(update={"folds": folds})})
    monkeypatch.setattr(lab, "walk_forward", lambda *_args, **_kwargs: result)

    assert experiment(series, cost_scenarios=[]).research_lab.frozen_params == {"fast": winner, "slow": 8}


def test_holdout_runs_once_with_frozen_parameters_and_original_costs(monkeypatch):
    series = bars(random_closes(200))
    warmup = min(ATR_PERIOD, len(series) - HOLDOUT)
    holdout_rows = series[-(HOLDOUT + warmup):]
    holdout_runs = []

    def simulate(rows, **options):
        result = simulate_coin(rows, **options)
        if rows == holdout_rows:
            holdout_runs.append((options, result))
        else:
            assert rows == series[:-HOLDOUT]
        return result

    monkeypatch.setattr(lab, "simulate_coin", simulate)
    report = experiment(series).research_lab
    options = {"strategy": "sma_cross", "params": report.frozen_params, "start": warmup, **SIMULATION}
    expected = simulate_coin(holdout_rows, **options)

    assert len(holdout_runs) == 1
    actual_options, actual = holdout_runs[0]
    assert actual_options == options
    assert actual.fills == expected.fills and expected.fills
    assert actual.equity_curve == expected.equity_curve
    assert report.holdout.fills == len(expected.fills)
    assert report.holdout.return_pct == expected.metrics.return_pct
    assert report.holdout.sharpe == expected.metrics.sharpe
    assert report.holdout.max_drawdown_pct == expected.metrics.max_drawdown_pct
    assert report.holdout.bars == HOLDOUT
    assert report.holdout.start_time == expected.equity_curve[0].time
    assert report.holdout.end_time == expected.equity_curve[-1].time


def test_default_cost_scan_runs_all_nine_scenarios_with_frozen_parameters():
    series = bars(random_closes(200))
    report = experiment(series).research_lab

    grid = list(product(map(Decimal, ("0.0005", "0.001", "0.002")), map(Decimal, (0, 5, 10))))
    assert [(Decimal(row.fee_rate), Decimal(row.slippage_bps)) for row in report.cost_scenarios] == grid
    for row, (fee, slippage) in zip(report.cost_scenarios, grid):
        expected = simulate_coin(
            series[:-HOLDOUT], strategy="sma_cross", params=report.frozen_params,
            **{**SIMULATION, "fee_rate": fee, "slippage_bps": slippage},
        )
        assert (row.return_pct, row.sharpe, row.fills, row.max_drawdown_pct) == (
            expected.metrics.return_pct, expected.metrics.sharpe, len(expected.fills), expected.metrics.max_drawdown_pct,
        )


@pytest.mark.parametrize(("grid", "expected_fee", "expected_slippage"), [
    ([("0.002", 5), ("0.0005", 5), ("0.001", 10), ("0.001", 0)], "0.002", "10"),
    ([("0.002", 5), ("0.4", 5), ("0.001", 10), ("0.001", 3000)], "0.002", "10"),
    ([("0.4", 5), ("0.001", 3000)], None, None),
    ([("0.0005", 0)], None, None),
    ([], None, None),
])
def test_break_even_uses_only_grid_points_on_original_cost_slices(grid, expected_fee, expected_slippage):
    series = bars(random_closes(200))
    costs = [{"fee_rate": fee, "slippage_bps": slippage} for fee, slippage in grid]
    report = experiment(series, cost_scenarios=costs).research_lab

    assert report.break_even_fee_rate == expected_fee
    assert report.break_even_slippage_bps == expected_slippage


@pytest.mark.parametrize("holdout_bars", [-1, 0, 121, 200, 201])
def test_invalid_holdout_size_rejects_the_run(holdout_bars):
    with pytest.raises(ValueError, match="^insufficient_data$"):
        experiment(bars(random_closes(200)), holdout_bars=holdout_bars)


def test_cost_scan_rejects_more_than_twenty_scenarios():
    with pytest.raises(ValueError, match="^too_many_cost_scenarios$"):
        experiment(bars(random_closes(200)), cost_scenarios=[{"fee_rate": "0.001", "slippage_bps": 5}] * 21)
