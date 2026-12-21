"""Short-BTC hedge overlay on the rotation backtest (design/short-hedge §6).

The hedge is a separate short ledger: it opens only in a bad regime with no
longs open, closes on a stop or a regime reclaim, and accrues real funding
prints while open. These tests use small synthetic series (regime_sma=5) so
each rule can be checked bar by bar.
"""
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from pydantic import ValidationError

from backend.rotation import simulate_rotation, walk_forward_rotation
from backend.schemas import HedgeConfig, RotationRequest, WalkForwardRequest

START = datetime(2024, 1, 1, tzinfo=timezone.utc)
CAPITAL = Decimal("10000")
SYMBOLS = ["BTCUSDT", "ETHUSDT", "BNBUSDT"]


def ohlc(rows):
    """Bars from explicit (open, high, low, close) tuples."""
    out = []
    for index, (opened, high, low, close) in enumerate(rows):
        out.append({
            "open_ts": START + timedelta(days=index),
            "open": Decimal(str(opened)),
            "high": Decimal(str(high)),
            "low": Decimal(str(low)),
            "close": Decimal(str(close)),
            "volume": Decimal("10"),
        })
    return out


def closes_to_rows(closes, spread=1):
    rows = []
    for index, close in enumerate(closes):
        opened = closes[max(index - 1, 0)]
        rows.append((
            opened,
            max(opened, close) + spread,
            min(opened, close) - spread,
            close,
        ))
    return rows


def bearish_series(closes, others=50):
    """BTC follows `closes`; the other symbols stay flat (never selected)."""
    return {
        "BTCUSDT": ohlc(closes_to_rows(closes)),
        "ETHUSDT": ohlc(closes_to_rows([others] * len(closes))),
        "BNBUSDT": ohlc(closes_to_rows([others] * len(closes))),
    }


def funding(n, rate):
    """One funding print per bar at the given rate (sign is what matters)."""
    return [[(index, rate)] for index in range(n)]


def request(**overrides):
    hedge = overrides.pop("hedge", None)
    regime_sma = overrides.pop("regime_sma", 5)
    return RotationRequest(
        symbols=SYMBOLS,
        feature="momentum",
        period=2,
        direction="high",
        top_k=1,
        rebalance_bars=1,
        absolute_filter=True,
        regime_sma=regime_sma,
        hedge=hedge,
        **overrides,
    )


def hedge_request(**overrides):
    base = {
        "enabled": True,
        "hedge_pct": "0.25",
        "hedge_confirm_bars": 3,
        "hedge_stop_pct": "0.10",
        "hedge_symbol": "BTCUSDT",
        "futures_fee_rate": "0.0005",
    }
    base.update(overrides)
    return request(hedge=base)


def simulate(series, rotation, **options):
    costs = {
        "allocation_pct": Decimal("100"),
        "fee_rate": Decimal("0"),
        "starting_capital": CAPITAL,
        "interval": "1d",
        "slippage_bps": Decimal("0"),
    }
    costs.update(options)
    return simulate_rotation(series, rotation=rotation, **costs)


def hedge_fills(result):
    return [fill for fill in result.fills if fill.kind in ("hedge_open", "hedge_close")]


def test_hedge_opens_after_confirm_bars_and_profits_in_a_fall():
    closes = [100] * 6 + [99, 98, 97, 96, 95, 94, 93, 92, 91, 90] + [90] * 10
    series = bearish_series(closes)
    result = simulate(series, hedge_request(), funding_btc=funding(len(closes), "0"))
    opened = [fill for fill in hedge_fills(result) if fill.kind == "hedge_open"]
    assert len(opened) == 1
    # 25% of 10,000 capital, filled at the open after the third bearish close.
    assert Decimal(opened[0].notional) == pytest.approx(Decimal("2500"), abs=Decimal("1"))
    # The flat tail lets SMA5 catch up to the flat price, so the hedge closes
    # on reclaim — with a profit, since BTC fell from ~97 to ~90.
    assert [fill.kind for fill in hedge_fills(result)] == ["hedge_open", "hedge_close"]
    assert result.rotation.hedge_fills == 2
    assert Decimal(result.rotation.hedge_realized_pnl) > 0
    assert Decimal(result.summary.final_equity) > CAPITAL
    assert result.rotation.hedge_bars_open > 0


