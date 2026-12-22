"""Dollar-neutral long/short perpetual simulator for offline research (Q10-A).

Scores are read at bar t's close and traded at bar t+1's open: the top `k` names are bought
and the bottom `k` sold short, each leg `gross / 2` of equity in equal weights. Positions are
linear USDT perpetuals at 1x isolated margin per leg: equity is cash plus signed quantity times
the mark, a short whose high reaches twice its average entry is liquidated for its margin, and
every funding print in a bar is paid on the position held through it (`-rate x quantity x close`,
so longs pay positive funding and shorts receive it). Costs are a fee rate per fill plus
`slippage_bps` against the trader on the execution price.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field

import numpy as np

from . import composite as composite_engine
from .robustness import analyse
from .walk_forward import fold_starts, verdict

LIQUIDATION_MULTIPLE = 2.0


@dataclass(frozen=True)
class Market:
    """Aligned per-bar arrays, shape (bars, symbols); NaN marks an unavailable value."""

    symbols: tuple[str, ...]
    times: tuple[int, ...]
    opens: np.ndarray
    highs: np.ndarray
    closes: np.ndarray
    scores: np.ndarray
    funding: np.ndarray
    quote_volume: np.ndarray | None = None

    def __post_init__(self):
        shape = (len(self.times), len(self.symbols))
        arrays = [self.opens, self.highs, self.closes, self.scores, self.funding]
        if self.quote_volume is not None:
            arrays.append(self.quote_volume)
        if any(array.shape != shape for array in arrays):
            raise ValueError("market arrays must be (bars, symbols)")


@dataclass(frozen=True)
class Book:
    top_k: int = 5
    bottom_k: int = 5
    gross: float = 1.0
    min_symbols: int = 24
    fee_rate: float = 0.001
    slippage_bps: float = 5.0
    starting_capital: float = 10_000.0


@dataclass
class Simulation:
    equities: list[float]
    times: list[int]
    fills: list[dict] = field(default_factory=list)
    funding_events: list[tuple[int, float]] = field(default_factory=list)
    liquidations: list[dict] = field(default_factory=list)
    rebalances: list[dict] = field(default_factory=list)
    missing_funding: int = 0


def composite_scores(series: Mapping[str, Sequence[Mapping]], components) -> dict[str, list[float | None]]:
    """Equal-weight cross-sectional composite score per symbol and bar (higher ranks long)."""
    symbols = list(series)
    length = len(series[symbols[0]])
    values = composite_engine.component_features(series, components)
    zscores = composite_engine.cross_section_component_zscores(values, components, symbols, length)
    return composite_engine.cross_section_scores(
        zscores, components, composite_engine.equal_weights(components), symbols, length,
    )


def targets(scores: np.ndarray, tradable: np.ndarray, book: Book) -> np.ndarray:
    """Target weights for one decision: equal-weight long top_k and short bottom_k, else flat."""
    weights = np.zeros(scores.shape[0])
    eligible = np.flatnonzero(np.isfinite(scores) & tradable)
    if len(eligible) < max(book.min_symbols, book.top_k + book.bottom_k):
        return weights
    # Stable order on (score, symbol index) so ties never depend on array layout.
    ordered = eligible[np.lexsort((eligible, scores[eligible]))]
    weights[ordered[-book.top_k:]] = book.gross / 2 / book.top_k
    weights[ordered[:book.bottom_k]] = -book.gross / 2 / book.bottom_k
    return weights


def _equity(cash: float, quantity: np.ndarray, marks: np.ndarray) -> float:
    held = quantity != 0
    return cash + float(np.dot(quantity[held], marks[held]))


def simulate(
    market: Market,
    book: Book,
    *,
    start: int,
    end: int,
    rebalance_at: Callable[[int], bool],
    detailed: bool = True,
) -> Simulation:
    """Run bars [start, end): the curve holds equity at each bar's close, starting with `start`."""
    count = len(market.symbols)
    quantity = np.zeros(count)
    entry = np.zeros(count)
    cash = book.starting_capital
    slip = book.slippage_bps / 10_000
    marks = np.where(np.isfinite(market.closes[start]), market.closes[start], np.nan)
    result = Simulation([], [])
    pending: np.ndarray | None = None

    def liquidate(index: int, prices: np.ndarray) -> None:
        """A short whose price reached twice its entry loses its isolated margin."""
        nonlocal cash
        for position in np.flatnonzero((quantity < 0) & np.isfinite(prices)):
            limit = entry[position] * LIQUIDATION_MULTIPLE
            if prices[position] >= limit:
                cash -= -quantity[position] * limit * (1 + book.fee_rate)
                if detailed:
                    result.liquidations.append({
                        "time": market.times[index], "symbol": market.symbols[position], "price": limit,
                    })
                quantity[position] = 0.0

    for index in range(start, end):
        opens, highs, closes = market.opens[index], market.highs[index], market.closes[index]
        # After a missing bar the open can already be past a short's limit: liquidate before trading.
        liquidate(index, opens)
        if pending is not None:
            open_marks = np.where(np.isfinite(opens), opens, marks)
            equity = _equity(cash, quantity, open_marks)
            tradable = np.isfinite(opens)
            delta = np.zeros(count)
            want = pending * equity / np.where(tradable, opens, 1.0)
            delta[tradable] = want[tradable] - quantity[tradable]
            delta[np.abs(delta * np.where(tradable, opens, 0)) < 1e-9] = 0
            for position in np.flatnonzero(delta):
                price = opens[position] * (1 + slip if delta[position] > 0 else 1 - slip)
                notional = abs(delta[position]) * price
                fee = notional * book.fee_rate
                before = quantity[position]
                after = before + delta[position]
                if after < 0 and (before >= 0 or after < before):
                    shorted = -after if before >= 0 else -delta[position]
                    held = 0.0 if before >= 0 else -before
                    entry[position] = (entry[position] * held + price * shorted) / (held + shorted)
                cash -= delta[position] * price + fee
                quantity[position] = after
                if detailed:
                    result.fills.append({
                        "time": market.times[index], "symbol": market.symbols[position],
                        "side": "BUY" if delta[position] > 0 else "SELL", "quantity": abs(delta[position]),
                        "price": price, "notional": notional, "fee": fee,
                        "slippage": abs(delta[position]) * opens[position] * slip,
                    })
            if detailed:
                result.rebalances.append({"time": market.times[index], "equity": equity, "weights": pending})
            pending = None
        liquidate(index, highs)
        marks = np.where(np.isfinite(closes), closes, marks)
        rates = market.funding[index]
        held = np.flatnonzero(quantity != 0)
        payment = 0.0
        for position in held:
            if not math.isfinite(rates[position]):
                result.missing_funding += 1
                continue
            payment -= rates[position] * quantity[position] * marks[position]
        if held.size:
            cash += payment
            if detailed and payment:
                result.funding_events.append((market.times[index], payment))
        result.equities.append(_equity(cash, quantity, marks))
        result.times.append(market.times[index])
        if index + 1 < end and rebalance_at(index):
            tradable = np.isfinite(market.opens[index + 1])
            pending = targets(market.scores[index], tradable, book)
    return result


