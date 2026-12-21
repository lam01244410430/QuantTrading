"""Parameter search validated out of sample.

Each fold picks the best parameter set on `train_bars` and trades the next
`test_bars` with it. The reported result is one simulation over every test
window, so no bar is traded with parameters that were fitted on it.
"""
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_EVEN, localcontext

from quanttrading import metrics as pure
from quanttrading.engine import ACCOUNTING

from .coin_backtest import _timestamp, simulate_coin
from .metrics import BARS_PER_YEAR
from .schemas import (
    BacktestResult, WalkForwardFold, WalkForwardReport, WalkForwardRequest, WalkForwardSegment,
    parameter_grid,
)
from .sizing import ATR_PERIOD
from .strategies import decide, indicators

_QUANTUM = Decimal("0.0001")
RESEARCH_APPROVAL_MIN_FOLDS = 4
RESEARCH_APPROVAL_MIN_FILLS = 10
RESEARCH_APPROVAL_MIN_FEE_RATE = Decimal("0.001")
RESEARCH_APPROVAL_MIN_SLIPPAGE_BPS = Decimal("5")
RESEARCH_APPROVAL_MAX_AGE = timedelta(days=30)
# Threshold raised by Lam from 0.5 to 0.6 on 2026-12-10 (0.5 was confirmed the
# same day, then raised for a stricter gate). A probability at or above 0.6
# means the true Sharpe has at least a 60% chance of exceeding the best
# expected skill-less trial.
RESEARCH_APPROVAL_MIN_DEFLATED_SHARPE = Decimal("0.6")


def _text(value: Decimal | None) -> str | None:
    return None if value is None else format(value.quantize(_QUANTUM, rounding=ROUND_HALF_EVEN), "f")


def _efficiency(in_sample_sharpe: Decimal | None, out_of_sample_sharpe: Decimal | None) -> str | None:
    if in_sample_sharpe is None or in_sample_sharpe <= 0 or out_of_sample_sharpe is None:
        return None
    return _text(out_of_sample_sharpe / in_sample_sharpe)


def fold_starts(bars: int, train_bars: int, test_bars: int) -> list[int]:
    """Train-window starts; the last test window ends on the newest bar."""
    if bars < train_bars + test_bars:
        return []
    return list(range((bars - train_bars) % test_bars, bars - train_bars - test_bars + 1, test_bars))


def segment_costs(fills, start_equity: Decimal, slippage_bps, funding_pnl: Decimal | None = None) -> dict:
    """Fees, traded notional and the modelled slippage of `fills`, with funding, against the window's start equity.

    Slippage is the fixed-bps model's cost on the traded notional (an estimate, not a measured fill).
    """
    fees = sum((Decimal(fill.fee) for fill in fills), Decimal("0"))
    turnover = sum((Decimal(fill.notional) for fill in fills), Decimal("0"))
    slippage = turnover * Decimal(slippage_bps) / Decimal("10000")
    cost = fees + slippage - (funding_pnl or Decimal("0"))
    return {
        "fees": _text(fees),
        "turnover": _text(turnover),
        "turnover_pct": _text(turnover / start_equity * 100) if start_equity > 0 else None,
        "slippage_cost": _text(slippage),
        "funding_pnl": _text(funding_pnl),
        "cost_pct": _text(cost / start_equity * 100) if start_equity > 0 else None,
    }


def _segment(
    equities: Sequence[Decimal],
    fills: int | Sequence,
    bars_per_year: int,
    *,
    slippage_bps=0,
    funding_pnl: Decimal | None = None,
) -> WalkForwardSegment:
    """`fills` is the window's fills, or only their count when the fill list was not kept (no costs then)."""
    peak = drawdown = Decimal("0")
    for equity in equities:
        peak = max(peak, equity)
        if peak > 0:
            drawdown = max(drawdown, (peak - equity) / peak * 100)
    costs = {} if isinstance(fills, int) else segment_costs(fills, equities[0], slippage_bps, funding_pnl)
    return WalkForwardSegment(
        return_pct=_text((equities[-1] / equities[0] - 1) * 100),
        sharpe=_text(pure.sharpe(equities, bars_per_year)),
        max_drawdown_pct=_text(drawdown),
        fills=fills if isinstance(fills, int) else len(fills),
        **costs,
    )


