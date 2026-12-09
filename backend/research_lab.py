"""Offline walk-forward research with a frozen configuration and a separate holdout."""

from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from decimal import Decimal, localcontext
from hashlib import sha256
from itertools import product

from quanttrading.engine import ACCOUNTING

from .coin_backtest import canonical_csv_bytes, simulate_coin
from .metrics import BARS_PER_YEAR
from .schemas import (
    BacktestResult, ResearchLabCostScenario, ResearchLabHoldout, ResearchLabReport, WalkForwardRequest,
)
from .sizing import ATR_PERIOD
from .walk_forward import _segment, walk_forward


def research_lab(
    bars: Sequence[Mapping],
    *,
    strategy: str,
    params: Mapping[str, int],
    search: WalkForwardRequest,
    interval: str,
    holdout_bars: int,
    cost_scenarios: Sequence[Mapping[str, Decimal | str | int]] | None = None,
    **simulation,
) -> BacktestResult:
    """Freeze the most frequent fold parameters, breaking ties by the latest tied fold.

    The result contains the walk-forward test curve and a report on the single
    holdout run. Custom cost scenarios supply `fee_rate` and `slippage_bps`.
    Each break-even is computed on the grid without interpolation, holding the
    other cost at its original value. Use the largest non-losing value, even
    when all values qualify, or None when none qualify or the slice is absent.
    """
    if holdout_bars <= 0:
        raise ValueError("insufficient_data")
    if cost_scenarios is not None and len(cost_scenarios) > 20:
        raise ValueError("too_many_cost_scenarios")

    training_and_test = bars[:-holdout_bars]
    result = walk_forward(
        training_and_test, strategy=strategy, params=params, search=search, interval=interval, **simulation,
    )
    report = result.walk_forward
    fold_params = [tuple(sorted(fold.params.items())) for fold in report.folds]
    selections = Counter(fold_params)
    frozen_params = dict(max(reversed(fold_params), key=selections.__getitem__))
    frozen_data_sha256 = sha256(canonical_csv_bytes(training_and_test)).hexdigest()
    frozen_at = datetime.now(timezone.utc).isoformat()

    warmup = min(ATR_PERIOD, len(bars) - holdout_bars)
    holdout = simulate_coin(
        bars[len(bars) - holdout_bars - warmup:], strategy=strategy, params=frozen_params,
        start=warmup, **simulation,
    )
    bars_per_year = BARS_PER_YEAR[interval]
    grid = (
        product(("0.0005", "0.001", "0.002"), (0, 5, 10)) if cost_scenarios is None
        else ((scenario["fee_rate"], scenario["slippage_bps"]) for scenario in cost_scenarios)
    )
    base_fee = Decimal(simulation["fee_rate"])
    base_slippage = Decimal(simulation.get("slippage_bps", 0))
    scenarios = []
    with localcontext(ACCOUNTING):
        holdout_segment = _segment(
            [Decimal(point.equity) for point in holdout.equity_curve], len(holdout.fills), bars_per_year,
        )
        for fee_rate, slippage_bps in grid:
            fee, slippage = Decimal(fee_rate), Decimal(slippage_bps)
            scenario = simulate_coin(
                training_and_test, strategy=strategy, params=frozen_params,
                **{**simulation, "fee_rate": fee, "slippage_bps": slippage},
            )
            segment = _segment(
                [Decimal(point.equity) for point in scenario.equity_curve], len(scenario.fills), bars_per_year,
            )
            scenarios.append(ResearchLabCostScenario(
                **segment.model_dump(), fee_rate=format(fee, "f"), slippage_bps=format(slippage, "f"),
            ))

    break_even_fee = max((
        Decimal(row.fee_rate) for row in scenarios
        if Decimal(row.slippage_bps) == base_slippage and Decimal(row.return_pct) >= 0
    ), default=None)
    break_even_slippage = max((
        Decimal(row.slippage_bps) for row in scenarios
        if Decimal(row.fee_rate) == base_fee and Decimal(row.return_pct) >= 0
    ), default=None)
    return result.model_copy(update={"research_lab": ResearchLabReport(
        walk_forward=report,
        holdout=ResearchLabHoldout(
            **holdout_segment.model_dump(), bars=holdout.summary.bars,
            start_time=holdout.equity_curve[0].time, end_time=holdout.equity_curve[-1].time,
        ),
        frozen_params=frozen_params,
        frozen_data_sha256=frozen_data_sha256,
        frozen_at=frozen_at,
        cost_scenarios=scenarios,
        break_even_fee_rate=format(break_even_fee, "f") if break_even_fee is not None else None,
        break_even_slippage_bps=format(break_even_slippage, "f") if break_even_slippage is not None else None,
    )})