def sharpe(equities: Sequence[float], bars_per_year: int) -> float | None:
    values = np.diff(np.asarray(equities)) / np.asarray(equities[:-1])
    if len(values) < 2:
        return None
    deviation = float(np.std(values, ddof=1))
    return float(np.mean(values)) / deviation * math.sqrt(bars_per_year) if deviation else None


def max_drawdown_pct(equities: Sequence[float]) -> float:
    curve = np.asarray(equities)
    peaks = np.maximum.accumulate(curve)
    return float(np.max((peaks - curve) / peaks) * 100) if len(curve) else 0.0


def _every(rebalance_bars: int, anchor: Callable[[int], int]) -> Callable[[int], bool]:
    return lambda index: (index - anchor(index)) % rebalance_bars == 0


def _fold_segment(sim: Simulation, low: int, high: int, bars_per_year: int, slip: float) -> dict:
    curve = sim.equities[max(low - 1, 0):high + 1]
    first, last = sim.times[low], sim.times[high]
    fills = [fill for fill in sim.fills if first <= fill["time"] <= last]
    funding = sum(amount for at, amount in sim.funding_events if first <= at <= last)
    turnover = sum(fill["notional"] for fill in fills)
    fees = sum(fill["fee"] for fill in fills)
    slippage = sum(fill["slippage"] for fill in fills)
    start_equity = curve[0]
    value = sharpe(curve, bars_per_year)
    return {
        "test_start": first,
        "test_end": last,
        "return_pct": (curve[-1] / start_equity - 1) * 100,
        "sharpe": value,
        "fills": len(fills),
        "turnover": turnover,
        "turnover_pct": turnover / start_equity * 100,
        "fees": fees,
        "slippage_cost": slippage,
        "funding_pnl": funding,
        "cost_pct": (fees + slippage - funding) / start_equity * 100,
        "liquidations": sum(first <= item["time"] <= last for item in sim.liquidations),
    }


