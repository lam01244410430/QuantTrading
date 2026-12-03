"""Volatility-targeted entry size, shared by coin backtests and bots (ADR 018)."""
from collections.abc import Mapping, Sequence
from decimal import Decimal, localcontext

from quanttrading.engine import ACCOUNTING

ATR_PERIOD = 14


def atr_share(bars: Sequence[Mapping]) -> Decimal | None:
    """Average true range of the last `ATR_PERIOD` bars as a share of the last close; None without enough bars."""
    if len(bars) <= ATR_PERIOD:
        return None
    with localcontext(ACCOUNTING):
        window = bars[-ATR_PERIOD - 1:]
        ranges = Decimal("0")
        for previous, bar in zip(window, window[1:]):
            high, low, close = Decimal(bar["high"]), Decimal(bar["low"]), Decimal(previous["close"])
            ranges += max(high - low, abs(high - close), abs(low - close))
        last = Decimal(window[-1]["close"])
        return ranges / ATR_PERIOD / last if last > 0 else None


def entry_budget(budget: Decimal, bars: Sequence[Mapping], risk_pct: Decimal | None) -> Decimal | None:
    """The part of `budget` to spend so that one average bar move costs `risk_pct` percent of it.

    `bars` are the closed bars up to the signal. Never more than `budget`. Without
    `risk_pct` the whole budget; None when the volatility cannot be measured yet.
    """
    if risk_pct is None:
        return budget
    share = atr_share(bars)
    if share is None:
        return None
    with localcontext(ACCOUNTING):
        return budget if share <= 0 else min(budget, budget * Decimal(risk_pct) / 100 / share)
