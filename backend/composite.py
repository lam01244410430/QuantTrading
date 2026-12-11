"""Multi-factor scores and fold-local IC weighting (ADR 024)."""
import math
from collections.abc import Mapping, Sequence
from decimal import Decimal, ROUND_HALF_EVEN, localcontext
from typing import Literal

import numpy as np
from quanttrading import metrics as pure
from quanttrading.engine import ACCOUNTING

from . import features
from .alpha_study import _cross_section_records, _forward_returns, _spearman, _standardize_ranks
from .coin_backtest import _timestamp, simulate_coin
from .metrics import BARS_PER_YEAR
from .schemas import (
    BacktestResult, CompositeComponent, CompositeFoldReport, CompositeReport,
    CompositeScore, CompositeSignalSpec, CompositeStrategy, WalkForwardFold, WalkForwardReport,
    WalkForwardRequest,
)
from .sizing import ATR_PERIOD
from .walk_forward import _efficiency, _segment, _text as _walk_forward_text, fold_starts

_REPORT_QUANTUM = Decimal("0.0001")
_IC_EPSILON = 1e-12


def component_features(series, components: Sequence[CompositeComponent]):
    symbols = list(series)
    values: dict[tuple[str, int], dict[str, list[float | None]]] = {}
    for component in components:
        key = (component.feature, component.period)
        if component.feature in features.CROSS_SECTION_FEATURES:
            # Cross-section features (e.g. btc_lag_response,
            # entry_weekday_relative_return) need the whole series;
            # panel and rotation share this one computation.
            values[key] = features.compute_cross_section(
                component.feature, component.period, series,
            )
        else:
            values[key] = {
                symbol: features.compute(component.feature, component.period, series[symbol])
                for symbol in symbols
            }
    return values


def equal_weights(components: Sequence[CompositeComponent]) -> list[float]:
    return [1 / len(components)] * len(components)


def rolling_zscores(values: Sequence[float | None], window: int) -> list[float | None]:
    scores: list[float | None] = [None] * len(values)
    if window > len(values):
        return scores
    if window == 1:
        return [
            None if value is None else 0.0 if math.isfinite(float(value)) else float("nan")
            for value in values
        ]

    defined_values = np.fromiter(
        (value is not None for value in values),
        dtype=np.bool_,
        count=len(values),
    )
    values_array = np.asarray(
        [0.0 if value is None else value for value in values],
        dtype=np.float64,
    )
    windows = np.lib.stride_tricks.sliding_window_view(values_array, window)
    defined = np.lib.stride_tricks.sliding_window_view(defined_values, window).all(axis=1)
    if not defined.any():
        return scores

    samples = windows[defined]
    minimum = samples.min(axis=1)
    maximum = samples.max(axis=1)
    mean = samples.mean(axis=1)
    deviation = samples.std(axis=1, ddof=1)
    latest = samples[:, -1]
    zero = (minimum == maximum) | (deviation == 0)
    scores_for_windows = np.zeros(len(samples), dtype=np.float64)
    usable = ~zero
    scores_for_windows[usable] = (latest[usable] - mean[usable]) / deviation[usable]
    for index, score in zip(np.flatnonzero(defined) + window - 1, scores_for_windows, strict=True):
        scores[int(index)] = float(score)
    return scores


def time_series_component_zscores(
    values: Mapping[tuple[str, int], Mapping[str, Sequence[float | None]]],
    components: Sequence[CompositeComponent],
    symbol: str,
    window: int,
) -> list[list[float | None]]:
    return [
        rolling_zscores(values[(component.feature, component.period)][symbol], window)
        for component in components
    ]