def test_hedge_does_not_open_short_of_confirm_bars():
    closes = [100] * 6 + [99, 98] + [101, 102, 103, 104, 105, 106, 107, 108]
    series = bearish_series(closes)
    result = simulate(series, hedge_request(), funding_btc=funding(len(closes), "0"))
    assert hedge_fills(result) == []
    assert result.rotation.hedge_fills == 0


def test_hedge_closes_on_regime_reclaim():
    closes = (
        [100] * 6 + [99, 98, 97, 96, 95, 94, 93, 92, 91, 90]
        + [90] * 5 + [95, 100, 105, 110]
    )
    series = bearish_series(closes)
    result = simulate(series, hedge_request(), funding_btc=funding(len(closes), "0"))
    kinds = [fill.kind for fill in hedge_fills(result)]
    assert kinds == ["hedge_open", "hedge_close"]
    # The short gained while BTC fell from ~97 to ~90.
    assert Decimal(result.rotation.hedge_realized_pnl) > 0


def test_hedge_stop_cuts_on_a_spike():
    rows = closes_to_rows([100] * 6 + [99, 98, 97, 96, 95, 94, 93, 92])
    # Spike bar: high 13% above the ~97 entry, close 108; next open 108.
    rows.append((92, 110, 90, 108))
    rows.append((108, 109, 107, 108))
    rows.append((108, 109, 107, 108))
    series = {
        "BTCUSDT": ohlc(rows),
        "ETHUSDT": ohlc(closes_to_rows([50] * len(rows))),
        "BNBUSDT": ohlc(closes_to_rows([50] * len(rows))),
    }
    result = simulate(series, hedge_request(), funding_btc=funding(len(rows), "0"))
    kinds = [fill.kind for fill in hedge_fills(result)]
    assert kinds == ["hedge_open", "hedge_close"]
    # Stopped out above the entry: a loss, and the excursion saw the spike.
    assert Decimal(result.rotation.hedge_realized_pnl) < 0
    assert Decimal(result.rotation.hedge_max_adverse_excursion_pct) >= Decimal("10")


def test_hedge_funding_sign_follows_the_prints():
    closes = [100] * 6 + [99, 98, 97, 96, 95, 94, 93, 92, 91, 90] + [90] * 10
    series = bearish_series(closes)
    positive = simulate(series, hedge_request(), funding_btc=funding(len(closes), "0.001"))
    assert Decimal(positive.rotation.hedge_funding_pnl) > 0
    negative = simulate(series, hedge_request(), funding_btc=funding(len(closes), "-0.001"))
    assert Decimal(negative.rotation.hedge_funding_pnl) < 0
    assert Decimal(positive.rotation.hedge_funding_pnl) == pytest.approx(
        -Decimal(negative.rotation.hedge_funding_pnl), abs=Decimal("0.01"),
    )


def test_hedge_charges_the_futures_fee_not_the_spot_fee():
    closes = [100] * 6 + [99, 98, 97, 96, 95, 94, 93, 92, 91, 90] + [90] * 10
    series = bearish_series(closes)
    result = simulate(
        series, hedge_request(), funding_btc=funding(len(closes), "0"),
        fee_rate=Decimal("0.001"),
    )
    opened = [fill for fill in hedge_fills(result) if fill.kind == "hedge_open"][0]
    assert Decimal(opened.fee) == pytest.approx(
        Decimal(opened.notional) * Decimal("0.0005"), abs=Decimal("0.01"),
    )


def test_hedge_never_holds_alongside_longs():
    # Bull run first (longs open), then a bear turn (longs sold, hedge opens).
    closes = (
        [100, 102, 104, 106, 108, 110, 112, 114, 116, 118, 120, 122, 124, 126, 128, 130]
        + [128, 126, 124, 122, 120, 118, 116, 114, 112, 110, 108, 106, 104, 102, 100]
        + [100] * 5
    )
    series = {
        "BTCUSDT": ohlc(closes_to_rows(closes)),
        "ETHUSDT": ohlc(closes_to_rows([c / 2 for c in closes])),
        "BNBUSDT": ohlc(closes_to_rows([50] * len(closes))),
    }
    result = simulate(series, hedge_request(), funding_btc=funding(len(closes), "0"))
    opened = [fill for fill in hedge_fills(result) if fill.kind == "hedge_open"]
    assert opened
    open_time = opened[0].fill_time
    # Every long fill (open or close) happened at or before the hedge opened:
    # no long was ever held while the short was open.
    assert all(
        fill.fill_time <= open_time
        for fill in result.fills
        if fill.kind in ("signal", "rebalance")
    )
    assert Decimal(result.summary.final_position_units) == 0


