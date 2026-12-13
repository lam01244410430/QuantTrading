"""Policy v2 offline breadth/cap enforcement (plan v3 §7.2.9, draft step-1b §5).

Covers the narrow `backend/rotation.py` fix behind
`RotationRequest.enforce_policy_caps`: breadth >= 8 at the anchor and every
rebalance, and post-fill cap reconciliation (45%/symbol, 90% total, 50%
turnover). The same mechanism serves the Q7-B candidate and the R2b-60
comparator through the shared `_simulate_core` path. All series here are
synthetic fixtures; no research numbers are computed.
"""
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from pydantic import ValidationError

from backend.rotation import simulate_rotation, walk_forward_rotation
from backend.schemas import (
    RotationReport,
    RotationRequest,
    WalkForwardRequest,
)

START = datetime(2024, 1, 1, tzinfo=timezone.utc)
CAPITAL = Decimal("10000")
COSTS = {
    "allocation_pct": Decimal("90"),
    "fee_rate": Decimal("0"),
    "starting_capital": CAPITAL,
    "interval": "1d",
    "slippage_bps": Decimal("0"),
}
SYMBOLS10 = [
    "BTCUSDT", "ETHUSDT", "BNBUSDT", "SOLUSDT", "XRPUSDT",
    "DOGEUSDT", "ADAUSDT", "TRXUSDT", "LINKUSDT", "AVAXUSDT",
]


def bars(closes, spread=1):
    rows = []
    for index, close in enumerate(closes):
        opened = closes[max(index - 1, 0)]
        rows.append({
            "open_ts": START + timedelta(days=index),
            "open": Decimal(str(opened)),
            "high": Decimal(str(max(opened, close) + spread)),
            "low": Decimal(str(min(opened, close) - spread)),
            "close": Decimal(str(close)),
            "volume": Decimal("10"),
        })
    return rows


def growing(rate, count=120, start=100):
    values = [float(start)]
    for _ in range(count - 1):
        values.append(round(values[-1] * (1 + rate), 4))
    return values


def request10(**overrides):
    return RotationRequest(
        symbols=overrides.pop("symbols", SYMBOLS10),
        feature=overrides.pop("feature", "momentum"),
        period=overrides.pop("period", 2),
        **overrides,
    )


def simulate10(series, rotation=None, **options):
    return simulate_rotation(series, rotation=rotation or request10(), **(COSTS | options))


def _weights_at_fill(result, series, fill_ts):
    """Position weights at next-open marks right after the fills at `fill_ts`."""
    positions = {}
    cash_after = None
    for fill in result.fills:
        if fill.fill_time <= fill_ts:
            quantity = Decimal(fill.units)
            positions[fill.symbol] = positions.get(fill.symbol, Decimal("0")) + (
                quantity if fill.side == "BUY" else -quantity
            )
            cash_after = Decimal(fill.cash_after)
    assert cash_after is not None
    index = next(
        index for index, row in enumerate(series["BTCUSDT"])
        if int(row["open_ts"].timestamp()) == fill_ts
    )
    marks = {symbol: Decimal(rows[index]["open"]) for symbol, rows in series.items()}
    values = {
        symbol: quantity * marks[symbol]
        for symbol, quantity in positions.items() if quantity > 0
    }
    equity = cash_after + sum(values.values(), Decimal("0"))
    weights = {symbol: value / equity for symbol, value in values.items()}
    return weights, sum(values.values(), Decimal("0")) / equity


def test_policy_caps_default_off_and_require_eight_symbols():
    assert request10().enforce_policy_caps is False
    with pytest.raises(ValidationError, match="at least 8 symbols"):
        request10(symbols=["BTCUSDT", "ETHUSDT", "BNBUSDT"], enforce_policy_caps=True)
    report = RotationReport.model_validate({
        "feature": "momentum",
        "period": 20,
        "direction": "high",
        "top_k": 1,
        "absolute_filter": False,
        "regime_sma": None,
        "average_holdings": "1.0000",
        "cash_rebalances": 0,
        "held_rebalances": {"BTCUSDT": 1},
        "last_selection": ["BTCUSDT"],
    })
    assert report.policy_caps_enforced is False
    assert report.gate_eligible is None
    assert report.breadth_skip_reasons == []