def time_series_scores(
    zscores: Sequence[Sequence[float | None]],
    components: Sequence[CompositeComponent],
    weights: Sequence[float],
    *,
    start: int = 0,
    end: int | None = None,
) -> list[float | None]:
    length = len(zscores[0]) if zscores else 0
    start = max(0, start)
    end = length if end is None else min(length, end)
    result: list[float | None] = [None] * (end - start)
    if len(weights) != len(components) or math.fsum(weights) <= 0:
        return result
    for index in range(start, end):
        values = [series[index] for series in zscores]
        if any(value is None for value in values):
            continue
        result[index - start] = math.fsum(
            weights[offset] * (1 if component.direction == "high" else -1) * values[offset]
            for offset, (component, value) in enumerate(zip(components, values, strict=True))
            if value is not None
        )
    return result


def _time_series_scores_for_bars(
    bars: Sequence[Mapping],
    components: Sequence[CompositeComponent],
    weights: Sequence[float],
    window: int,
) -> list[float | None]:
    values = component_features({"coin": bars}, components)
    zscores = time_series_component_zscores(
        values, components, "coin", window,
    )
    return time_series_scores(zscores, components, weights)


def cross_section_component_zscores(
    values: Mapping[tuple[str, int], Mapping[str, Sequence[float | None]]],
    components: Sequence[CompositeComponent],
    symbols: Sequence[str],
    length: int,
) -> list[dict[str, list[float | None]]]:
    result = [
        {symbol: [None] * length for symbol in symbols}
        for _ in components
    ]
    for index in range(length):
        eligible = [
            symbol for symbol in symbols
            if all(
                values[(component.feature, component.period)][symbol][index] is not None
                for component in components
            )
        ]
        if not eligible:
            continue
        for component_index, component in enumerate(components):
            component_values = [
                values[(component.feature, component.period)][symbol][index]
                for symbol in eligible
            ]
            defined = [value for value in component_values if value is not None]
            if len(defined) == 1 or all(value == defined[0] for value in defined):
                normalized = [0.0] * len(eligible)
            else:
                mean = math.fsum(defined) / len(defined)
                deviation = math.sqrt(
                    math.fsum((value - mean) ** 2 for value in defined) / len(defined)
                )
                normalized = [
                    0.0 if deviation == 0 else (value - mean) / deviation
                    for value in defined
                ]
            for symbol, value in zip(eligible, normalized, strict=True):
                result[component_index][symbol][index] = value
    return result


def cross_section_score_at(
    zscores: Sequence[Mapping[str, Sequence[float | None]]],
    components: Sequence[CompositeComponent],
    weights: Sequence[float] | None,
    symbol: str,
    index: int,
) -> float | None:
    if weights is None or len(weights) != len(components) or math.fsum(weights) <= 0:
        return None
    values = [series[symbol][index] for series in zscores]
    if any(value is None for value in values):
        return None
    return math.fsum(
        weights[offset] * (1 if component.direction == "high" else -1) * values[offset]
        for offset, (component, value) in enumerate(zip(components, values, strict=True))
        if value is not None
    )


def cross_section_scores(
    zscores: Sequence[Mapping[str, Sequence[float | None]]],
    components: Sequence[CompositeComponent],
    weights: Sequence[float],
    symbols: Sequence[str],
    length: int,
) -> dict[str, list[float | None]]:
    return {
        symbol: [
            cross_section_score_at(zscores, components, weights, symbol, index)
            for index in range(length)
        ]
        for symbol in symbols
    }


def weights_from_ics(ics: Sequence[float | None]) -> list[float]:
    positive = [
        value if value is not None and value > _IC_EPSILON else 0.0
        for value in ics
    ]
    total = math.fsum(positive)
    return [value / total for value in positive] if total else [0.0] * len(positive)


def _targets(series, horizon: int):
    return {symbol: _forward_returns(bars, horizon) for symbol, bars in series.items()}


def _signed_component_values(
    values: Mapping[tuple[str, int], Mapping[str, Sequence[float | None]]],
    components: Sequence[CompositeComponent],
) -> dict[tuple[str, int], dict[str, list[float | None]]]:
    signed = {}
    for component in components:
        direction = 1 if component.direction == "high" else -1
        key = (component.feature, component.period)
        signed[key] = {
            symbol: [
                None if value is None else direction * value
                for value in values[key][symbol]
            ]
            for symbol in values[key]
        }
    return signed


