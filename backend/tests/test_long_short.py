import math

import numpy as np
import pytest

from backend import long_short
from backend.long_short import Book, Market

FREE = Book(top_k=1, bottom_k=1, gross=1.0, min_symbols=2, fee_rate=0.0, slippage_bps=0.0, starting_capital=1000.0)


def market(closes, scores=None, funding=None, highs=None, opens=None):
    closes = np.asarray(closes, dtype=float)
    bars, count = closes.shape
    opens = closes.copy() if opens is None else np.asarray(opens, dtype=float)
    return Market(
        symbols=tuple(f"S{index}USDT" for index in range(count)),
        times=tuple(range(bars)),
        opens=opens,
        highs=np.maximum(opens, closes) if highs is None else np.asarray(highs, dtype=float),
        closes=closes,
        scores=np.tile(np.arange(count, dtype=float)[::-1], (bars, 1)) if scores is None else np.asarray(scores, float),
        funding=np.zeros((bars, count)) if funding is None else np.asarray(funding, dtype=float),
        quote_volume=np.full((bars, count), 1e6),
    )


def once(_index):
    return _index == 0


def test_short_leg_earns_a_falling_price():
    # S0 ranks long, S1 short; S1 falls 10% while S0 is flat: half the equity short gains 5%.
    data = market([[100, 100], [100, 100], [100, 90]])
    sim = long_short.simulate(data, FREE, start=0, end=3, rebalance_at=once)
    assert sim.equities[0] == 1000
    assert sim.equities[2] == pytest.approx(1050)
    assert [(fill["symbol"], fill["side"]) for fill in sim.fills] == [("S0USDT", "BUY"), ("S1USDT", "SELL")]


def test_funding_is_paid_by_longs_and_received_by_shorts():
    funding = [[0, 0], [0.001, 0.001], [0, 0.002]]
    sim = long_short.simulate(market([[100, 100]] * 3, funding=funding), FREE, start=0, end=3, rebalance_at=once)
    # Bar 1: long pays 500 x 0.001 and the short receives the same (net 0, no event). Bar 2: short only.
    assert sim.funding_events == [(2, pytest.approx(1.0))]
    assert sim.equities[-1] == pytest.approx(1001)


def test_missing_funding_print_is_counted_not_imputed():
    funding = [[0, 0], [math.nan, 0.001], [0, 0]]
    sim = long_short.simulate(market([[100, 100]] * 3, funding=funding), FREE, start=0, end=3, rebalance_at=once)
    assert sim.missing_funding == 1
    assert sim.equities[-1] == pytest.approx(1000.5)


def test_rebalance_restores_dollar_neutral_weights():
    data = market([[100, 100], [100, 100], [150, 100], [150, 100], [150, 100]])
    sim = long_short.simulate(data, FREE, start=0, end=5, rebalance_at=lambda index: index in (0, 2))
    # Long S0 gains 50% of 500 = +250; the rebalance at bar 3 open sizes each leg at 1250 / 2.
    assert sim.equities[2] == pytest.approx(1250)
    second = [fill for fill in sim.fills if fill["time"] == 3]
    assert {fill["symbol"]: fill["side"] for fill in second} == {"S0USDT": "SELL", "S1USDT": "SELL"}
    assert sum(fill["notional"] for fill in second) == pytest.approx(125 + 125)
    long_value = 5 * 150 - second[0]["quantity"] * 150
    short_value = (5 + second[1]["quantity"]) * 100
    assert long_value == pytest.approx(625) and short_value == pytest.approx(625)


def test_decision_uses_the_signal_bar_and_trades_next_open():
    base = market([[100, 100], [100, 100], [110, 90], [120, 80]])
    flipped_later = market(base.closes, scores=[[1, 0], [0, 1], [0, 1], [0, 1]])
    first = long_short.simulate(base, FREE, start=0, end=4, rebalance_at=once)
    second = long_short.simulate(flipped_later, FREE, start=0, end=4, rebalance_at=once)
    assert first.equities == second.equities
    assert first.fills[0]["time"] == 1
    future = market(np.vstack([base.closes[:2], [[10, 500], [10, 500]]]))
    assert long_short.simulate(future, FREE, start=0, end=4, rebalance_at=once).equities[:2] == first.equities[:2]