def test_hedge_notional_never_exceeds_half_the_equity():
    closes = [100] * 6 + [99, 98, 97, 96, 95, 94, 93, 92, 91, 90] + [90] * 10
    series = bearish_series(closes)
    result = simulate(
        series, hedge_request(hedge_pct="0.5"), funding_btc=funding(len(closes), "0"),
    )
    opened = [fill for fill in hedge_fills(result) if fill.kind == "hedge_open"][0]
    assert Decimal(opened.notional) == pytest.approx(Decimal("5000"), abs=Decimal("1"))


def test_hedge_schema_rejects_over_half_and_missing_regime():
    with pytest.raises(ValidationError):
        hedge_request(hedge_pct="0.6")
    with pytest.raises(ValidationError):
        request(hedge={"enabled": True}, regime_sma=None)
    # Disabled hedge without a regime filter is fine (it does nothing).
    assert request(hedge={"enabled": False}, regime_sma=None).hedge.enabled is False


def test_hedge_requires_funding_data():
    closes = [100] * 6 + [99, 98, 97, 96, 95, 94, 93, 92, 91, 90] + [90] * 10
    series = bearish_series(closes)
    with pytest.raises(ValueError, match="hedge requires funding data"):
        simulate(series, hedge_request())
    with pytest.raises(ValueError, match="funding series must match"):
        simulate(series, hedge_request(), funding_btc=[[]] * 3)


def _trend_series(start_price, end_price, count=600):
    closes = [
        start_price + (end_price - start_price) * index / (count - 1)
        for index in range(count)
    ]
    return {
        "BTCUSDT": ohlc(closes_to_rows([round(value, 4) for value in closes])),
        "ETHUSDT": ohlc(closes_to_rows([50] * count)),
        "BNBUSDT": ohlc(closes_to_rows([50] * count)),
    }


def _walk_forward(series, rotation, grid=None):
    return walk_forward_rotation(
        series,
        rotation=rotation,
        search=WalkForwardRequest(
            train_bars=300, test_bars=100, objective="sharpe",
            grid=grid if grid is not None else {"period": [60]},
        ),
        interval="1d",
        funding_btc=funding(len(series["BTCUSDT"]), "0"),
        allocation_pct=Decimal("100"),
        fee_rate=Decimal("0.001"),
        starting_capital=CAPITAL,
        slippage_bps=Decimal("5"),
    )


def test_walk_forward_flat_bear_folds_flip_profitable_with_hedge():
    series = _trend_series(100, 70)
    base = RotationRequest(
        symbols=SYMBOLS, feature="momentum", period=60, direction="high",
        top_k=2, rebalance_bars=7, absolute_filter=True, regime_sma=200,
    )
    control = _walk_forward(series, base)
    assert control.walk_forward.profitable_folds == 0
    assert all(
        Decimal(fold.out_of_sample.return_pct) == 0 for fold in control.walk_forward.folds
    )
    assert control.walk_forward.out_of_sample_sharpe is None
    hedged = _walk_forward(series, base.model_copy(update={
        "hedge": HedgeConfig(
            enabled=True, hedge_pct=Decimal("0.5"), hedge_confirm_bars=1,
            hedge_stop_pct=Decimal("0.10"), hedge_symbol="BTCUSDT",
            futures_fee_rate=Decimal("0.0005"),
        ),
    }))
    assert hedged.walk_forward.profitable_folds == 3
    assert Decimal(hedged.walk_forward.out_of_sample_sharpe) > 0


def test_walk_forward_bull_run_is_unchanged_by_the_hedge():
    series = _trend_series(70, 100)
    base = RotationRequest(
        symbols=SYMBOLS, feature="momentum", period=60, direction="high",
        top_k=2, rebalance_bars=7, absolute_filter=True, regime_sma=200,
    )
    control = _walk_forward(series, base)
    hedged = _walk_forward(series, base.model_copy(update={
        "hedge": HedgeConfig(
            enabled=True, hedge_pct=Decimal("0.5"), hedge_confirm_bars=1,
            hedge_stop_pct=Decimal("0.10"), hedge_symbol="BTCUSDT",
            futures_fee_rate=Decimal("0.0005"),
        ),
    }))
    assert hedged.rotation.hedge_fills == 0
    assert hedged.walk_forward.out_of_sample_sharpe == control.walk_forward.out_of_sample_sharpe
    assert hedged.summary.final_equity == control.summary.final_equity