def estimate_cross_section_ics(
    series,
    values,
    components: Sequence[CompositeComponent],
    *,
    start: int,
    end: int,
    horizon: int,
    targets: Mapping[str, Sequence[float | None]] | None = None,
    signed_values: Mapping[
        tuple[str, int], Mapping[str, Sequence[float | None]]
    ] | None = None,
) -> list[float | None]:
    targets = _targets(series, horizon) if targets is None else targets
    signed_values = (
        _signed_component_values(values, components)
        if signed_values is None else signed_values
    )
    pair_end = min(end - horizon - 1, len(next(iter(series.values()))) - horizon - 1)
    if pair_end <= start:
        raise ValueError("insufficient_data")
    ics: list[float | None] = []
    for component in components:
        signed = signed_values[(component.feature, component.period)]
        has_pairs = any(
            sum(
                signed[symbol][index] is not None and targets[symbol][index] is not None
                for symbol in series
            ) >= 3
            for index in range(start, pair_end)
        )
        if not has_pairs:
            raise ValueError("insufficient_data")
        records = _cross_section_records(signed, targets, start, pair_end)
        ics.append(math.fsum(value for _, value in records) / len(records) if records else None)
    return ics


def estimate_time_series_ics(
    bars: Sequence[Mapping],
    zscores: Sequence[Sequence[float | None]],
    components: Sequence[CompositeComponent],
    *,
    start: int,
    end: int,
    horizon: int,
    targets: Sequence[float | None] | None = None,
) -> list[float | None]:
    targets = _forward_returns(bars, horizon) if targets is None else targets
    pair_end = min(end - horizon - 1, len(bars) - horizon - 1)
    if pair_end <= start:
        raise ValueError("insufficient_data")
    ics = []
    right_ranks_by_indices = {}
    for offset, component in enumerate(components):
        direction = 1 if component.direction == "high" else -1
        indices = [
            index
            for index in range(start, pair_end)
            if zscores[offset][index] is not None and targets[index] is not None
        ]
        if not indices:
            raise ValueError("insufficient_data")
        values = [direction * zscores[offset][index] for index in indices]
        target_values = [targets[index] for index in indices]
        key = tuple(indices)
        if key not in right_ranks_by_indices:
            right_ranks_by_indices[key] = _standardize_ranks(target_values)
        right_ranks = right_ranks_by_indices[key]
        ics.append(
            None if right_ranks is None
            else _spearman(values, target_values, right_ranks=right_ranks)
        )
    return ics


def _format_values(values: Sequence[float | None]) -> list[str | None]:
    return [
        None if value is None else format(
            Decimal(str(value)).quantize(_REPORT_QUANTUM, rounding=ROUND_HALF_EVEN),
            "f",
        )
        for value in values
    ]


def _format_weights(weights: Sequence[float]) -> list[str]:
    return [
        "0" if value == 0 else format(
            Decimal(str(value)).quantize(_REPORT_QUANTUM, rounding=ROUND_HALF_EVEN),
            "f",
        )
        for value in weights
    ]


def build_report(
    score: CompositeScore,
    mode: str,
    weights: Sequence[float],
    folds: list[CompositeFoldReport] | None = None,
) -> CompositeReport:
    return CompositeReport(
        mode=mode,
        components=score.components,
        weighting=score.weighting,
        ic_horizon=score.ic_horizon,
        weights=_format_weights(weights),
        folds=folds,
    )


def _strategy(value: CompositeStrategy | Mapping) -> CompositeStrategy:
    return value if isinstance(value, CompositeStrategy) else CompositeStrategy.model_validate(value)


def _decision(score: float | None, position_open: bool, entry: float, exit: float):
    if position_open:
        return "SELL" if score is None or score < exit else None
    return "BUY" if score is not None and score > entry else None


