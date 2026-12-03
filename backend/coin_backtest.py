import csv
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_DOWN, localcontext
from hashlib import sha256
from io import StringIO

from quanttrading.engine import ACCOUNTING
from quanttrading.execution import FeeModel, SlippageModel, bar_fill, totals

from .metrics import compute_metrics
from .sizing import ATR_PERIOD, entry_budget
from .schemas import BacktestResult, BacktestSummary, EquityPoint, SimulatedFill
from .strategies import CONSENSUS_MEMBERS, btc_guard_hit, consensus_tier_pct, decide, indicators, stop_hit

_QUANTITY_QUANTUM = Decimal("0.00000001")
_CSV_FIELDS = ("open_ts", "open", "high", "low", "close", "volume")
_DISCLAIMER = "Historical simulation on Binance Spot public candles; not investment advice."


def _text(value: Decimal) -> str:
    return format(value, "f")


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _timestamp(value: datetime) -> int:
    return int(_utc(value).timestamp())


def canonical_csv_bytes(bars: Sequence[Mapping]) -> bytes:
    output = StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(_CSV_FIELDS)
    for bar in bars:
        writer.writerow((
            _utc(bar["open_ts"]).strftime("%Y-%m-%dT%H:%M:%SZ"),
            *(_text(Decimal(bar[field])) for field in _CSV_FIELDS[1:]),
        ))
    return output.getvalue().encode("utf-8")