# ---------------------------------------------------------------------------
# Round 5: revised hedge exits (trailing stop, partial close, overlay,
# tighter stop). See docs/research-deflated-sharpe-plan-round5.md.
# ---------------------------------------------------------------------------


def exit_request(**hedge_overrides):
    """Hedge request with regime_sma=20 and confirm 1, so a rally stays
    below the slow SMA and only the exit rule under test can close the
    short."""
    base = {
        "enabled": True,
        "hedge_pct": "0.25",
        "hedge_confirm_bars": 1,
        "hedge_stop_pct": "0.10",
        "hedge_symbol": "BTCUSDT",
        "futures_fee_rate": "0.0005",
    }
    base.update(hedge_overrides)
    return request(hedge=base, regime_sma=20)


def _fall_rally_series(rally):
    """Flat 100 top, then a 10-bar fall 97..70, then `rally` closes."""
    closes = [100] * 30 + [97, 94, 91, 88, 85, 82, 79, 76, 73, 70] + rally
    return bearish_series(closes)


def test_trailing_stop_closes_whole_short_on_bounce_from_trough():
    # Trough 70; +10% = 77. The rally reaches 77 while SMA20 is still
    # ~82.65, so reclaim cannot fire first — the close must be trailing.
    series = _fall_rally_series([71, 72, 73, 74, 75, 76, 77, 85, 95, 105])
    result = simulate(
        series,
        exit_request(hedge_trailing_pct="0.10"),
        funding_btc=funding(len(series["BTCUSDT"]), "0"),
    )
    fills = hedge_fills(result)
    # Entry 97 (filled at the open after the first bearish close), first
    # exit filled at the open after the 77 close. A reclaim close could not
    # fill at 77 (SMA20 is ~82.65 there) and the stop is far away, so this
    # close is the trailing exit. A new short may re-open at the same bar
    # (the round-4 open rule is unchanged) — the test pins the exit itself,
    # not the later re-open.
    assert fills[0].kind == "hedge_open"
    assert fills[1].kind == "hedge_close"
    assert Decimal(fills[0].price) == Decimal("97")
    assert Decimal(fills[1].price) == Decimal("77")


def test_trailing_stop_does_not_fire_below_the_threshold():
    # Rally tops at 76 < 70 x 1.10 = 77 and stays below SMA20: the short
    # must stay open.
    series = _fall_rally_series([71, 72, 73, 74, 75, 76] + [76] * 3)
    result = simulate(
        series,
        exit_request(hedge_trailing_pct="0.10"),
        funding_btc=funding(len(series["BTCUSDT"]), "0"),
    )
    assert [fill.kind for fill in hedge_fills(result)] == ["hedge_open"]
    assert result.rotation.hedge_bars_open > 0


def test_trailing_partial_close_keeps_half_for_reclaim():
    # Trough 70; +5% = 73.5, first reached at close 74. Half closes there
    # (filled at the next open, 74); the other half must NOT re-fire on the
    # spent trigger — it closes on reclaim at 85 (filled at the next open).
    series = _fall_rally_series([71, 72, 73, 74, 75, 76, 77, 85, 95, 105])
    result = simulate(
        series,
        exit_request(hedge_trailing_pct="0.05", hedge_partial_pct="0.5"),
        funding_btc=funding(len(series["BTCUSDT"]), "0"),
    )
    fills = hedge_fills(result)
    assert [fill.kind for fill in fills] == [
        "hedge_open", "hedge_close", "hedge_close",
    ]
    opened = Decimal(fills[0].units)
    assert Decimal(fills[1].units) == pytest.approx(opened / 2, rel=Decimal("0.000001"))
    assert Decimal(fills[2].units) == pytest.approx(opened / 2, rel=Decimal("0.000001"))
    assert Decimal(fills[1].price) == Decimal("74")
    assert Decimal(fills[2].price) == Decimal("85")
    assert Decimal(result.rotation.hedge_realized_pnl) > 0