def _gap_closes(start, rate, count=120):
    """Grow, then flat for bars 60..89, then grow again (spread-0 bars)."""
    values = [float(start)]
    for _ in range(59):
        values.append(round(values[-1] * (1 + rate), 4))
    flat_value = values[-1]
    values.extend([flat_value] * 30)
    for _ in range(30):
        values.append(round(values[-1] * (1 + rate), 4))
    assert len(values) == count
    return values


def test_breadth_short_rebalance_is_skipped_and_positions_held():
    series = {}
    for symbol, rate, start in (
        ("BTCUSDT", 0.012, 100), ("ETHUSDT", 0.010, 80), ("BNBUSDT", 0.008, 150),
        ("SOLUSDT", 0.006, 60), ("XRPUSDT", 0.004, 40), ("DOGEUSDT", 0.002, 20),
        ("ADAUSDT", 0.001, 30),
    ):
        series[symbol] = bars(growing(rate, start=start))
    for symbol, start in (("TRXUSDT", 90), ("LINKUSDT", 70), ("AVAXUSDT", 50)):
        # Spread 0: the flat window has high == low, so range_position is
        # None there and breadth drops to 7.
        series[symbol] = bars(_gap_closes(start, 0.009), spread=0)
    rotation = request10(
        feature="composite",
        period=None,
        composite={
            "components": [{"feature": "range_position", "period": 2}],
            "weighting": "equal",
        },
        top_k=2,
        rebalance_bars=1,
        enforce_policy_caps=True,
    )
    result = simulate10(series, rotation)
    report = result.rotation
    assert report.policy_caps_enforced is True
    # Bars 61..89: the three gapped symbols are flat over the whole
    # 2-bar range_position window, so breadth is 7 < 8.
    assert report.breadth_skipped_rebalances == 29
    assert len(report.breadth_skip_reasons) == 29
    assert all("breadth 7 < 8" in reason for reason in report.breadth_skip_reasons)
    skip_start = int((START + timedelta(days=61)).timestamp())
    skip_end = int((START + timedelta(days=89)).timestamp())
    skipped_window = [
        fill for fill in result.fills if skip_start <= fill.signal_time <= skip_end
    ]
    assert not skipped_window
    assert any(fill.signal_time < skip_start for fill in result.fills)
    assert any(fill.signal_time > skip_end for fill in result.fills)
    assert report.gate_eligible is True

    control = simulate10(series, request10(
        feature="composite",
        period=None,
        composite={
            "components": [{"feature": "range_position", "period": 2}],
            "weighting": "equal",
        },
        top_k=2,
        rebalance_bars=1,
    ))
    assert control.rotation.policy_caps_enforced is False
    assert any(
        skip_start <= fill.signal_time <= skip_end for fill in control.fills
    )


def test_breadth_anchor_relaxes_all_defined_requirement():
    series = {}
    for symbol, rate, start in (
        ("BTCUSDT", 0.012, 100), ("ETHUSDT", 0.010, 80), ("BNBUSDT", 0.008, 150),
        ("SOLUSDT", 0.006, 60), ("XRPUSDT", 0.004, 40), ("DOGEUSDT", 0.002, 20),
        ("ADAUSDT", 0.001, 30), ("TRXUSDT", 0.003, 90),
    ):
        series[symbol] = bars(growing(rate, start=start))
    # Two symbols are flat forever with spread 0: their range_position is
    # never defined, so the legacy anchor (all symbols defined) never fires.
    for symbol in ("LINKUSDT", "AVAXUSDT"):
        series[symbol] = bars([100] * 120, spread=0)
    composite = {
        "components": [{"feature": "range_position", "period": 2}],
        "weighting": "equal",
    }
    rotation = request10(
        feature="composite", period=None, composite=composite,
        top_k=2, rebalance_bars=1, enforce_policy_caps=True,
    )
    result = simulate10(series, rotation)
    assert result.rotation.policy_caps_enforced is True
    assert result.fills

    with pytest.raises(ValueError, match="insufficient_data"):
        simulate10(series, request10(
            feature="composite", period=None, composite=composite,
            top_k=2, rebalance_bars=1,
        ))


