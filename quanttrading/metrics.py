"""Pure risk metrics on an equity curve. Standard library only."""
from decimal import Decimal


def returns(equities):
    return [
        current / previous - Decimal("1")
        for previous, current in zip(equities, equities[1:])
        if previous != 0
    ]


def sharpe(equities, periods_per_year):
    """Annualised mean return over sample standard deviation; None when undefined."""
    values = returns(equities)
    if len(values) < 2:
        return None
    mean = sum(values, Decimal("0")) / len(values)
    variance = sum(((value - mean) ** 2 for value in values), Decimal("0")) / (len(values) - 1)
    deviation = variance.sqrt()
    return mean / deviation * Decimal(periods_per_year).sqrt() if deviation else None


def sortino(equities, periods_per_year):
    """Annualised mean return over downside deviation (target 0); None without losing periods."""
    values = returns(equities)
    if len(values) < 2:
        return None
    mean = sum(values, Decimal("0")) / len(values)
    downside = (sum((min(value, Decimal("0")) ** 2 for value in values), Decimal("0")) / len(values)).sqrt()
    return mean / downside * Decimal(periods_per_year).sqrt() if downside else None


def win_rate(round_trip_pnls):
    """Percentage of round trips with a positive net result; None without round trips."""
    pnls = list(round_trip_pnls)
    if not pnls:
        return None
    return Decimal(sum(pnl > 0 for pnl in pnls)) / Decimal(len(pnls)) * Decimal("100")