def test_overlay_longs_open_while_hedge_is_open():
    # BTC falls 100 -> 80 and stays there, below SMA20 the whole time.
    # ETH is flat, then rises while BTC is still bearish.
    btc_closes = [100] * 25 + [98, 96, 94, 92, 90, 88, 86, 84, 82, 80] + [80] * 16
    eth_closes = [50] * 35 + [51, 52, 53, 54, 55, 56, 57, 58] + [58] * 8
    series = {
        "BTCUSDT": ohlc(closes_to_rows(btc_closes)),
        "ETHUSDT": ohlc(closes_to_rows(eth_closes)),
        "BNBUSDT": ohlc(closes_to_rows([50] * len(btc_closes))),
    }
    funding_btc = funding(len(btc_closes), "0")
    control = simulate(series, exit_request(), funding_btc=funding_btc)
    assert not [
        fill for fill in control.fills if fill.kind in ("signal", "rebalance")
    ]
    overlay = simulate(
        series,
        exit_request(hedge_allow_longs=True),
        funding_btc=funding_btc,
    )
    opened = [fill for fill in hedge_fills(overlay) if fill.kind == "hedge_open"]
    assert opened
    buys = [
        fill for fill in overlay.fills
        if fill.kind in ("signal", "rebalance") and fill.side == "BUY"
    ]
    assert buys
    # A long was bought while the short was still open, and the short had
    # not closed before that buy.
    assert min(fill.fill_time for fill in buys) > opened[0].fill_time
    closes = [fill for fill in hedge_fills(overlay) if fill.kind == "hedge_close"]
    assert all(fill.fill_time > min(f.fill_time for f in buys) for fill in closes)


def test_stop_five_percent_cuts_where_ten_percent_does_not():
    rows = closes_to_rows([100] * 6 + [99, 98, 97, 96, 95, 94, 93, 92])
    # Spike bar: high 103 clears a 5% stop on the ~97 entry (101.85) but
    # not a 10% stop (106.70); the close comes back to 93, below SMA5, so
    # no reclaim fires either.
    rows.append((92, 103, 90, 93))
    rows.append((93, 94, 92, 93))
    series = {
        "BTCUSDT": ohlc(rows),
        "ETHUSDT": ohlc(closes_to_rows([50] * len(rows))),
        "BNBUSDT": ohlc(closes_to_rows([50] * len(rows))),
    }
    funding_btc = funding(len(rows), "0")
    tight = simulate(
        series, hedge_request(hedge_stop_pct="0.05"), funding_btc=funding_btc,
    )
    tight_fills = hedge_fills(tight)
    # The 5% stop fires on the spike bar (filled at the next open, 93).
    # Reclaim cannot explain this close (93 < SMA5 ~93.4), and a new short
    # may re-open at the same bar under the unchanged round-4 open rule.
    assert tight_fills[0].kind == "hedge_open"
    assert tight_fills[1].kind == "hedge_close"
    assert Decimal(tight.rotation.hedge_max_adverse_excursion_pct) >= Decimal("5")
    assert Decimal(tight_fills[1].price) == Decimal("93")
    wide = simulate(series, hedge_request(), funding_btc=funding_btc)
    assert [fill.kind for fill in hedge_fills(wide)] == ["hedge_open"]


def test_hedge_exit_schema_validation():
    with pytest.raises(ValidationError):
        hedge_request(hedge_partial_pct="0.5")
    with pytest.raises(ValidationError):
        hedge_request(hedge_trailing_pct="0")
    with pytest.raises(ValidationError):
        hedge_request(hedge_trailing_pct="-0.05")
    with pytest.raises(ValidationError):
        hedge_request(hedge_trailing_pct="0.05", hedge_partial_pct="1")
    with pytest.raises(ValidationError):
        hedge_request(hedge_trailing_pct="0.05", hedge_partial_pct="0")
    assert hedge_request(hedge_trailing_pct="0.10").hedge.hedge_trailing_pct == Decimal(
        "0.10"
    )
    assert hedge_request(
        hedge_trailing_pct="0.05", hedge_partial_pct="0.5"
    ).hedge.hedge_partial_pct == Decimal("0.5")
    assert hedge_request(hedge_allow_longs=True).hedge.hedge_allow_longs is True


