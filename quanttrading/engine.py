from decimal import Context, Decimal, DivisionByZero, InvalidOperation, Overflow, ROUND_HALF_UP, localcontext
from fractions import Fraction

from dataclasses import dataclass

from .constants import CONTRACT_ID, DISCLAIMER
from .execution import SlippageModel, bar_fill
from .validation import Issue, Rejected

CENT = Decimal("0.01")
DRAWDOWN_UNIT = Decimal("0.000001")
ACCOUNTING = Context(prec=34, rounding=ROUND_HALF_UP,
                     traps=[InvalidOperation, DivisionByZero, Overflow])


def _money(value):
    return format(value.quantize(CENT), "f")


def _drawdown(value):
    return format(value.quantize(DRAWDOWN_UNIT), "f")


@dataclass(frozen=True)
class ExecutionConfig:
    """Defaults reproduce the original engine byte for byte."""
    slippage_bps: Decimal = Decimal("0")
    on_insufficient_cash: str = "raise"

    def __post_init__(self):
        if self.on_insufficient_cash not in ("raise", "reject"):
            raise ValueError("on_insufficient_cash must be raise or reject")
        if not 0 <= self.slippage_bps <= 1000:
            raise ValueError("slippage_bps must be between 0 and 1000")

    @property
    def is_default(self):
        return not self.slippage_bps and self.on_insufficient_cash == "raise"


def simulate(bars, params, input_file, input_sha256, execution=None):
    with localcontext(ACCOUNTING):
        return _simulate(bars, params, input_file, input_sha256, execution or ExecutionConfig())


def _simulate(bars, params, input_file, input_sha256, execution):
    slippage = SlippageModel("fixed_bps", execution.slippage_bps) if execution.slippage_bps else None
    rejected = 0
    cash = peak = params.starting_capital
    total_fees = max_drawdown = Decimal(0)
    max_drawdown_ratio = Fraction(0)
    peak_timestamp = max_peak = max_trough = ""
    position = 0
    previous = None
    fills = []
    equity_rows = []
    for row, bar in enumerate(bars, 1):
        if previous is not None:
            target = previous.signal * params.position_size
            if target != position:
                side = "BUY" if target else "SELL"
                price, price_text = bar.open, bar.open_text
                if slippage:
                    price = bar_fill(side, Decimal(params.position_size), bar.open, slippage)[0].price
                    price_text = format(price.normalize(), "f")
                notional = price * params.position_size
                fee = (notional * params.fee_rate).quantize(CENT)
                if target and notional + fee > cash:
                    if execution.on_insufficient_cash == "raise":
                        raise Rejected(4, Issue("E101_INSUFFICIENT_CASH", row))
                    rejected += 1
                else:
                    cash += -(notional + fee) if target else notional - fee
                    position = target
                    total_fees += fee
                    fills.append((str(len(fills) + 1), previous.timestamp, bar.timestamp,
                                  side, str(params.position_size), price_text, _money(notional),
                                  _money(fee), _money(cash)))
        equity = cash + position * bar.close
        if equity > peak:
            peak = equity
            peak_timestamp = bar.timestamp
        drawdown = (peak - equity) / peak
        if equity < peak:
            ratio = 1 - Fraction(equity) / Fraction(peak)
            if ratio > max_drawdown_ratio:
                max_drawdown_ratio = ratio
                max_drawdown = drawdown
                max_peak, max_trough = peak_timestamp, bar.timestamp
        equity_rows.append((bar.timestamp, _money(cash), str(position), bar.close_text,
                            _money(equity), _money(peak), _drawdown(drawdown)))
        previous = bar

    net_pnl = equity - params.starting_capital
    summary = {
        "bars": str(len(bars)),
        "contract_id": CONTRACT_ID,
        "disclaimer": DISCLAIMER,
        "fills": str(len(fills)),
        "final_equity": _money(equity),
        "final_position_units": str(position),
        "gross_pnl": _money(net_pnl + total_fees),
        "input_file": input_file,
        "input_sha256": input_sha256,
        "max_drawdown": _drawdown(max_drawdown),
        "max_drawdown_peak_timestamp": max_peak,
        "max_drawdown_trough_timestamp": max_trough,
        "net_pnl": _money(net_pnl),
        "parameters": {
            "fee_rate": params.fee_rate_text,
            "position_size": str(params.position_size),
            "starting_capital": _money(params.starting_capital),
        },
        "symbol": bars[0].symbol,
        "total_fees": _money(total_fees),
    }
    if not execution.is_default:
        summary["execution"] = {
            "on_insufficient_cash": execution.on_insufficient_cash,
            "slippage_bps": format(execution.slippage_bps.normalize(), "f"),
        }
        summary["rejected_orders"] = str(rejected)
    return fills, equity_rows, summary
