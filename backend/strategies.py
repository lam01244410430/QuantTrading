from decimal import Decimal
from typing import Mapping


def _sma(values: list[Decimal]) -> Decimal:
    return sum(values, Decimal("0")) / len(values)


def _rsi(closes: list[Decimal], period: int) -> Decimal:
    changes = [right - left for left, right in zip(closes, closes[1:])]
    gains = [max(change, Decimal("0")) for change in changes]
    losses = [max(-change, Decimal("0")) for change in changes]
    average_gain = _sma(gains[:period])
    average_loss = _sma(losses[:period])
    for gain, loss in zip(gains[period:], losses[period:]):
        average_gain = (average_gain * (period - 1) + gain) / period
        average_loss = (average_loss * (period - 1) + loss) / period
    if average_loss == 0:
        return Decimal("100")
    relative_strength = average_gain / average_loss
    return Decimal("100") - Decimal("100") / (Decimal("1") + relative_strength)


def signal(
    strategy: str,
    params: Mapping[str, int],
    closes: list[Decimal],
    position_open: bool,
) -> str | None:
    if strategy == "sma_cross":
        fast = params.get("fast", 7)
        slow = params.get("slow", 25)
        if len(closes) < slow + 1:
            return None
        previous_fast = _sma(closes[-fast - 1:-1])
        previous_slow = _sma(closes[-slow - 1:-1])
        current_fast = _sma(closes[-fast:])
        current_slow = _sma(closes[-slow:])
        if not position_open and previous_fast <= previous_slow and current_fast > current_slow:
            return "BUY"
        if position_open and previous_fast >= previous_slow and current_fast < current_slow:
            return "SELL"
        return None
    if strategy == "rsi_reversion":
        period = params.get("period", 14)
        if len(closes) < period + 1:
            return None
        rsi = _rsi(closes, period)
        if not position_open and rsi < params.get("oversold", 30):
            return "BUY"
        if position_open and rsi > params.get("overbought", 70):
            return "SELL"
        return None
    if strategy == "ma_deviation":
        period = params.get("period", 25)
        if len(closes) < period:
            return None
        average = _sma(closes[-period:])
        if average <= 0:
            return None
        deviation = (closes[-1] - average) / average * 100
        stop = -Decimal(params.get("stop_pct", 10))
        if not position_open:
            # At or below the stop band the fall is treated as still running: no entry there.
            return "BUY" if stop < deviation <= -Decimal(params.get("entry_pct", 5)) else None
        if deviation >= -Decimal(params.get("exit_pct", 0)) or deviation <= stop:
            return "SELL"
    return None