def walk_forward(
    bars: Sequence[Mapping],
    *,
    strategy: str,
    params: Mapping[str, int],
    search: WalkForwardRequest,
    interval: str,
    **simulation,
) -> BacktestResult:
    starts = fold_starts(len(bars), search.train_bars, search.test_bars)
    if not starts:
        raise ValueError("insufficient_data")
    bars_per_year = BARS_PER_YEAR[interval]
    slippage_bps = simulation.get("slippage_bps", 0)
    grid = parameter_grid(strategy, dict(params), search.grid)
    with localcontext(ACCOUNTING):
        closes = [Decimal(bar["close"]) for bar in bars]
        series: dict[tuple, list] = {}

        def values(candidate):
            # Computed once for all folds: the value at a bar never depends on a later bar.
            key = tuple(sorted(candidate.items()))
            if key not in series:
                series[key] = indicators(strategy, candidate, closes)
            return series[key]

        def run(candidate_for, start, end, offset=0):
            def decide_at(index, position_open):
                index += offset
                candidate = candidate_for(index)
                return decide(strategy, candidate, values(candidate)[index], closes[index], position_open)
            return simulate_coin(
                bars[offset:end], strategy=strategy, params=params, start=start - offset,
                decide_at=decide_at, **simulation,
            )

        def equities(result):
            return [Decimal(point.equity) for point in result.equity_curve]

        chosen = []
        spreads = []
        for start in starts:
            end = start + search.train_bars
            best = None
            tried = []
            for candidate in grid:
                # Only the train window is passed, so a fold costs the same however long the history is.
                # The bars before the window only feed the volatility of its first entries.
                result = run(lambda _index: candidate, start, end, max(0, start - ATR_PERIOD))
                curve = equities(result)
                gain = curve[-1] / curve[0]
                sharpe = pure.sharpe(curve, bars_per_year)
                score = (
                    (gain, Decimal("0")) if search.objective == "return"
                    else (sharpe or Decimal("0"), gain)
                )
                tried.append(sharpe or Decimal("0"))
                # Strictly better only: the first grid point wins a tie, so the choice is deterministic.
                if best is None or score > best[0]:
                    best = (score, candidate, _segment(curve, result.fills, bars_per_year, slippage_bps=slippage_bps), sharpe)
            chosen.append(best)
            mean = sum(tried, Decimal("0")) / len(tried)
            spreads.append(
                sum(((value - mean) ** 2 for value in tried), Decimal("0")) / (len(tried) - 1)
                if len(tried) > 1 else Decimal("0")
            )

        first_test = starts[0] + search.train_bars
        # A decision at a bar's close fills on the next bar, so it uses that bar's fold.
        result = run(
            lambda index: chosen[(index + 1 - first_test) // search.test_bars][1], first_test, len(bars),
        )
        curve = equities(result)
        times = [point.time for point in result.equity_curve]
        folds = []
        for number, (start, (_, candidate, in_sample, _)) in enumerate(zip(starts, chosen)):
            low = number * search.test_bars
            high = low + search.test_bars - 1
            folds.append(WalkForwardFold(
                train_start=_timestamp(bars[start]["open_ts"]),
                test_start=times[low],
                test_end=times[high],
                params=candidate,
                in_sample=in_sample,
                out_of_sample=_segment(
                    # From the close before the window to its last close; the first window starts flat.
                    curve[max(low - 1, 0):high + 1],
                    [fill for fill in result.fills if times[low] <= fill.fill_time <= times[high]],
                    bars_per_year,
                    slippage_bps=slippage_bps,
                ),
            ))
        fitted = [sharpe for _, _, _, sharpe in chosen if sharpe is not None]
        in_sample_sharpe = sum(fitted, Decimal("0")) / len(fitted) if fitted else None
        out_of_sample_sharpe = pure.sharpe(curve, bars_per_year)
        report = WalkForwardReport(
            train_bars=search.train_bars,
            test_bars=search.test_bars,
            objective=search.objective,
            combinations=len(grid),
            folds=folds,
            in_sample_sharpe=_text(in_sample_sharpe),
            out_of_sample_sharpe=_text(out_of_sample_sharpe),
            efficiency=_efficiency(in_sample_sharpe, out_of_sample_sharpe),
            profitable_folds=sum(Decimal(fold.out_of_sample.return_pct) > 0 for fold in folds),
            sharpe_variance=_text(sum(spreads, Decimal("0")) / len(spreads)),
        )
    return result.model_copy(update={"walk_forward": report})


def verdict(report) -> str:
    """`good`: profitable out of sample in most windows and at least half as good as in sample.

    `bad`: no out-of-sample edge. `weak`: anything between. `report` is a WalkForwardReport or its JSON.
    """
    read = report.get if isinstance(report, dict) else lambda key: getattr(report, key)
    if Decimal(read("out_of_sample_sharpe") or 0) <= 0:
        return "bad"
    solid = Decimal(read("efficiency") or 0) >= Decimal("0.5")
    return "good" if solid and read("profitable_folds") * 2 > len(read("folds")) else "weak"


def _approval_time(value):
    if isinstance(value, datetime):
        result = value
    elif isinstance(value, (int, float, Decimal)):
        try:
            result = datetime.fromtimestamp(float(value), timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    elif isinstance(value, str):
        try:
            result = (
                datetime.fromtimestamp(float(value), timezone.utc)
                if value.isdigit() else datetime.fromisoformat(value.replace("Z", "+00:00"))
            )
        except (OverflowError, OSError, ValueError):
            return None
    else:
        return None
    if result.tzinfo is None:
        result = result.replace(tzinfo=timezone.utc)
    return result.astimezone(timezone.utc)


def research_approval(run_row, now: datetime) -> str | None:
    return research_approval_detail(run_row, now)["reason"]


def research_approval_detail(run_row, now: datetime) -> dict:
    """Report gate inputs and the first rejection in approval order."""
    result = run_row.get("result") or {}
    report = result.get("walk_forward")
    robustness = result.get("robustness")
    if not isinstance(robustness, Mapping):
        robustness = {}
    trials = robustness.get("trials")
    deflated = robustness.get("deflated_sharpe")
    checks = {
        "verdict": None,
        "data_gap": None,
        "folds": None,
        "fills": None,
        "costs": None,
        "freshness": None,
        "trials": trials if type(trials) is int else None,
        "deflated_sharpe": str(deflated) if deflated is not None else None,
        "min_deflated_sharpe": str(RESEARCH_APPROVAL_MIN_DEFLATED_SHARPE),
    }

    def decision(reason: str | None = None) -> dict:
        return {"approved": reason is None, "reason": reason, "checks": checks}

    try:
        if report:
            checks["verdict"] = verdict(report)
    except (KeyError, TypeError, ValueError, InvalidOperation):
        pass
    if checks["verdict"] != "good":
        return decision("research_not_approved")
    history = result.get("history") or {}
    checks["data_gap"] = int(history.get("missing_bars") or 0) > 0
    if checks["data_gap"]:
        return decision("research_data_gap")
    folds = report.get("folds")
    checks["folds"] = len(folds) if isinstance(folds, list) else None
    if not isinstance(folds, list) or len(folds) < RESEARCH_APPROVAL_MIN_FOLDS:
        return decision("research_too_few_folds")
    try:
        fills = sum(int(fold["out_of_sample"]["fills"]) for fold in folds)
    except (KeyError, TypeError, ValueError):
        fills = 0
    checks["fills"] = fills
    if fills < RESEARCH_APPROVAL_MIN_FILLS:
        return decision("research_too_few_trades")
    request = run_row.get("request") or {}
    fee_rate = str(request.get("fee_rate", "0"))
    slippage_bps = str(request.get("slippage_bps", "0"))
    try:
        costs_pass = (
            Decimal(fee_rate) >= RESEARCH_APPROVAL_MIN_FEE_RATE
            and Decimal(slippage_bps) >= RESEARCH_APPROVAL_MIN_SLIPPAGE_BPS
        )
    except (InvalidOperation, TypeError, ValueError):
        costs_pass = False
    checks["costs"] = {"fee_rate": fee_rate, "slippage_bps": slippage_bps, "passed": costs_pass}
    if not costs_pass:
        return decision("research_no_costs")
    created_at = _approval_time(run_row.get("created_at"))
    last_test_end = _approval_time(folds[-1].get("test_end"))
    now = _approval_time(now)
    fresh = (
        created_at is not None and last_test_end is not None and now is not None
        and now - RESEARCH_APPROVAL_MAX_AGE <= created_at <= now
        and now - RESEARCH_APPROVAL_MAX_AGE <= last_test_end <= now
    )
    checks["freshness"] = {
        "created_at": created_at.isoformat() if created_at is not None else None,
        "last_test_end": last_test_end.isoformat() if last_test_end is not None else None,
        "passed": fresh,
    }
    if not fresh:
        return decision("research_stale")

    if checks["trials"] is None or trials < 1 or deflated is None:
        return decision("research_no_deflated_sharpe")
    try:
        probability = Decimal(checks["deflated_sharpe"])
    except InvalidOperation:
        return decision("research_no_deflated_sharpe")
    if not probability.is_finite():
        return decision("research_no_deflated_sharpe")
    if probability < RESEARCH_APPROVAL_MIN_DEFLATED_SHARPE:
        return decision("research_deflated_sharpe_low")
    return decision()