def _ten_symbol_momentum_series(count=120):
    series = {}
    for symbol, rate, start in (
        ("BTCUSDT", 0.012, 100), ("ETHUSDT", 0.008, 80), ("BNBUSDT", 0.001, 150),
        ("SOLUSDT", 0.001, 60), ("XRPUSDT", 0.001, 40), ("DOGEUSDT", 0.001, 20),
        ("ADAUSDT", 0.001, 30), ("TRXUSDT", 0.001, 90), ("LINKUSDT", 0.001, 70),
        ("AVAXUSDT", 0.001, 50),
    ):
        series[symbol] = bars(growing(rate, count=count, start=start))
    return series


def test_post_fill_cap_breach_is_sold_down_before_buy():
    series = _ten_symbol_momentum_series()
    # BTC gaps +30% overnight: the rebalance at bar 40 fills at open[41].
    gap_open = Decimal(str(series["BTCUSDT"][40]["close"])) * Decimal("1.30")
    series["BTCUSDT"][41]["open"] = gap_open
    series["BTCUSDT"][41]["high"] = max(series["BTCUSDT"][41]["high"], gap_open)
    gap_ts = int(series["BTCUSDT"][41]["open_ts"].timestamp())

    rotation = request10(top_k=2, rebalance_bars=1, enforce_policy_caps=True)
    result = simulate10(series, rotation)
    report = result.rotation
    assert report.policy_caps_enforced is True
    assert report.post_fill_reconciliation_sells >= 1
    assert report.cap_breach_rebalances >= 1
    assert report.gate_eligible is True
    assert report.max_pre_fill_drift_pct is not None
    assert Decimal(report.max_pre_fill_drift_pct) > 0
    weights, total = _weights_at_fill(result, series, gap_ts)
    assert weights["BTCUSDT"] <= Decimal("0.451")
    assert total <= Decimal("0.901")

    control = simulate10(series, request10(top_k=2, rebalance_bars=1))
    assert control.rotation.policy_caps_enforced is False
    assert control.rotation.post_fill_reconciliation_sells == 0
    assert control.rotation.gate_eligible is None
    control_weights, _ = _weights_at_fill(control, series, gap_ts)
    assert control_weights["BTCUSDT"] > Decimal("0.45")


def _swap_series(count=120):
    """BTC/ETH lead, then crash while SOL/XRP surge at bars 39-40."""
    series = {}
    for symbol, start in (
        ("BTCUSDT", 100), ("ETHUSDT", 80), ("BNBUSDT", 150), ("SOLUSDT", 60),
        ("XRPUSDT", 40), ("DOGEUSDT", 20), ("ADAUSDT", 30), ("TRXUSDT", 90),
        ("LINKUSDT", 70), ("AVAXUSDT", 50),
    ):
        closes = [float(start)]
        for index in range(1, count):
            if symbol in ("BTCUSDT", "ETHUSDT"):
                rate = 0.02 if symbol == "BTCUSDT" else 0.015
                if index in (39, 40):
                    rate = -0.30
                elif index > 40:
                    rate = 0.001
            elif symbol in ("SOLUSDT", "XRPUSDT"):
                rate = 0.001
                if index in (39, 40):
                    rate = 0.30
                elif index > 40:
                    rate = 0.001
            else:
                rate = 0.001
            closes.append(round(closes[-1] * (1 + rate), 4))
        series[symbol] = bars(closes)
    return series


def test_turnover_budget_defers_buys_after_full_rotation():
    series = _swap_series()
    rotation = request10(top_k=2, rebalance_bars=1, enforce_policy_caps=True)
    result = simulate10(series, rotation)
    report = result.rotation
    assert report.policy_caps_enforced is True
    # The selection flips at bar 39 (momentum(2) turns on the crash/surge
    # bars); exiting ~90% invested costs more than the 50% turnover budget,
    # so no BUY may land on that rebalance.
    swap_ts = int((START + timedelta(days=39)).timestamp())
    resume_ts = int((START + timedelta(days=40)).timestamp())
    assert not [
        fill for fill in result.fills
        if fill.side == "BUY" and fill.signal_time == swap_ts
    ]
    assert [
        fill for fill in result.fills
        if fill.side == "SELL" and fill.signal_time == swap_ts
    ]
    assert report.turnover_breach_rebalances >= 1
    assert any(
        fill.side == "BUY" and fill.signal_time == resume_ts
        for fill in result.fills
    )
    # A turnover breach from mandatory sells is reported, not gate-failing.
    assert report.gate_eligible is True


