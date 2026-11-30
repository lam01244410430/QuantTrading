from collections.abc import Mapping, Sequence
from decimal import Decimal, ROUND_HALF_EVEN, localcontext

from quanttrading.engine import ACCOUNTING

from .schemas import BacktestMetrics, EquityPoint, SimulatedFill

_BARS_PER_YEAR = {"15m": 35040, "1h": 8760, "4h": 2190, "1d": 365}
_METRIC_QUANTUM = Decimal("0.0001")


def _value(row, key: str):
    return row[key] if isinstance(row, Mapping) else getattr(row, key)


def _text(value: Decimal) -> str:
    return format(value.quantize(_METRIC_QUANTUM, rounding=ROUND_HALF_EVEN), "f")


def compute_metrics(
    equity_curve: Sequence[EquityPoint | Mapping],
    fills: Sequence[SimulatedFill | Mapping],
    interval: str,
    starting_capital: Decimal,
) -> BacktestMetrics:
    if not equity_curve:
        raise ValueError("equity curve is empty")
    bars_per_year = _BARS_PER_YEAR.get(interval)
    if bars_per_year is None:
        raise ValueError("unsupported interval")

    with localcontext(ACCOUNTING):
        capital = Decimal(starting_capital)
        equities = [Decimal(_value(point, "equity")) for point in equity_curve]
        points = list(equity_curve)
        returns = [
            current / previous - Decimal("1")
            for previous, current in zip(equities, equities[1:])
            if previous != 0
        ]
        sharpe = None
        if len(returns) >= 2:
            mean = sum(returns, Decimal("0")) / len(returns)
            variance = sum(((value - mean) ** 2 for value in returns), Decimal("0")) / (
                len(returns) - 1
            )
            standard_deviation = variance.sqrt()
            if standard_deviation:
                sharpe = mean / standard_deviation * Decimal(bars_per_year).sqrt()

        max_drawdown_pct = max(
            (
                (
                    Decimal(_value(point, "peak"))
                    - Decimal(_value(point, "equity"))
                )
                / Decimal(_value(point, "peak"))
                * Decimal("100")
                for point in points
                if Decimal(_value(point, "peak")) > 0
            ),
            default=Decimal("0"),
        )
        round_trips = wins = 0
        pending_buy = None
        for fill in fills:
            side = _value(fill, "side")
            if side == "BUY":
                pending_buy = fill
            elif side == "SELL" and pending_buy is not None:
                round_trips += 1
                buy_cost = Decimal(_value(pending_buy, "notional")) + Decimal(
                    _value(pending_buy, "fee")
                )
                sell_proceeds = Decimal(_value(fill, "notional")) - Decimal(
                    _value(fill, "fee")
                )
                wins += sell_proceeds - buy_cost > 0
                pending_buy = None

        exposure_pct = (
            sum(Decimal(_value(point, "position_units")) > 0 for point in points)
            / Decimal(len(points))
            * Decimal("100")
        )
        first_close = Decimal(_value(points[0], "close"))
        last_close = Decimal(_value(points[-1], "close"))
        return BacktestMetrics(
            return_pct=_text((equities[-1] / capital - Decimal("1")) * Decimal("100")),
            max_drawdown_pct=_text(max_drawdown_pct),
            sharpe=_text(sharpe) if sharpe is not None else None,
            round_trips=round_trips,
            win_rate=_text(Decimal(wins) / Decimal(round_trips) * Decimal("100"))
            if round_trips
            else None,
            exposure_pct=_text(exposure_pct),
            buy_hold_return_pct=_text(
                (last_close / first_close - Decimal("1")) * Decimal("100")
            ),
        )
