"""Statistical robustness of a finished coin run (ADR 017).

Resampling statistics, not accounting: floats and a fixed seed, so the same
run always reports the same figures.
"""
from collections.abc import Sequence
from decimal import Decimal
from math import e, sqrt
from random import Random
from statistics import NormalDist, fmean, median, stdev

from .schemas import Robustness

SEED = 20261203
SAMPLES = 500
MIN_RETURNS = 30
_EULER = 0.5772156649015329
_NORMAL = NormalDist()


def _text(value: float | None) -> str | None:
    return None if value is None else f"{value:.4f}"


def _percentile(ordered: Sequence[float], share: float) -> float:
    return ordered[min(len(ordered) - 1, int(share * len(ordered)))]


def _sharpe(values: Sequence[float]) -> float | None:
    deviation = stdev(values)
    return fmean(values) / deviation if deviation else None


def bootstrap(returns: Sequence[float], periods_per_year: int, random: Random, samples: int = SAMPLES):
    """Circular block bootstrap of per-bar returns: sorted annualised Sharpes and total returns in percent.

    Blocks of about n^(1/3) bars keep the short-range dependence of the series.
    """
    count = len(returns)
    block = max(1, round(count ** (1 / 3)))
    sharpes, totals = [], []
    for _ in range(samples):
        sample = []
        while len(sample) < count:
            start = random.randrange(count)
            sample.extend(returns[(start + offset) % count] for offset in range(block))
        del sample[count:]
        sharpe = _sharpe(sample)
        sharpes.append(0.0 if sharpe is None else sharpe * sqrt(periods_per_year))
        total = 1.0
        for value in sample:
            total *= 1 + value
        totals.append((total - 1) * 100)
    return sorted(sharpes), sorted(totals)


def shuffled_drawdowns(trades: Sequence[float], random: Random, samples: int = SAMPLES) -> list[float]:
    """Sorted max drawdown in percent of the compounded trade returns in random orders."""
    drawdowns = []
    order = list(trades)
    for _ in range(samples):
        random.shuffle(order)
        equity = peak = 1.0
        worst = 0.0
        for value in order:
            equity *= 1 + value
            peak = max(peak, equity)
            worst = max(worst, 1 - equity / peak)
        drawdowns.append(worst * 100)
    return sorted(drawdowns)


def deflated_sharpe(returns: Sequence[float], trials: int, trial_variance: float) -> float | None:
    """Probability that the true per-bar Sharpe exceeds the best expected from `trials` skill-less tries.

    Bailey and Lopez de Prado (2014). With one trial the benchmark is zero and
    this is the probabilistic Sharpe ratio. `trial_variance` is the per-bar
    variance of the Sharpe across the tried parameter sets.
    """
    count = len(returns)
    sharpe = _sharpe(returns)
    if sharpe is None:
        return None
    mean, deviation = fmean(returns), stdev(returns)
    skew = fmean(((value - mean) / deviation) ** 3 for value in returns)
    kurtosis = fmean(((value - mean) / deviation) ** 4 for value in returns)
    benchmark = 0.0
    if trials > 1 and trial_variance > 0:
        benchmark = sqrt(trial_variance) * (
            (1 - _EULER) * _NORMAL.inv_cdf(1 - 1 / trials) + _EULER * _NORMAL.inv_cdf(1 - 1 / (trials * e))
        )
    spread = 1 - skew * sharpe + (kurtosis - 1) / 4 * sharpe ** 2
    if spread <= 0:
        return None
    return _NORMAL.cdf((sharpe - benchmark) * sqrt(count - 1) / sqrt(spread))


def trade_returns(fills, capital: float | None = None) -> list[float]:
    """Net return of each round trip, fees included; a position sold in parts is one trip.

    Portfolio fills are tracked per symbol; the trips come in closing order. With
    `capital` a trip's profit is measured against the whole account instead of its
    own cost: the capital plus everything realised outside the trip, partial sales
    of still open positions included.
    """
    result = []
    open_trips: dict = {}
    account = None if capital is None else Decimal(str(capital))
    for fill in fills:
        # Cost, proceeds, units held, cost of the units still held, profit realised so far.
        trip = open_trips.setdefault(getattr(fill, "symbol", None), [Decimal("0")] * 5)
        if fill.side == "BUY":
            trip[0] += Decimal(fill.notional) + Decimal(fill.fee)
            trip[2] += Decimal(fill.units)
            trip[3] += Decimal(fill.notional) + Decimal(fill.fee)
        elif trip[0]:
            proceeds = Decimal(fill.notional) - Decimal(fill.fee)
            sold = trip[3] * min(Decimal("1"), Decimal(fill.units) / trip[2])
            trip[1] += proceeds
            trip[2] -= Decimal(fill.units)
            trip[3] -= sold
            trip[4] += proceeds - sold
            if account is not None:
                account += proceeds - sold
            if trip[2] <= 0:
                if account is None:
                    result.append(float(trip[1] / trip[0] - 1))
                else:
                    before = account - trip[4]
                    result.append(max(-1.0, float(trip[4] / before)) if before > 0 else 0.0)
                trip[:] = [Decimal("0")] * 5
    return result


def analyse(
    equities: Sequence[float], fills, periods_per_year: int, *, trials: int = 1, trial_variance: float = 0.0,
) -> Robustness | None:
    """Confidence intervals and overfitting checks for a run; None when it is too short or flat."""
    returns = [current / previous - 1 for previous, current in zip(equities, equities[1:]) if previous]
    if len(returns) < MIN_RETURNS or not stdev(returns):
        return None
    random = Random(SEED)
    sharpes, totals = bootstrap(returns, periods_per_year, random)
    # Coins of a portfolio hold a part of the capital each, so their trips compound on the account.
    shared = any(getattr(fill, "symbol", None) for fill in fills)
    trades = trade_returns(fills, equities[0] if shared else None)
    drawdowns = shuffled_drawdowns(trades, random) if len(trades) >= 2 else None
    return Robustness(
        samples=SAMPLES,
        sharpe_low=_text(_percentile(sharpes, 0.05)),
        sharpe_high=_text(_percentile(sharpes, 0.95)),
        sharpe_p_value=_text(sum(value <= 0 for value in sharpes) / len(sharpes)),
        return_low_pct=_text(_percentile(totals, 0.05)),
        return_high_pct=_text(_percentile(totals, 0.95)),
        trades=len(trades),
        drawdown_median_pct=_text(median(drawdowns)) if drawdowns else None,
        drawdown_p95_pct=_text(_percentile(drawdowns, 0.95)) if drawdowns else None,
        trials=trials,
        deflated_sharpe=_text(deflated_sharpe(returns, trials, trial_variance / periods_per_year)),
    )
