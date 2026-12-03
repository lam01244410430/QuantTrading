from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from pydantic import ValidationError

from backend.coin_backtest import simulate_coin
from backend.schemas import BacktestRequest, SmaCrossBotCreate, ConsensusBotCreate
from backend.sizing import ATR_PERIOD, atr_share, entry_budget

CLOSES = [100] * 13 + [99, 98, 97, 100]


def bars(closes, spread=1, next_open=None):
    start = datetime(2024, 1, 1, tzinfo=timezone.utc)
    rows = [
        {
            "open_ts": start + timedelta(hours=index), "open": Decimal(close), "high": Decimal(close) + spread,
            "low": Decimal(close) - spread, "close": Decimal(close), "volume": Decimal("10"),
        }
        for index, close in enumerate(closes)
    ]
    if next_open is not None:
        rows.append({**rows[-1], "open_ts": start + timedelta(hours=len(closes)), "open": Decimal(next_open)})
    return rows


def test_atr_share_is_the_mean_true_range_over_the_last_close():
    # Thirteen bars with a range of 2, then a gap up of 10: that bar's true range is 11.
    rows = bars([100] * 14 + [110])
    assert round(atr_share(rows), 20) == round(Decimal(13 * 2 + 11) / ATR_PERIOD / 110, 20)
    assert atr_share(rows[1:]) is None


def test_entry_budget_shrinks_with_volatility_and_never_exceeds_the_budget():
    calm, wild = bars([100] * 15, spread=1), bars([100] * 15, spread=5)
    assert entry_budget(Decimal("1000"), calm, None) == Decimal("1000")
    assert entry_budget(Decimal("1000"), calm, Decimal("1")) == Decimal("500")
    assert entry_budget(Decimal("1000"), wild, Decimal("1")) == Decimal("100")
    assert entry_budget(Decimal("1000"), calm, Decimal("5")) == Decimal("1000")
    assert entry_budget(Decimal("1000"), calm[:10], Decimal("1")) is None


def run(rows, **extra):
    return simulate_coin(
        rows, strategy="sma_cross", params={"fast": 2, "slow": 3}, allocation_pct=Decimal("100"),
        fee_rate=Decimal("0"), starting_capital=Decimal("1000"), source_label="binance-spot:BTCUSDT:1h", **extra,
    )


def test_backtest_entry_uses_the_bars_up_to_its_signal():
    rows = bars(CLOSES, next_open=125)
    plain, sized = run(rows), run(rows, risk_pct=Decimal("1"))
    assert plain.fills[0].units == "8.00000000"
    expected = entry_budget(Decimal("1000"), rows[:len(CLOSES)], Decimal("1")) / 125
    assert Decimal(sized.fills[0].units) == expected.quantize(Decimal("0.00000001"))
    assert Decimal(sized.fills[0].units) < 8
    # The fill bar is not known at the signal: changing its range leaves the size alone.
    rows[-1] = {**rows[-1], "high": Decimal("500")}
    assert run(rows, risk_pct=Decimal("1")).fills[0].units == sized.fills[0].units


def test_backtest_skips_an_entry_before_volatility_is_known():
    assert run(bars([3, 2, 1, 4, 5]), risk_pct=Decimal("1")).fills == []


@pytest.mark.parametrize("value", ["0", "100.01", "abc"])
def test_risk_pct_range(value):
    with pytest.raises(ValidationError):
        BacktestRequest(symbol="BTCUSDT", interval="1h", strategy="sma_cross", risk_pct=value)
    with pytest.raises(ValidationError):
        SmaCrossBotCreate(
            name="a", symbol="BTCUSDT", interval="1h", strategy="sma_cross", order_notional_usdt="100", risk_pct=value,
        )


def test_risk_pct_is_refused_where_it_cannot_apply():
    with pytest.raises(ValidationError, match="risk_pct"):
        BacktestRequest(symbol="SYNTH", risk_pct="1")
    with pytest.raises(ValidationError, match="risk_pct"):
        BacktestRequest(symbol="BTCUSDT", interval="1h", strategy="consensus", risk_pct="1")
    with pytest.raises(ValidationError, match="risk_pct"):
        ConsensusBotCreate(
            name="a", symbol="BTCUSDT", interval="1h", strategy="consensus", order_notional_usdt="100", risk_pct="1",
        )
    assert BacktestRequest(symbol="BTCUSDT", interval="1h", strategy="sma_cross", risk_pct="1.5").risk_pct == "1.5"
