"""Several coins traded by one strategy on one capital base (ADR 019).

Every symbol follows its own signal; entries share the cash. A symbol's target
weight caps its entry at that share of the portfolio's equity, so with one
symbol this is `simulate_coin` bar for bar.
"""
from collections.abc import Mapping, Sequence
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_EVEN, localcontext
from hashlib import sha256
from statistics import StatisticsError, correlation

from quanttrading.engine import ACCOUNTING
from quanttrading.execution import FeeModel, SlippageModel, bar_fill, totals

from .coin_backtest import _DISCLAIMER, _QUANTITY_QUANTUM, _text, _timestamp, canonical_csv_bytes
from .metrics import compute_metrics
from .robustness import trade_returns
from .schemas import (
    BacktestResult, BacktestSummary, EquityPoint, PortfolioReport, PortfolioSymbol, SimulatedFill,
)
from .sizing import ATR_PERIOD, atr_share, entry_budget
from .strategies import decide, indicators

_QUANTUM = Decimal("0.0001")


def _rounded(value: Decimal) -> str:
    return format(value.quantize(_QUANTUM, rounding=ROUND_HALF_EVEN), "f")


def align(series: Mapping[str, Sequence[Mapping]]) -> dict[str, list[Mapping]]:
    """Keep the bars whose open time every symbol has, so one index is one moment for all of them."""
    shared = set.intersection(*({bar["open_ts"] for bar in bars} for bars in series.values()))
    return {symbol: [bar for bar in bars if bar["open_ts"] in shared] for symbol, bars in series.items()}


def correlations(series: Mapping[str, Sequence[Mapping]], start: int = 0) -> list[list[str | None]]:
    """Pearson correlation of the per-bar close returns; None where a series is flat or too short."""
    returns = []
    for bars in series.values():
        closes = [float(bar["close"]) for bar in bars[start:]]
        returns.append([current / previous - 1 for previous, current in zip(closes, closes[1:])])

    def pair(left, right):
        try:
            return f"{correlation(left, right):.4f}"
        except StatisticsError:
            return None

    return [["1.0000" if left is right else pair(left, right) for right in returns] for left in returns]