def test_fee_and_slippage_are_charged_per_fill():
    book = Book(top_k=1, bottom_k=1, min_symbols=2, fee_rate=0.001, slippage_bps=5, starting_capital=1000.0)
    sim = long_short.simulate(market([[100, 100]] * 2), book, start=0, end=2, rebalance_at=once)
    buy, sell = sim.fills
    assert buy["price"] == pytest.approx(100.05) and sell["price"] == pytest.approx(99.95)
    assert buy["fee"] == pytest.approx(0.50025) and sell["fee"] == pytest.approx(0.49975)
    assert buy["slippage"] == pytest.approx(0.25) and sell["slippage"] == pytest.approx(0.25)
    assert sim.equities[-1] == pytest.approx(1000 - 1 - 0.5)


def test_short_is_liquidated_at_twice_its_entry_for_its_margin():
    closes = [[100, 100], [100, 100], [100, 150]]
    highs = [[100, 100], [100, 100], [100, 250]]
    sim = long_short.simulate(market(closes, highs=highs), FREE, start=0, end=3, rebalance_at=once)
    assert sim.liquidations == [{"time": 2, "symbol": "S1USDT", "price": 200}]
    assert sim.equities[-1] == pytest.approx(500)


def test_too_few_symbols_stays_flat():
    book = Book(top_k=1, bottom_k=1, min_symbols=3, fee_rate=0, slippage_bps=0, starting_capital=1000.0)
    sim = long_short.simulate(market([[100, 100], [100, 100], [200, 50]]), book, start=0, end=3, rebalance_at=once)
    assert sim.fills == [] and sim.equities == [1000, 1000, 1000]
    # A NaN score leaves the symbol out of the count.
    weights = long_short.targets(np.array([1.0, math.nan, 0.0]), np.ones(3, dtype=bool), book)
    assert weights.tolist() == [0.0, 0.0, 0.0]


def test_walk_forward_picks_a_rebalance_per_fold_and_reports_costs():
    rng = np.random.default_rng(7)
    bars, count = 120, 4
    closes = 100 * np.cumprod(1 + rng.normal(0, 0.02, (bars, count)), axis=0)
    data = market(closes, scores=rng.normal(size=(bars, count)), funding=np.full((bars, count), 0.0001))
    book = Book(top_k=1, bottom_k=1, min_symbols=4, fee_rate=0.001, slippage_bps=5, starting_capital=10_000.0)
    report = long_short.walk_forward(data, book, rebalance_grid=[2, 5], train_bars=40, test_bars=20, trials=3)
    assert len(report["folds"]) == 4
    assert {fold["rebalance_bars"] for fold in report["folds"]} <= {2, 5}
    assert sum(fold["fills"] for fold in report["folds"]) == report["fills"]
    assert all(fold["fees"] > 0 and fold["turnover"] > 0 for fold in report["folds"])
    assert report["verdict"] in {"good", "weak", "bad"}
    assert report["capacity_at_10k"]["share"] == pytest.approx(0.5 * 10_000 / 1e6)


def test_composite_scores_rank_low_volatility_high():
    rng = np.random.default_rng(3)
    series = {}
    for symbol, scale in (("CALMUSDT", 0.005), ("WILDUSDT", 0.05), ("MIDUSDT", 0.02)):
        closes = 100 * np.cumprod(1 + rng.normal(0, scale, 60))
        series[symbol] = [{"open": str(c), "high": str(c * 1.001), "low": str(c * 0.999), "close": str(c),
                           "volume": "1"} for c in closes]
    from backend.schemas import CompositeComponent
    scores = long_short.composite_scores(series, [CompositeComponent(feature="volatility", period=20, direction="low")])
    assert scores["CALMUSDT"][-1] > scores["MIDUSDT"][-1] > scores["WILDUSDT"][-1]


def test_short_past_its_limit_after_a_missing_bar_is_liquidated_before_the_rebalance():
    nan = math.nan
    closes = [[100, 100], [100, 100], [nan, nan], [100, 300]]
    sim = long_short.simulate(market(closes), FREE, start=0, end=4, rebalance_at=lambda index: index in (0, 2))
    assert sim.liquidations == [{"time": 3, "symbol": "S1USDT", "price": 200}]
    # The short is gone before the rebalance, so it is re-opened (SELL), never covered (BUY) at 300.
    assert [fill["side"] for fill in sim.fills if fill["time"] == 3 and fill["symbol"] == "S1USDT"] == ["SELL"]