def simulate_coin(
    bars: Sequence[Mapping],
    *,
    strategy: str,
    params: Mapping[str, int],
    allocation_pct: Decimal,
    fee_rate: Decimal,
    starting_capital: Decimal,
    source_label: str,
    slippage_bps: Decimal = Decimal("0"),
    start: int = 0,
    decide_at=None,
    guard_closes: Mapping[datetime, Decimal] | None = None,
    guard_window: timedelta | None = None,
    risk_pct: Decimal | None = None,
) -> BacktestResult:
    """Simulate from bar `start`; earlier bars only feed the indicators.

    `decide_at(index, position_open)` replaces the strategy signal when given.
    `consensus` sizes entries by tier instead of `allocation_pct`, and checks its stop on bar closes.
    `risk_pct` scales each entry down by the volatility at its signal bar (`sizing.entry_budget`).
    `guard_closes` (Bitcoin closes by bar open time) with `guard_window` enables the Bitcoin drop guard. The window
    is measured in time, so a hole in the candles hides the guard rather than stretching it.
    """
    if not bars[start:]:
        raise ValueError("insufficient_data")
    slippage_bps = Decimal(slippage_bps)
    slippage = SlippageModel("fixed_bps", slippage_bps) if slippage_bps else SlippageModel()
    execution_model = "next_open" + (f"+fixed_bps:{_text(slippage_bps.normalize())}" if slippage_bps else "")
    with localcontext(ACCOUNTING):
        fees = FeeModel(Decimal(fee_rate), Decimal(fee_rate))
        capital = Decimal(starting_capital)
        allocation = Decimal(allocation_pct) / Decimal("100")
        fee_rate = Decimal(fee_rate)
        cash = capital
        position = Decimal("0")
        total_fees = Decimal("0")
        equity_curve: list[EquityPoint] = []
        fills: list[SimulatedFill] = []
        peak = capital
        peak_time = _timestamp(bars[start]["open_ts"])
        max_drawdown = Decimal("0")
        max_peak_time = max_trough_time = None

        def record_equity(bar):
            nonlocal peak, peak_time, max_drawdown, max_peak_time, max_trough_time
            close = Decimal(bar["close"])
            equity = cash + position * close
            time = _timestamp(bar["open_ts"])
            if equity > peak:
                peak = equity
                peak_time = time
            drawdown = peak - equity
            if drawdown > max_drawdown:
                max_drawdown = drawdown
                max_peak_time = peak_time
                max_trough_time = time
            equity_curve.append(EquityPoint(
                time=time,
                cash=_text(cash),
                position_units=_text(position),
                close=_text(close),
                equity=_text(equity),
                peak=_text(peak),
                drawdown=_text(drawdown),
            ))

        record_equity(bars[start])
        closes = [Decimal(bar["close"]) for bar in bars]
        # One pass per series; `strategies.signal` on each prefix would be quadratic on long ranges.
        consensus = strategy == "consensus" and decide_at is None
        values = indicators(strategy, params, closes) if decide_at is None and not consensus else None
        members = {name: indicators(name, {}, closes) for name in CONSENSUS_MEMBERS} if consensus else {}
        voters: list[str] = []
        entry = Decimal("0")
        halved_at = None
        stopped = False

        def member(name, index, position_open):
            return decide(name, {}, members[name][index], closes[index], position_open)

        def btc_drop(index):
            if not guard_closes or not guard_window:
                return False
            time = bars[index]["open_ts"]
            return btc_guard_hit(params, guard_closes.get(time - guard_window), guard_closes.get(time))

        for index in range(start, len(bars) - 1):
            share = Decimal("1")
            if not consensus:
                action = (
                    decide_at(index, position > 0) if decide_at is not None
                    else decide(strategy, params, values[index], closes[index], position > 0)
                )
            elif position > 0:
                action = None
                if stop_hit(params, entry, closes[index]):
                    action, stopped = "SELL", True
                elif any(member(name, index, True) == "SELL" for name in voters):
                    action = "SELL"
                elif btc_drop(index) and (
                    halved_at is None or bars[index]["open_ts"] - halved_at >= guard_window
                ):
                    action, share, halved_at = "SELL", Decimal("0.5"), bars[index]["open_ts"]
            else:
                voters = [name for name in CONSENSUS_MEMBERS if member(name, index, False) == "BUY"]
                # After a stop, wait for the signal that lost to end before entering again.
                stopped = stopped and bool(voters)
                action = "BUY" if voters and not stopped and not btc_drop(index) else None
                allocation = consensus_tier_pct(params, len(voters)) / Decimal("100")
            if action is not None:
                fill_bar = bars[index + 1]
                price = Decimal(fill_bar["open"])
                if price <= 0:
                    raise ValueError("invalid candle price")
                price = slippage.price(action, price)
                if action == "BUY":
                    budget = entry_budget(
                        cash * allocation, bars[max(0, index - ATR_PERIOD):index + 1], risk_pct,
                    ) or Decimal("0")
                    quantity = (
                        budget / (Decimal("1") + fee_rate) / price
                    ).quantize(_QUANTITY_QUANTUM, rounding=ROUND_DOWN)
                    if quantity == 0:
                        record_equity(fill_bar)
                        continue
                    _, notional, fee = totals(bar_fill(action, quantity, price), fees)
                    cash -= notional + fee
                    position += quantity
                    entry, halved_at = price, None
                else:
                    quantity = (position * share).quantize(_QUANTITY_QUANTUM, rounding=ROUND_DOWN)
                    if quantity == 0:
                        quantity = position
                    _, notional, fee = totals(bar_fill(action, quantity, price), fees)
                    cash += notional - fee
                    position = position - quantity if quantity < position else Decimal("0")
                total_fees += fee
                fills.append(SimulatedFill(
                    id=len(fills) + 1,
                    signal_time=_timestamp(bars[index]["open_ts"]),
                    fill_time=_timestamp(fill_bar["open_ts"]),
                    side=action,
                    units=_text(quantity),
                    price=_text(price),
                    notional=_text(notional),
                    fee=_text(fee),
                    cash_after=_text(cash),
                ))
            record_equity(bars[index + 1])

        final_equity = Decimal(equity_curve[-1].equity)
        net_pnl = final_equity - capital
        summary = BacktestSummary(
            contract_id="coin-strategy/v1",
            disclaimer=_DISCLAIMER,
            bars=len(bars) - start,
            fills=len(fills),
            final_equity=_text(final_equity),
            final_position_units=_text(position),
            gross_pnl=_text(net_pnl + total_fees),
            net_pnl=_text(net_pnl),
            total_fees=_text(total_fees),
            max_drawdown=_text(max_drawdown),
            max_drawdown_peak_time=max_peak_time,
            max_drawdown_trough_time=max_trough_time,
            input_file=source_label,
            input_sha256=sha256(canonical_csv_bytes(bars)).hexdigest(),
            execution_model=execution_model,
        )
        result = BacktestResult(
            summary=summary,
            equity_curve=equity_curve,
            fills=fills,
        )
        return result.model_copy(update={
            "metrics": compute_metrics(
                equity_curve, fills, source_label.rsplit(":", 1)[-1], capital,
            )
        })
