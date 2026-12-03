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
        # Price levels rather than a rounded percentage, so a close exactly on a level counts.
        def level(key, default):
            return average * (100 - Decimal(params.get(key, default))) / 100
        close, stop = closes[-1], level("stop_pct", 10)
        if not position_open:
            # At or below the stop band the fall is treated as still running: no entry there.
            return "BUY" if stop < close <= level("entry_pct", 5) else None
        if close >= level("exit_pct", 0) or close <= stop:
            return "SELL"
    return None


def indicators(strategy: str, params: Mapping[str, int], closes: list[Decimal]) -> list:
    """The indicator value `signal` would use at each bar; None while warming up.

    One pass over the series, so a parameter search does not recompute a prefix per bar.
    """
    values: list = [None] * len(closes)
    if strategy == "sma_cross":
        fast, slow = params.get("fast", 7), params.get("slow", 25)
        for index in range(slow, len(closes)):
            end = index + 1
            values[index] = (
                _sma(closes[end - fast - 1:end - 1]), _sma(closes[end - slow - 1:end - 1]),
                _sma(closes[end - fast:end]), _sma(closes[end - slow:end]),
            )
    elif strategy == "rsi_reversion":
        period = params.get("period", 14)
        if len(closes) < period + 1:
            return values
        changes = [right - left for left, right in zip(closes, closes[1:])]
        gains = [max(change, Decimal("0")) for change in changes]
        losses = [max(-change, Decimal("0")) for change in changes]
        average_gain, average_loss = _sma(gains[:period]), _sma(losses[:period])
        for index in range(period, len(closes)):
            if index > period:
                average_gain = (average_gain * (period - 1) + gains[index - 1]) / period
                average_loss = (average_loss * (period - 1) + losses[index - 1]) / period
            values[index] = (
                Decimal("100") if average_loss == 0
                else Decimal("100") - Decimal("100") / (Decimal("1") + average_gain / average_loss)
            )
    elif strategy == "ma_deviation":
        period = params.get("period", 25)
        for index in range(period - 1, len(closes)):
            values[index] = _sma(closes[index + 1 - period:index + 1])
    return values


def decide(
    strategy: str,
    params: Mapping[str, int],
    value,
    close: Decimal,
    position_open: bool,
) -> str | None:
    """`signal` for a bar whose indicator value is already known."""
    if value is None:
        return None
    if strategy == "sma_cross":
        previous_fast, previous_slow, current_fast, current_slow = value
        if not position_open and previous_fast <= previous_slow and current_fast > current_slow:
            return "BUY"
        if position_open and previous_fast >= previous_slow and current_fast < current_slow:
            return "SELL"
    elif strategy == "rsi_reversion":
        if not position_open and value < params.get("oversold", 30):
            return "BUY"
        if position_open and value > params.get("overbought", 70):
            return "SELL"
    elif strategy == "ma_deviation" and value > 0:
        def level(key, default):
            return value * (100 - Decimal(params.get(key, default))) / 100
        stop = level("stop_pct", 10)
        if not position_open:
            return "BUY" if stop < close <= level("entry_pct", 5) else None
        if close >= level("exit_pct", 0) or close <= stop:
            return "SELL"
    return None
