from random import Random
from types import SimpleNamespace

import pytest

from backend import robustness


def curve(drift, seed=7, bars=400):
    random, equity, result = Random(seed), 10000.0, [10000.0]
    for _ in range(bars):
        equity *= 1 + drift + random.gauss(0, 0.01)
        result.append(equity)
    return result


def fills(returns):
    result = []
    for value in returns:
        result.append(SimpleNamespace(side="BUY", notional="1000", fee="1", units="2"))
        result.append(SimpleNamespace(side="SELL", notional=str(1001 * (1 + value) + 1), fee="1", units="2"))
    return result


def test_same_run_gives_identical_figures():
    trades = fills([0.05, -0.02, 0.03, -0.04, 0.01])
    assert robustness.analyse(curve(0.001), trades, 365) == robustness.analyse(curve(0.001), trades, 365)


def test_interval_separates_an_edge_from_noise():
    strong = robustness.analyse(curve(0.004), [], 365)
    noise = robustness.analyse(curve(0.0), [], 365)
    assert float(strong.sharpe_low) > 0 and float(strong.sharpe_p_value) < 0.05
    assert float(noise.sharpe_low) < 0 < float(noise.sharpe_high)
    assert float(strong.sharpe_low) < float(strong.sharpe_high)
    assert float(strong.return_low_pct) < float(strong.return_high_pct)
    assert strong.drawdown_median_pct is None and strong.trades == 0


def test_short_or_flat_runs_have_no_report():
    assert robustness.analyse(curve(0.001, bars=20), [], 365) is None
    assert robustness.analyse([10000.0] * 100, [], 365) is None


def test_trade_order_changes_drawdown_but_not_the_outcome():
    returns = [0.1, -0.08, 0.05, -0.06, 0.04, -0.03, 0.07, -0.05]
    assert robustness.trade_returns(fills(returns)) == pytest.approx(returns)
    drawdowns = robustness.shuffled_drawdowns(returns, Random(1))
    best = sorted(returns, reverse=True)
    worst_case = 1.0
    for value in (value for value in best if value < 0):
        worst_case *= 1 + value
    # No order is worse than every loss in a row, and losses always cost at least the largest one.
    assert drawdowns[0] >= 8 - 1e-9 and drawdowns[-1] <= (1 - worst_case) * 100 + 1e-9
    assert drawdowns[0] < drawdowns[-1]


def test_position_sold_in_parts_is_one_trade():
    parts = [
        SimpleNamespace(side="BUY", notional="1000", fee="0", units="2"),
        SimpleNamespace(side="SELL", notional="450", fee="0", units="1"),
        SimpleNamespace(side="SELL", notional="650", fee="0", units="1"),
    ]
    assert robustness.trade_returns(parts) == pytest.approx([0.1])


def test_more_trials_deflate_the_sharpe():
    returns = [current / previous - 1 for previous, current in zip(curve(0.001), curve(0.001)[1:])]
    single = robustness.deflated_sharpe(returns, 1, 0.0)
    assert 0.5 < single < 1
    few = robustness.deflated_sharpe(returns, 10, 0.004)
    many = robustness.deflated_sharpe(returns, 1000, 0.004)
    assert many < few < single
    # Identical trial results carry no selection bias.
    assert robustness.deflated_sharpe(returns, 1000, 0.0) == single


def test_walk_forward_reports_trial_variance_and_robustness():
    from decimal import Decimal
    from backend.schemas import WalkForwardRequest
    from backend.tests.test_walk_forward import COSTS, bars
    from backend.walk_forward import walk_forward

    random = Random(3)
    closes = [100.0]
    for _ in range(399):
        closes.append(round(closes[-1] * (1 + random.gauss(0.0005, 0.02)), 2))
    search = WalkForwardRequest(train_bars=120, test_bars=40, grid={"fast": [3, 5, 8], "slow": [15, 25]})
    result = walk_forward(
        bars(closes), strategy="sma_cross", params={"fast": 3, "slow": 15},
        search=search, interval="1h", **COSTS,
    )
    report = result.walk_forward
    assert Decimal(report.sharpe_variance) > 0
    found = robustness.analyse(
        [float(point.equity) for point in result.equity_curve], result.fills, 8760,
        trials=report.combinations, trial_variance=float(report.sharpe_variance),
    )
    plain = robustness.analyse([float(point.equity) for point in result.equity_curve], result.fills, 8760)
    assert found.trials == 6 and plain.trials == 1
    assert float(found.deflated_sharpe) < float(plain.deflated_sharpe)