def simulate_portfolio(
    series: Mapping[str, Sequence[Mapping]],
    *,
    strategy: str,
    params: Mapping[str, int],
    allocation_pct: Decimal,
    fee_rate: Decimal,
    starting_capital: Decimal,
    interval: str,
    weighting: str = "equal",
    rebalance_bars: int | None = None,
    slippage_bps: Decimal = Decimal("0"),
    start: int = 0,
    risk_pct: Decimal | None = None,
) -> BacktestResult:
    """Simulate aligned `series` (symbol -> bars) from bar `start`; earlier bars only feed the indicators.

    An entry spends at most the symbol's weight of the equity, the free cash, `allocation_pct` and `risk_pct`.
    `inverse_volatility` weights by 1 / ATR share at the signal bar; no entry or rebalance until every symbol
    has one. Every `rebalance_bars` bars the held symbols are traded back to their weight of the equity.
    """
    symbols = list(series)
    lengths = {len(bars) for bars in series.values()}
    if len(lengths) != 1 or not next(iter(series.values()))[start:]:
        raise ValueError("insufficient_data")
    single = len(symbols) == 1
    clock = series[symbols[0]]
    slippage_bps = Decimal(slippage_bps)
    slippage = SlippageModel("fixed_bps", slippage_bps) if slippage_bps else SlippageModel()
    execution_model = "next_open" + (f"+fixed_bps:{_text(slippage_bps.normalize())}" if slippage_bps else "")
    with localcontext(ACCOUNTING):
        fees = FeeModel(Decimal(fee_rate), Decimal(fee_rate))
        capital = Decimal(starting_capital)
        allocation = Decimal(allocation_pct) / Decimal("100")
        fee_rate = Decimal(fee_rate)
        cash = capital
        positions = {symbol: Decimal("0") for symbol in symbols}
        closes = {symbol: [Decimal(bar["close"]) for bar in series[symbol]] for symbol in symbols}
        values = {symbol: indicators(strategy, params, closes[symbol]) for symbol in symbols}
        firsts = {symbol: closes[symbol][start] for symbol in symbols}
        total_fees = Decimal("0")
        equity_curve: list[EquityPoint] = []
        fills: list[SimulatedFill] = []
        peak = capital
        peak_time = _timestamp(clock[start]["open_ts"])
        max_drawdown = Decimal("0")
        max_peak_time = max_trough_time = None
        rebalances = 0
        net = {symbol: Decimal("0") for symbol in symbols}
        weight_sums = {symbol: Decimal("0") for symbol in symbols}

        def invested(index):
            return sum((positions[symbol] * closes[symbol][index] for symbol in symbols), Decimal("0"))

        def record_equity(index):
            nonlocal peak, peak_time, max_drawdown, max_peak_time, max_trough_time
            held = invested(index)
            equity = cash + held
            time = _timestamp(clock[index]["open_ts"])
            if equity > peak:
                peak = equity
                peak_time = time
            drawdown = peak - equity
            if drawdown > max_drawdown:
                max_drawdown = drawdown
                max_peak_time = peak_time
                max_trough_time = time
            if single:
                close, units = closes[symbols[0]][index], positions[symbols[0]]
            else:
                # An equal-weight buy-and-hold index, and the units of it the invested value buys.
                close = sum(closes[symbol][index] / firsts[symbol] for symbol in symbols) / len(symbols)
                units = held / close
            for symbol in symbols:
                if equity > 0:
                    weight_sums[symbol] += positions[symbol] * closes[symbol][index] / equity
            equity_curve.append(EquityPoint(
                time=time,
                cash=_text(cash),
                position_units=_text(units),
                close=_text(close),
                equity=_text(equity),
                peak=_text(peak),
                drawdown=_text(drawdown),
            ))

        def weights(index):
            if single:
                return {symbols[0]: Decimal("1")}
            if weighting == "equal":
                return {symbol: Decimal("1") / len(symbols) for symbol in symbols}
            shares = {
                symbol: atr_share(series[symbol][max(0, index - ATR_PERIOD):index + 1]) for symbol in symbols
            }
            if any(not share or share <= 0 for share in shares.values()):
                return None
            total = sum(1 / share for share in shares.values())
            return {symbol: 1 / share / total for symbol, share in shares.items()}

        def trade(symbol, side, quantity, price, index, kind):
            nonlocal cash, total_fees, rebalances
            _, notional, fee = totals(bar_fill(side, quantity, price), fees)
            if side == "BUY":
                cash -= notional + fee
                positions[symbol] += quantity
                net[symbol] -= notional + fee
            else:
                cash += notional - fee
                positions[symbol] = positions[symbol] - quantity if quantity < positions[symbol] else Decimal("0")
                net[symbol] += notional - fee
            total_fees += fee
            rebalances += kind == "rebalance"
            fills.append(SimulatedFill(
                id=len(fills) + 1,
                signal_time=_timestamp(clock[index]["open_ts"]),
                fill_time=_timestamp(clock[index + 1]["open_ts"]),
                side=side,
                units=_text(quantity),
                price=_text(price),
                notional=_text(notional),
                fee=_text(fee),
                cash_after=_text(cash),
                symbol=None if single else symbol,
                kind=None if single else kind,
            ))

        def fill_price(symbol, side, index):
            price = Decimal(series[symbol][index + 1]["open"])
            if price <= 0:
                raise ValueError("invalid candle price")
            return slippage.price(side, price)

        def quantity_for(budget, price):
            return (budget / (Decimal("1") + fee_rate) / price).quantize(_QUANTITY_QUANTUM, rounding=ROUND_DOWN)

        record_equity(start)
        for index in range(start, len(clock) - 1):
            actions = {
                symbol: decide(strategy, params, values[symbol][index], closes[symbol][index], positions[symbol] > 0)
                for symbol in symbols
            }
            equity = cash + invested(index)
            targets = weights(index)
            due = bool(rebalance_bars) and index > start and (index - start) % rebalance_bars == 0
            drift = {}
            if due and targets:
                drift = {
                    symbol: equity * targets[symbol] * allocation - positions[symbol] * closes[symbol][index]
                    for symbol in symbols if positions[symbol] > 0 and actions[symbol] is None
                }
            # Sells first, so the cash they free is there for the buys of the same bar.
            for symbol in symbols:
                if actions[symbol] == "SELL" and positions[symbol] > 0:
                    trade(symbol, "SELL", positions[symbol], fill_price(symbol, "SELL", index), index, "signal")
                elif drift.get(symbol, 0) < 0:
                    price = fill_price(symbol, "SELL", index)
                    quantity = min(
                        positions[symbol], (-drift[symbol] / price).quantize(_QUANTITY_QUANTUM, rounding=ROUND_DOWN),
                    )
                    if quantity > 0:
                        trade(symbol, "SELL", quantity, price, index, "rebalance")
            for symbol in symbols:
                if actions[symbol] == "BUY" and targets:
                    price = fill_price(symbol, "BUY", index)
                    budget = entry_budget(
                        min(cash, equity * targets[symbol]) * allocation,
                        series[symbol][max(0, index - ATR_PERIOD):index + 1], risk_pct,
                    ) or Decimal("0")
                    quantity = quantity_for(budget, price)
                    if quantity > 0:
                        trade(symbol, "BUY", quantity, price, index, "signal")
                elif drift.get(symbol, 0) > 0:
                    price = fill_price(symbol, "BUY", index)
                    quantity = quantity_for(min(cash, drift[symbol]), price)
                    if quantity > 0:
                        trade(symbol, "BUY", quantity, price, index, "rebalance")
            record_equity(index + 1)

        final_equity = Decimal(equity_curve[-1].equity)
        net_pnl = final_equity - capital
        label = f"binance-spot:{'+'.join(symbols)}:{interval}"
        summary = BacktestSummary(
            contract_id="coin-strategy/v1" if single else "coin-portfolio/v1",
            disclaimer=_DISCLAIMER,
            bars=len(clock) - start,
            fills=len(fills),
            final_equity=_text(final_equity),
            final_position_units=equity_curve[-1].position_units,
            gross_pnl=_text(net_pnl + total_fees),
            net_pnl=_text(net_pnl),
            total_fees=_text(total_fees),
            max_drawdown=_text(max_drawdown),
            max_drawdown_peak_time=max_peak_time,
            max_drawdown_trough_time=max_trough_time,
            input_file=label,
            input_sha256=sha256(b"".join(canonical_csv_bytes(series[symbol]) for symbol in symbols)).hexdigest(),
            execution_model=execution_model,
        )
        metrics = compute_metrics(equity_curve, fills, interval, capital)
        if not single or rebalances:
            trips = trade_returns(fills)
            metrics = metrics.model_copy(update={
                "round_trips": len(trips),
                "win_rate": _rounded(Decimal(sum(value > 0 for value in trips)) / len(trips) * 100) if trips else None,
            })
        report = PortfolioReport(
            weighting=weighting,
            rebalance_bars=rebalance_bars,
            rebalances=rebalances,
            symbols=[
                PortfolioSymbol(
                    symbol=symbol,
                    fills=sum(
                        (fill.symbol or symbol) == symbol for fill in fills
                    ),
                    net_pnl=_text(net[symbol] + positions[symbol] * closes[symbol][-1]),
                    average_weight_pct=_rounded(weight_sums[symbol] / len(equity_curve) * 100),
                    buy_hold_return_pct=_rounded((closes[symbol][-1] / firsts[symbol] - 1) * 100),
                )
                for symbol in symbols
            ],
            correlation=correlations(series, start),
        )
        return BacktestResult(
            summary=summary, equity_curve=equity_curve, fills=fills, metrics=metrics, portfolio=report,
        )
