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