def composite_signal(
    spec: CompositeSignalSpec | Mapping,
    bars: Sequence[Mapping],
    position_open: bool,
) -> Literal["BUY", "SELL"] | None:
    spec = spec if isinstance(spec, CompositeSignalSpec) else CompositeSignalSpec.model_validate(spec)
    scores = _time_series_scores_for_bars(
        bars,
        spec.components,
        [float(weight) for weight in spec.weights],
        spec.zscore_bars,
    )
    return _decision(
        scores[-1] if scores else None,
        position_open,
        float(Decimal(spec.entry)),
        float(Decimal(spec.exit)),
    )


def simulate_composite(
    bars: Sequence[Mapping],
    *,
    composite: CompositeStrategy | Mapping,
    allocation_pct: Decimal,
    fee_rate: Decimal,
    starting_capital: Decimal,
    source_label: str,
    slippage_bps: Decimal = Decimal("0"),
    start: int = 0,
) -> BacktestResult:
    composite = _strategy(composite)
    score = composite.score
    if score.weighting == "ic":
        raise ValueError("composite: IC weighting requires walk-forward")
    weights = equal_weights(score.components)
    scores = _time_series_scores_for_bars(
        bars, score.components, weights, composite.zscore_bars,
    )
    if not any(value is not None for value in scores[start:max(start, len(bars) - 1)]):
        raise ValueError("insufficient_data")
    entry, exit = float(Decimal(composite.entry)), float(Decimal(composite.exit))
    result = simulate_coin(
        bars,
        strategy="composite",
        params={},
        allocation_pct=Decimal(allocation_pct),
        fee_rate=Decimal(fee_rate),
        starting_capital=Decimal(starting_capital),
        source_label=source_label,
        slippage_bps=Decimal(slippage_bps),
        start=start,
        decide_at=lambda index, position_open: _decision(
            scores[index], position_open, entry, exit,
        ),
    )
    return result.model_copy(update={
        "composite": build_report(score, "time_series", weights),
    })