def test_overlay_never_drives_cash_negative():
    """Regression test for the I3 crash (2026-12-10): with the overlay, longs
    can be fully invested while a hedge is open, and the hedge's funding
    prints / close loss then drove the shared cash pool negative (cash
    -0.07, then -58.96 at a hedge close). The engine reserves the open
    hedge's notional (1x isolated margin) from long-buy budgets, so cash
    never goes below zero."""
    btc_rows = closes_to_rows(
        [100] * 25 + [98, 96, 94, 92, 90, 88, 86, 84, 82, 80] + [80] * 10
    )
    # Spike bar: high 110 clears the 10% stop on the ~98 entry; the close
    # comes back to 105, so the short closes at a loss.
    btc_rows.append((80, 110, 79, 105))
    btc_rows.append((105, 106, 104, 105))
    btc_rows.append((105, 106, 104, 105))
    eth_closes = [50] * 35 + [51, 52, 53, 54, 55, 56, 57, 58, 59, 60] + [60] * 3
    series = {
        "BTCUSDT": ohlc(btc_rows),
        "ETHUSDT": ohlc(closes_to_rows(eth_closes)),
        "BNBUSDT": ohlc(closes_to_rows([50] * len(btc_rows))),
    }
    result = simulate(
        series,
        exit_request(hedge_allow_longs=True),
        funding_btc=funding(len(btc_rows), "-0.001"),
    )
    # The overlay really bought longs while the short was open, and the
    # short closed at a loss on the spike — the exact path that crashed.
    buys = [
        fill for fill in result.fills
        if fill.kind in ("signal", "rebalance") and fill.side == "BUY"
    ]
    assert buys
    assert Decimal(result.rotation.hedge_realized_pnl) < 0
    assert all(Decimal(fill.cash_after) >= 0 for fill in result.fills)
    assert all(Decimal(point.cash) >= 0 for point in result.equity_curve)
    assert Decimal(result.summary.final_equity) > 0


# ---------------------------------------------------------------------------
# Round 6: long-leg period grid [20, 60] reopened for hedge candidates.
# See docs/research-deflated-sharpe-plan-round6.md. The engine already
# supports a multi-value period grid with a hedge (it prepares every grid
# period, picks the best per fold, and computes sharpe_variance from the
# grid); these tests pin that behaviour so the runner's grid change cannot
# silently collapse back to a frozen period.
# ---------------------------------------------------------------------------


def _rise_then_fall_series():
    """BTC rises 70 -> 130 over 300 bars, then falls 130 -> 70 over 300
    bars. The two grid periods give different in-sample Sharpes on this
    series, so the run's sharpe_variance is genuinely non-zero."""
    up = [70 + 60 * index / 299 for index in range(300)]
    down = [130 - 60 * index / 299 for index in range(300)]
    closes = [round(value, 4) for value in up + down]
    return {
        "BTCUSDT": ohlc(closes_to_rows(closes)),
        "ETHUSDT": ohlc(closes_to_rows([50] * 600)),
        "BNBUSDT": ohlc(closes_to_rows([50] * 600)),
    }


def _hedged_rotation():
    return RotationRequest(
        symbols=SYMBOLS, feature="momentum", period=60, direction="high",
        top_k=2, rebalance_bars=7, absolute_filter=True, regime_sma=200,
        hedge=HedgeConfig(
            enabled=True, hedge_pct=Decimal("0.25"), hedge_confirm_bars=1,
            hedge_stop_pct=Decimal("0.10"), hedge_symbol="BTCUSDT",
            futures_fee_rate=Decimal("0.0005"),
        ),
    )


def test_walk_forward_hedge_with_period_grid():
    """Round 6: a hedge candidate on grid [20, 60] runs the full
    walk-forward, tries both combinations, and records a trial variance
    computed from the real grid (not 0, not a proxy)."""
    result = _walk_forward(
        _rise_then_fall_series(), _hedged_rotation(), grid={"period": [20, 60]},
    )
    report = result.walk_forward
    assert report.combinations == 2
    assert Decimal(report.sharpe_variance) > 0
    assert all(fold.params["period"] in (20, 60) for fold in report.folds)
    # The hedge still opens while the grid is searched (it stays open to
    # the end of this falling series, so realized P&L is 0 — the position
    # is unrealized — but bars_open proves it was held).
    assert result.rotation.hedge_fills > 0
    assert result.rotation.hedge_bars_open > 0
    assert Decimal(report.out_of_sample_sharpe) > 0


