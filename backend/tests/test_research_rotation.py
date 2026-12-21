"""ResearchRotationRequest: wider offline universes without widening paper bots."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from pydantic import ValidationError

from backend.rotation import simulate_rotation
from backend.schemas import ResearchRotationRequest, RotationRequest

START = datetime(2024, 1, 1, tzinfo=timezone.utc)
SYMBOLS30 = ["BTCUSDT"] + [f"C{index:02d}USDT" for index in range(29)]


def series(rate):
    rows, close = [], 100.0
    for index in range(80):
        opened, close = close, round(close * (1 + rate), 4)
        rows.append({
            "open_ts": START + timedelta(days=index),
            "open": Decimal(str(opened)),
            "high": Decimal(str(max(opened, close) + 1)),
            "low": Decimal(str(min(opened, close) - 1)),
            "close": Decimal(str(close)),
            "volume": Decimal("10"),
        })
    return rows


def payload(symbols):
    return {"symbols": symbols, "feature": "momentum", "period": 5, "top_k": 6, "rebalance_bars": 7,
            "enforce_policy_caps": True}


def test_paper_rotation_still_rejects_more_than_ten_symbols():
    with pytest.raises(ValidationError):
        RotationRequest.model_validate(payload(SYMBOLS30))


def test_research_rotation_accepts_thirty_symbols_and_simulates():
    rotation = ResearchRotationRequest.model_validate(payload(SYMBOLS30))
    data = {symbol: series(0.001 * (rank + 1)) for rank, symbol in enumerate(SYMBOLS30)}
    result = simulate_rotation(
        data, rotation=rotation, allocation_pct=Decimal("90"), fee_rate=Decimal("0"),
        starting_capital=Decimal("10000"), interval="1d", slippage_bps=Decimal("0"),
    )
    bought = {fill.symbol for fill in result.fills if fill.side == "BUY"}
    assert bought and bought <= set(SYMBOLS30[-6:])


def test_research_rotation_rejects_malformed_symbol():
    with pytest.raises(ValidationError):
        ResearchRotationRequest.model_validate(payload(["BTCUSDT", "eth"]))


def test_positioning_features_need_every_input():
    from backend import features

    rows = [{"close": 1, "open_interest": value, "premium": premium}
            for value, premium in ((100, 0.001), (110, 0.002), (None, 0.003), (121, None), (133.1, 0.004))]
    oi = features.compute("open_interest_change", 1, rows)
    assert oi[0] is None and oi[1] == pytest.approx(0.1) and oi[2] is None and oi[3] is None
    assert oi[4] == pytest.approx(0.1)
    assert features.compute("open_interest_change", 2, rows)[3:] == [None, None]
    basis = features.compute("basis", 2, rows)
    assert basis[:2] == [None, pytest.approx(0.0015)] and basis[2] == pytest.approx(0.0025)
    assert basis[3] is None and basis[4] is None


def test_positioning_features_are_research_only():
    component = {"feature": "basis", "period": 20, "direction": "low"}
    composite = {"components": [component], "weighting": "equal", "ic_horizon": 3}
    request = {"symbols": SYMBOLS30[:10], "feature": "composite", "top_k": 2, "composite": composite}
    assert ResearchRotationRequest.model_validate(request).composite.components[0].feature == "basis"
    with pytest.raises(ValidationError):
        RotationRequest.model_validate({**request, "symbols": ["BTCUSDT", "ETHUSDT"]})