def walk_forward_composite(
    bars: Sequence[Mapping],
    *,
    composite: CompositeStrategy | Mapping,
    search: WalkForwardRequest,
    interval: str,
    allocation_pct: Decimal,
    fee_rate: Decimal,
    starting_capital: Decimal,
    source_label: str,
    slippage_bps: Decimal = Decimal("0"),
) -> BacktestResult:
    composite = _strategy(composite)
    score = composite.score
    starts = fold_starts(len(bars), search.train_bars, search.test_bars)
    if not starts:
        raise ValueError("insufficient_data")
    grid = sorted(set(search.grid["zscore_bars"]))
    if not grid:
        raise ValueError("insufficient_data")
    values = component_features({"coin": bars}, score.components)
    zscores = {
        candidate: time_series_component_zscores(
            values, score.components, "coin", candidate,
        )
        for candidate in grid
    }
    targets = (
        _forward_returns(bars, score.ic_horizon)
        if score.weighting == "ic" else None
    )
    entry, exit = float(Decimal(composite.entry)), float(Decimal(composite.exit))
    bars_per_year = BARS_PER_YEAR[interval]
    capital = Decimal(starting_capital)

    def run(scores, start, end, offset=0, score_start=0):
        def decide_at(index, position_open):
            actual = index + offset
            return _decision(scores[actual - score_start], position_open, entry, exit)

        return simulate_coin(
            bars[offset:end],
            strategy="composite",
            params={},
            allocation_pct=Decimal(allocation_pct),
            fee_rate=Decimal(fee_rate),
            starting_capital=capital,
            source_label=source_label,
            slippage_bps=Decimal(slippage_bps),
            start=start - offset,
            decide_at=decide_at,
        )

    def equities(result):
        return [Decimal(point.equity) for point in result.equity_curve]

    chosen = []
    variances = []
    with localcontext(ACCOUNTING):
        for start in starts:
            end = start + search.train_bars
            best = None
            tried = []
            for candidate in grid:
                candidate_zscores = zscores[candidate]
                if score.weighting == "ic":
                    ics = estimate_time_series_ics(
                        bars, candidate_zscores, score.components,
                        start=start, end=end, horizon=score.ic_horizon,
                        targets=targets,
                    )
                    weights = weights_from_ics(ics)
                else:
                    ics = [None] * len(score.components)
                    weights = equal_weights(score.components)
                offset = max(0, start - ATR_PERIOD)
                candidate_scores = time_series_scores(
                    candidate_zscores, score.components, weights,
                    start=offset, end=end,
                )
                result = run(candidate_scores, start, end, offset, offset)
                curve = equities(result)
                gain = curve[-1] / curve[0]
                sharpe = pure.sharpe(curve, bars_per_year)
                objective = (
                    (gain, Decimal("0")) if search.objective == "return"
                    else (sharpe or Decimal("0"), gain)
                )
                tried.append(sharpe or Decimal("0"))
                if best is None or objective > best[0]:
                    best = (
                        objective, candidate, _segment(curve, len(result.fills), bars_per_year),
                        sharpe, ics, weights,
                    )
            chosen.append(best)
            mean = sum(tried, Decimal("0")) / len(tried)
            variances.append(
                sum(((value - mean) ** 2 for value in tried), Decimal("0")) / (len(tried) - 1)
                if len(tried) > 1 else Decimal("0")
            )

        first_test = starts[0] + search.train_bars

        test_scores: list[float | None] = [None] * len(bars)
        for fold, selected in enumerate(chosen):
            _, candidate, _, _, _, weights = selected
            score_start = max(first_test, first_test + fold * search.test_bars - 1)
            score_end = min(
                first_test + (fold + 1) * search.test_bars - 1,
                len(bars) - 1,
            )
            if score_start < score_end:
                fold_scores = time_series_scores(
                    zscores[candidate],
                    score.components,
                    weights,
                    start=score_start,
                    end=score_end,
                )
                test_scores[score_start:score_end] = fold_scores
        result = run(
            test_scores,
            first_test,
            len(bars),
        )
        curve = equities(result)
        times = [point.time for point in result.equity_curve]
        walk_folds = []
        composite_folds = []
        for number, (start, selected) in enumerate(zip(starts, chosen, strict=True)):
            _, candidate, in_sample, _, ics, weights = selected
            low = number * search.test_bars
            high = low + search.test_bars - 1
            walk_folds.append(WalkForwardFold(
                train_start=_timestamp(bars[start]["open_ts"]),
                test_start=times[low],
                test_end=times[high],
                params={"zscore_bars": candidate},
                in_sample=in_sample,
                out_of_sample=_segment(
                    curve[max(low - 1, 0):high + 1],
                    sum(times[low] <= fill.fill_time <= times[high] for fill in result.fills),
                    bars_per_year,
                ),
            ))
            composite_folds.append(CompositeFoldReport(
                test_start=times[low],
                ics=_format_values(ics),
                weights=_format_weights(weights),
            ))
        fitted = [selected[3] for selected in chosen if selected[3] is not None]
        in_sample_sharpe = sum(fitted, Decimal("0")) / len(fitted) if fitted else None
        out_of_sample_sharpe = pure.sharpe(curve, bars_per_year)
        report = WalkForwardReport(
            train_bars=search.train_bars,
            test_bars=search.test_bars,
            objective=search.objective,
            combinations=len(grid),
            folds=walk_folds,
            in_sample_sharpe=(
                _walk_forward_text(in_sample_sharpe) if in_sample_sharpe is not None else None
            ),
            out_of_sample_sharpe=(
                _walk_forward_text(out_of_sample_sharpe) if out_of_sample_sharpe is not None else None
            ),
            efficiency=_efficiency(in_sample_sharpe, out_of_sample_sharpe),
            profitable_folds=sum(
                Decimal(fold.out_of_sample.return_pct) > 0 for fold in walk_folds
            ),
            sharpe_variance=_walk_forward_text(
                sum(variances, Decimal("0")) / len(variances),
            ),
        )
        composite_report = build_report(
            score, "time_series", chosen[-1][5], composite_folds,
        )
    return result.model_copy(update={
        "walk_forward": report,
        "composite": composite_report,
    })