def test_r2b60_comparator_uses_same_cap_mechanism():
    series = {}
    for symbol, rate, start in (
        ("BTCUSDT", 0.008, 100), ("ETHUSDT", 0.005, 80), ("BNBUSDT", 0.003, 150),
        ("SOLUSDT", 0.002, 60), ("XRPUSDT", 0.002, 40), ("DOGEUSDT", 0.001, 20),
        ("ADAUSDT", 0.001, 30), ("TRXUSDT", 0.001, 90), ("LINKUSDT", 0.001, 70),
        ("AVAXUSDT", 0.001, 50),
    ):
        series[symbol] = bars(growing(rate, count=320, start=start))
    # Bar 248 is a rebalance bar (anchor 199 + 7*7); BTC gaps +25% overnight.
    gap_open = Decimal(str(series["BTCUSDT"][248]["close"])) * Decimal("1.25")
    series["BTCUSDT"][249]["open"] = gap_open
    series["BTCUSDT"][249]["high"] = max(series["BTCUSDT"][249]["high"], gap_open)
    gap_ts = int(series["BTCUSDT"][249]["open_ts"].timestamp())

    r2b60 = {
        "period": 60,
        "top_k": 2,
        "rebalance_bars": 7,
        "absolute_filter": True,
        "regime_sma": 200,
    }
    result = simulate10(series, request10(**r2b60, enforce_policy_caps=True))
    report = result.rotation
    assert report.policy_caps_enforced is True
    assert report.post_fill_reconciliation_sells >= 1
    assert report.cap_breach_rebalances >= 1
    assert report.gate_eligible is True
    weights, total = _weights_at_fill(result, series, gap_ts)
    assert weights["BTCUSDT"] <= Decimal("0.451")
    assert total <= Decimal("0.901")

    control = simulate10(series, request10(**r2b60))
    assert control.rotation.policy_caps_enforced is False
    assert control.rotation.post_fill_reconciliation_sells == 0
    assert control.rotation.gate_eligible is None
    control_weights, _ = _weights_at_fill(control, series, gap_ts)
    assert control_weights["BTCUSDT"] > Decimal("0.45")


def test_missing_mark_blocks_buy_without_aborting_run():
    series = _ten_symbol_momentum_series(count=60)
    # ETH's next open at the bar-30 rebalance is unusable.
    series["ETHUSDT"][31]["open"] = Decimal("0")
    gap_ts = int(series["ETHUSDT"][31]["open_ts"].timestamp())
    rotation = request10(top_k=2, rebalance_bars=1, enforce_policy_caps=True)
    result = simulate10(series, rotation)
    assert result.rotation.policy_caps_enforced is True
    assert any("ETHUSDT" in note for note in result.rotation.policy_notes)
    assert not [
        fill for fill in result.fills
        if fill.symbol == "ETHUSDT" and fill.fill_time == gap_ts
    ]
    # The rest of the book still trades on that bar.
    assert any(
        fill.symbol == "BTCUSDT" and fill.fill_time == gap_ts
        for fill in result.fills
    )


def test_walk_forward_reports_policy_caps():
    series = _ten_symbol_momentum_series(count=200)
    rotation = request10(top_k=2, rebalance_bars=7, enforce_policy_caps=True)
    search = WalkForwardRequest(
        train_bars=60,
        test_bars=20,
        objective="return",
        grid={"rebalance_bars": [3, 7]},
    )
    result = walk_forward_rotation(
        series,
        rotation=rotation,
        search=search,
        interval="1d",
        allocation_pct=Decimal("90"),
        fee_rate=Decimal("0"),
        starting_capital=CAPITAL,
        slippage_bps=Decimal("0"),
    )
    assert result.walk_forward is not None
    assert result.rotation.policy_caps_enforced is True
    assert result.rotation.decisions > 0
    assert result.rotation.gate_eligible is True
