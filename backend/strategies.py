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


CONSENSUS_MEMBERS = ("sma_cross", "rsi_reversion", "ma_deviation")


def consensus_votes(closes: list[Decimal]) -> list[str]:
    """Member strategies (default parameters) that would open a position on this close."""
    return [name for name in CONSENSUS_MEMBERS if signal(name, {}, closes, False) == "BUY"]


def consensus_exit(voters: list[str], closes: list[Decimal]) -> bool:
    """A position is closed by any of the strategies that opened it."""
    return any(signal(name, {}, closes, True) == "SELL" for name in voters)


def consensus_tier_pct(params: Mapping[str, int], votes: int) -> Decimal:
    """Share of free cash for an entry: one vote, two votes, or all three."""
    defaults = (5, 8, 40)
    index = min(max(votes, 1), 3) - 1
    return Decimal(params.get(f"tier{index + 1}_pct", defaults[index]))


def stop_hit(params: Mapping[str, int], entry: Decimal, price: Decimal) -> bool:
    return price <= entry * (100 - Decimal(params.get("stop_loss_pct", 20))) / 100


def btc_guard_hit(params: Mapping[str, int], before: Decimal | None, latest: Decimal | None) -> bool:
    """Bitcoin fell by `btc_drop_bps` or more between the two prices (one hour apart)."""
    if not before or not latest or before <= 0:
        return False
    return (before - latest) * 10000 >= before * Decimal(params.get("btc_drop_bps", 250))