def test_walk_forward_hedge_frozen_period_has_zero_grid_variance():
    """Control for the test above: the round-4/5 frozen grid [60] has one
    combination, so its own sharpe_variance is 0 by construction — the
    reason rounds 4-5 needed the R2b proxy, and round 6 does not."""
    result = _walk_forward(
        _rise_then_fall_series(), _hedged_rotation(), grid={"period": [60]},
    )
    assert result.walk_forward.combinations == 1
    assert Decimal(result.walk_forward.sharpe_variance) == 0


def test_period_switch_mid_run_with_hedge_open():
    """Round 6: the OOS run switches the long-leg period per fold while
    hedge state carries across the switch. Switching the period mid-run
    must not corrupt the hedge ledger or the cash pool, and the switch
    must actually be honoured (different fills/equity from a fixed
    period-2 run). The series has BTC falling then recovering while ETH
    spikes and fades in the recovery, so period 2 and period 5 select
    different symbols at different bars. (A hedge cannot stay open past
    a reclaim — it closes on the reclaim bar — so the fold-boundary
    carry is exercised by the walk-forward test above, where the short
    opened in the fall stays open across fold boundaries.)"""
    btc = (
        [100] * 10 + [99 - index for index in range(30)]
        + [71 + index for index in range(5)] + [76 + index for index in range(2)]
        + [78 + index for index in range(20)] + [98] * 3 + [100] * 20
    )
    eth = (
        [50] * 10 + [50 + index for index in range(30)] + [80] * 5 + [88, 96]
        + [96 - 1.3 * index for index in range(1, 21)] + [70] * 3 + [70] * 20
    )
    series = {
        "BTCUSDT": ohlc(closes_to_rows([round(value, 4) for value in btc])),
        "ETHUSDT": ohlc(closes_to_rows([round(value, 4) for value in eth])),
        "BNBUSDT": ohlc(closes_to_rows([50] * 90)),
    }
    short = {"period": 2, "rebalance_bars": 1, "top_k": 1}
    long = {"period": 5, "rebalance_bars": 1, "top_k": 1}
    switched = simulate(
        series, hedge_request(hedge_confirm_bars=1),
        funding_btc=funding(90, "0"),
        params_at=lambda index: short if index < 48 else long,
    )
    assert [fill.kind for fill in hedge_fills(switched)] == [
        "hedge_open", "hedge_close",
    ]
    assert all(Decimal(fill.cash_after) >= 0 for fill in switched.fills)
    assert all(Decimal(point.cash) >= 0 for point in switched.equity_curve)
    assert Decimal(switched.summary.final_equity) > 0
    # The switch has a real effect: the same run with a fixed period 2
    # ends at a different equity with different long fills.
    fixed = simulate(
        series, hedge_request(hedge_confirm_bars=1),
        funding_btc=funding(90, "0"),
    )
    assert switched.summary.final_equity != fixed.summary.final_equity


def test_walk_forward_folds_carry_their_own_hedge_funding():
    series = _trend_series(100, 70)
    rotation = RotationRequest(
        symbols=SYMBOLS, feature="momentum", period=60, direction="high",
        top_k=2, rebalance_bars=7, absolute_filter=True, regime_sma=200,
        hedge=HedgeConfig(
            enabled=True, hedge_pct=Decimal("0.5"), hedge_confirm_bars=1,
            hedge_stop_pct=Decimal("0.10"), hedge_symbol="BTCUSDT",
            futures_fee_rate=Decimal("0.0005"),
        ),
    )
    result = walk_forward_rotation(
        series, rotation=rotation,
        search=WalkForwardRequest(train_bars=300, test_bars=100, objective="sharpe", grid={"period": [60]}),
        interval="1d", funding_btc=funding(len(series["BTCUSDT"]), "0.0001"),
        allocation_pct=Decimal("100"), fee_rate=Decimal("0.001"), starting_capital=CAPITAL,
        slippage_bps=Decimal("5"),
    )
    folds = [fold.out_of_sample for fold in result.walk_forward.folds]
    funding_total = sum(Decimal(fold.funding_pnl) for fold in folds)
    assert funding_total > 0
    assert abs(funding_total - Decimal(result.rotation.hedge_funding_pnl)) < Decimal("0.0001")
    assert abs(
        sum(Decimal(fold.fees) for fold in folds) - Decimal(result.summary.total_fees)
    ) < Decimal("0.0001")
    assert sum(fold.fills for fold in folds) == len(result.fills)
