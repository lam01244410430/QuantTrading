"""Execution model shared by the offline engine, coin backtests and paper trading.

Standard library only. Callers run it inside their own Decimal context.
"""
from dataclasses import dataclass
from decimal import Decimal

BPS = Decimal("10000")
SLIPPAGE_KINDS = ("none", "fixed_bps", "volume_share")
MAKER, TAKER = "maker", "taker"


@dataclass(frozen=True)
class FeeModel:
    maker_rate: Decimal = Decimal("0.001")
    taker_rate: Decimal = Decimal("0.001")

    def rate(self, liquidity):
        return self.maker_rate if liquidity == MAKER else self.taker_rate


@dataclass(frozen=True)
class SlippageModel:
    """Adverse price adjustment: BUY pays more, SELL receives less.

    `fixed_bps` moves the price by `bps`. `volume_share` scales `bps` by the
    order's share of the bar's quote volume, capped at one bar.
    """
    kind: str = "none"
    bps: Decimal = Decimal("0")

    def __post_init__(self):
        if self.kind not in SLIPPAGE_KINDS:
            raise ValueError("unsupported slippage model")
        if self.bps < 0 or (self.kind == "none" and self.bps):
            raise ValueError("invalid slippage bps")

    def price(self, side, price, *, notional=None, quote_volume=None):
        bps = self.bps
        if self.kind == "none" or not bps:
            return price
        if self.kind == "volume_share":
            if not quote_volume or quote_volume <= 0:
                share = Decimal("1")
            else:
                share = min(Decimal("1"), (notional or Decimal("0")) / quote_volume)
            bps = bps * share
        move = price * bps / BPS
        return price + move if side == "BUY" else price - move


@dataclass(frozen=True)
class Fill:
    price: Decimal
    quantity: Decimal
    liquidity: str


def walk_book(side, quantity, levels, *, limit=None, participation=Decimal("1"), quantum=None):
    """Take liquidity from `levels` [(price, quantity), ...], best price first.

    BUY consumes asks up to `limit`, SELL consumes bids down to `limit`. At
    most `participation` of each level is used. Returns taker fills; their
    quantities sum to at most `quantity`.
    """
    if side not in ("BUY", "SELL"):
        raise ValueError("unsupported side")
    if not Decimal("0") < participation <= Decimal("1"):
        raise ValueError("participation must be in (0, 1]")
    ordered = sorted(levels, key=lambda level: level[0], reverse=side == "SELL")
    remaining, fills = quantity, []
    for price, available in ordered:
        if remaining <= 0:
            break
        if limit is not None and (price > limit if side == "BUY" else price < limit):
            break
        usable = available * participation
        if quantum is not None:
            usable = usable.quantize(quantum, rounding="ROUND_DOWN")
        taken = min(remaining, usable)
        if taken <= 0:
            continue
        fills.append(Fill(price, taken, TAKER))
        remaining -= taken
    return fills


def resting_fill(side, quantity, limit, levels, *, participation=Decimal("1"), quantum=None):
    """A resting limit order fills at its own price, as maker, against the opposite
    liquidity that traded strictly through it (same participation cap as `walk_book`)."""
    through = [
        level for level in levels
        if (level[0] < limit if side == "BUY" else level[0] > limit)
    ]
    crossed = sum(
        (fill.quantity for fill in walk_book(
            side, quantity, through, participation=participation, quantum=quantum)),
        Decimal("0"),
    )
    return [Fill(limit, crossed, MAKER)] if crossed > 0 else []


def bar_fill(side, quantity, price, slippage=SlippageModel(), *, quote_volume=None):
    """Fill the whole quantity at a bar price (e.g. the next open) with slippage, as taker."""
    if quantity <= 0:
        return []
    adjusted = slippage.price(side, price, notional=quantity * price, quote_volume=quote_volume)
    return [Fill(adjusted, quantity, TAKER)]


def totals(fills, fees=FeeModel()):
    """Return (quantity, notional, fee) of `fills`."""
    quantity = sum((fill.quantity for fill in fills), Decimal("0"))
    notional = sum((fill.quantity * fill.price for fill in fills), Decimal("0"))
    fee = sum((fill.quantity * fill.price * fees.rate(fill.liquidity) for fill in fills), Decimal("0"))
    return quantity, notional, fee


def vwap(fills):
    quantity, notional, _ = totals(fills)
    return notional / quantity if quantity else None