def capacity(market: Market, sim: Simulation, *, capital: float, window: int = 30) -> dict | None:
    """Largest single-symbol position at `capital` as a share of its trailing median daily quote volume."""
    if market.quote_volume is None or not sim.rebalances:
        return None
    index_of = {time: index for index, time in enumerate(market.times)}
    worst = None
    for rebalance in sim.rebalances:
        index = index_of[rebalance["time"]]
        if index < window:
            continue
        volume = np.nanmedian(market.quote_volume[index - window:index], axis=0)
        share = np.abs(rebalance["weights"]) * capital / np.where(volume > 0, volume, np.nan)
        if np.all(np.isnan(share)):
            continue
        position = int(np.nanargmax(share))
        if worst is None or share[position] > worst["share"]:
            worst = {"time": rebalance["time"], "symbol": market.symbols[position], "share": float(share[position])}
    return worst


def walk_forward(
    market: Market,
    book: Book,
    *,
    rebalance_grid: Sequence[int],
    train_bars: int,
    test_bars: int,
    bars_per_year: int = 365,
    trials: int = 1,
    first_usable: int = 0,
) -> dict:
    """Per fold pick the rebalance with the best train Sharpe, then run the out-of-sample book once.

    The rebalance clock restarts at each fold's start (train) and at its test start (out of
    sample). `first_usable` drops leading bars before the first fold, e.g. score warm-up.
    """
    length = len(market.times)
    starts = [first_usable + start for start in fold_starts(length - first_usable, train_bars, test_bars)]
    if not starts:
        raise ValueError("insufficient_data")
    chosen, variances, in_sample = [], [], []
    for start in starts:
        end = start + train_bars
        tried = []
        for rebalance in rebalance_grid:
            sim = simulate(market, book, start=start, end=end,
                           rebalance_at=_every(rebalance, lambda _i, s=start: s), detailed=False)
            value = sharpe(sim.equities, bars_per_year)
            gain = sim.equities[-1] / sim.equities[0]
            tried.append(((value if value is not None else 0.0, gain), rebalance, value))
        best = max(tried, key=lambda item: item[0])
        chosen.append(best[1])
        in_sample.append(best[2])
        values = [item[0][0] for item in tried]
        variances.append(float(np.var(values, ddof=1)) if len(values) > 1 else 0.0)
    first_test = starts[0] + train_bars

    def fold_of(index: int) -> int:
        return min((index - first_test) // test_bars, len(starts) - 1)

    def rebalance_at(index: int) -> bool:
        fold = fold_of(index)
        return (index - (starts[fold] + train_bars)) % chosen[fold] == 0

    sim = simulate(market, book, start=first_test, end=length, rebalance_at=rebalance_at)
    slip = book.slippage_bps / 10_000
    folds = []
    for number, start in enumerate(starts):
        low = number * test_bars
        high = min(low + test_bars - 1, len(sim.times) - 1)
        folds.append({
            "train_start": market.times[start],
            "rebalance_bars": chosen[number],
            "in_sample_sharpe": in_sample[number],
            **_fold_segment(sim, low, high, bars_per_year, slip),
        })
    fitted = [value for value in in_sample if value is not None]
    in_sample_sharpe = sum(fitted) / len(fitted) if fitted else None
    oos_sharpe = sharpe(sim.equities, bars_per_year)
    efficiency = (oos_sharpe / in_sample_sharpe) if oos_sharpe is not None and in_sample_sharpe else None
    report = {
        "out_of_sample_sharpe": oos_sharpe,
        "in_sample_sharpe": in_sample_sharpe,
        "efficiency": efficiency,
        "folds": folds,
        "profitable_folds": sum(fold["return_pct"] > 0 for fold in folds),
        "sharpe_variance": sum(variances) / len(variances),
    }
    # Short round trips do not fit `trade_returns`; the deflated Sharpe and its bootstrap use returns only.
    robust = analyse(sim.equities, [], bars_per_year, trials=trials, trial_variance=report["sharpe_variance"])
    return {
        **report,
        "verdict": verdict({**report, "out_of_sample_sharpe": str(oos_sharpe or 0),
                            "efficiency": str(efficiency or 0)}),
        "fills": len(sim.fills),
        "return_pct": (sim.equities[-1] / sim.equities[0] - 1) * 100,
        "max_drawdown_pct": max_drawdown_pct(sim.equities),
        "funding_pnl": sum(amount for _at, amount in sim.funding_events),
        "fees": sum(fill["fee"] for fill in sim.fills),
        "liquidations": len(sim.liquidations),
        "missing_funding": sim.missing_funding,
        "deflated_sharpe": robust.deflated_sharpe if robust else None,
        "sharpe_ci": [robust.sharpe_low, robust.sharpe_high] if robust else None,
        "capacity_at_10k": capacity(market, sim, capital=10_000.0),
        "equity_curve": list(zip(sim.times, sim.equities, strict=True)),
    }
