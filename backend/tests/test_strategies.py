from decimal import Decimal

from backend.strategies import signal


def series(*values: int) -> list[Decimal]:
    return [Decimal(value) for value in values]


def test_sma_cross_up_and_down_respect_position():
    cross_up = series(3, 2, 1, 3, 4)
    assert signal("sma_cross", {"fast": 2, "slow": 3}, cross_up, False) == "BUY"
    assert signal("sma_cross", {"fast": 2, "slow": 3}, cross_up, True) is None
    cross_down = series(1, 2, 4, 2, 1)
    assert signal("sma_cross", {"fast": 2, "slow": 3}, cross_down, True) == "SELL"


def test_rsi_reversion_actions_and_wilder_flat_case():
    assert signal("rsi_reversion", {"period": 2, "oversold": 30}, series(5, 4, 3), False) == "BUY"
    assert signal("rsi_reversion", {"period": 2, "overbought": 70}, series(1, 2, 3), True) == "SELL"
    assert signal("rsi_reversion", {"period": 2}, series(1, 2, 3), False) is None
    assert signal("rsi_reversion", {"period": 2}, series(3, 3, 3), True) == "SELL"


def test_strategies_wait_for_required_history():
    assert signal("sma_cross", {"fast": 2, "slow": 3}, series(1, 2, 3), False) is None
    assert signal("rsi_reversion", {"period": 3}, series(1, 2, 3), False) is None
