"""Walk-forward logistic-model signal (ADR 025)."""
from collections.abc import Mapping, Sequence
from decimal import Decimal, ROUND_HALF_EVEN, localcontext
import math

import numpy as np
from quanttrading import metrics as pure
from quanttrading.engine import ACCOUNTING

from . import composite
from .alpha_study import _forward_returns
from .coin_backtest import _timestamp, simulate_coin
from .metrics import BARS_PER_YEAR
from .schemas import (
    BacktestResult,
    CompositeComponent,
    LogisticFoldReport,
    LogisticReport,
    LogisticStrategy,
    WalkForwardFold,
    WalkForwardReport,
    WalkForwardRequest,
)
from .sizing import ATR_PERIOD
from .walk_forward import _efficiency, _segment, _text as _walk_forward_text, fold_starts

_DIAGNOSTIC_QUANTUM = Decimal("0.000001")
_SIGMOID_EPSILON = 1e-12


def _sigmoid(values: np.ndarray) -> np.ndarray:
    values = np.asarray(values, dtype=np.float64)
    result = np.empty_like(values)
    positive = values >= 0
    result[positive] = 1.0 / (1.0 + np.exp(-values[positive]))
    exponent = np.exp(values[~positive])
    result[~positive] = exponent / (1.0 + exponent)
    return result


def _log_loss(probability: float, label: int) -> float:
    probability = min(max(probability, _SIGMOID_EPSILON), 1.0 - _SIGMOID_EPSILON)
    return -(
        label * math.log(probability)
        + (1 - label) * math.log1p(-probability)
    )


def _diagnostic(value: float | Decimal | None) -> str | None:
    if value is None:
        return None
    return format(
        Decimal(str(value)).quantize(_DIAGNOSTIC_QUANTUM, rounding=ROUND_HALF_EVEN),
        "f",
    )


def training_indices(
    x_defined: Sequence[bool],
    labels: Sequence[int | None],
    start: int,
    end: int,
    horizon: int,
) -> list[int]:
    """Return defined samples after purging labels that reach past the train window."""
    first_defined = next((index for index, defined in enumerate(x_defined) if defined), len(x_defined))
    first = max(start, first_defined)
    stop = min(end - 2 * horizon - 1, len(x_defined), len(labels))
    return [
        index for index in range(first, max(first, stop))
        if x_defined[index] and labels[index] is not None
    ]


def fit_logistic(
    X: Sequence[Sequence[float]],
    y: Sequence[int],
    l2: float,
) -> tuple[float, list[float]] | None:
    """Fit penalized binary logistic regression with Newton's method."""
    if len(X) == 0 and len(y) == 0:
        return None
    matrix = np.asarray(X, dtype=np.float64)
    labels = np.asarray(y, dtype=np.float64)
    if matrix.ndim != 2 or labels.ndim != 1 or len(matrix) != len(labels):
        raise ValueError("X and y have incompatible shapes")
    sample_count, feature_count = matrix.shape
    if sample_count < 2 * (feature_count + 1) or np.unique(labels).size < 2:
        return None

    design = np.column_stack((np.ones(sample_count, dtype=np.float64), matrix))
    penalty = np.diag(np.r_[0.0, np.full(feature_count, float(l2))])
    coefficients = np.zeros(feature_count + 1, dtype=np.float64)
    for _ in range(50):
        probabilities = _sigmoid(design @ coefficients)
        gradient = design.T @ (probabilities - labels) / sample_count + penalty @ coefficients
        curvature = probabilities * (1.0 - probabilities)
        hessian = (design.T @ (design * curvature[:, None])) / sample_count + penalty
        delta = np.linalg.solve(hessian, gradient)
        coefficients -= delta
        if np.all(np.abs(delta) < 1e-10):
            break
    return float(coefficients[0]), [float(value) for value in coefficients[1:]]


def _strategy(value: LogisticStrategy | Mapping) -> LogisticStrategy:
    return value if isinstance(value, LogisticStrategy) else LogisticStrategy.model_validate(value)


def _predict_range(
    zscores: Sequence[Sequence[float | None]],
    model: tuple[float, Sequence[float]] | None,
    start: int,
    end: int,
) -> list[float | None]:
    probabilities: list[float | None] = [None] * max(0, end - start)
    if model is None:
        return probabilities
    indices = [
        index for index in range(start, end)
        if all(series[index] is not None for series in zscores)
    ]
    if not indices:
        return probabilities
    matrix = np.asarray(
        [[float(series[index]) for series in zscores] for index in indices],
        dtype=np.float64,
    )
    intercept, coefficients = model
    values = _sigmoid(float(intercept) + matrix @ np.asarray(coefficients, dtype=np.float64))
    for index, probability in zip(indices, values, strict=True):
        probabilities[index - start] = float(probability)
    return probabilities


def _fold_samples(
    zscores: Sequence[Sequence[float | None]],
    labels: Sequence[int | None],
    probabilities: Sequence[float | None],
    start: int,
    end: int,
) -> tuple[list[int], list[float]]:
    sample_labels: list[int] = []
    sample_probabilities: list[float] = []
    for index in range(start, end):
        probability = probabilities[index]
        if probability is None or labels[index] is None or any(series[index] is None for series in zscores):
            continue
        sample_labels.append(labels[index])
        sample_probabilities.append(probability)
    return sample_labels, sample_probabilities


def walk_forward_logistic(
    bars: Sequence[Mapping],
    *,
    logistic: LogisticStrategy | Mapping,
    search: WalkForwardRequest | Mapping,
    interval: str,
    allocation_pct: Decimal,
    fee_rate: Decimal,
    starting_capital: Decimal,
    source_label: str,
    slippage_bps: Decimal = Decimal("0"),
) -> BacktestResult:
    logistic = _strategy(logistic)
    search = search if isinstance(search, WalkForwardRequest) else WalkForwardRequest.model_validate(search)
    starts = fold_starts(len(bars), search.train_bars, search.test_bars)
    if not starts:
        raise ValueError("insufficient_data")
    grid = sorted(set(search.grid["zscore_bars"]))
    if not grid:
        raise ValueError("insufficient_data")

    components = [
        CompositeComponent(feature=feature.feature, period=feature.period, direction="high")
        for feature in logistic.features
    ]
    values = composite.component_features({"coin": bars}, components)
    zscores_by_window = {
        candidate: composite.time_series_component_zscores(
            values, components, "coin", candidate,
        )
        for candidate in grid
    }
    defined_by_window = {
        candidate: [
            all(series[index] is not None for series in zscores)
            for index in range(len(bars))
        ]
        for candidate, zscores in zscores_by_window.items()
    }
    labels = [
        None if value is None else int(value > 0)
        for value in _forward_returns(bars, logistic.horizon)
    ]
    entry, exit = float(Decimal(logistic.entry)), float(Decimal(logistic.exit))
    l2 = float(Decimal(logistic.l2))
    bars_per_year = BARS_PER_YEAR[interval]
    capital = Decimal(starting_capital)

    def run(probabilities, start, end, offset=0, score_start=0):
        def decide_at(index, position_open):
            actual = index + offset
            return composite._decision(
                probabilities[actual - score_start], position_open, entry, exit,
            )

        return simulate_coin(
            bars[offset:end],
            strategy="logistic",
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
                candidate_zscores = zscores_by_window[candidate]
                indices = training_indices(
                    defined_by_window[candidate], labels, start, end, logistic.horizon,
                )
                X = [
                    [float(series[index]) for series in candidate_zscores]
                    for index in indices
                ]
                y = [labels[index] for index in indices]
                model = fit_logistic(X, y, l2)
                train_samples = len(indices)
                positive_rate = (
                    sum(y) / train_samples if train_samples else None
                )
                offset = max(0, start - ATR_PERIOD)
                training_probabilities = _predict_range(
                    candidate_zscores, model, start, end,
                )
                result = run(
                    training_probabilities, start, end, offset, start,
                )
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
                        objective,
                        candidate,
                        _segment(curve, result.fills, bars_per_year, slippage_bps=slippage_bps),
                        sharpe,
                        model,
                        train_samples,
                        positive_rate,
                        indices,
                    )
            chosen.append(best)
            mean = sum(tried, Decimal("0")) / len(tried)
            variances.append(
                sum(((value - mean) ** 2 for value in tried), Decimal("0")) / (len(tried) - 1)
                if len(tried) > 1 else Decimal("0")
            )

        first_test = starts[0] + search.train_bars
        test_probabilities: list[float | None] = [None] * len(bars)
        for fold, selected in enumerate(chosen):
            _, candidate, _, _, model, _, _, _ = selected
            test_start = first_test + fold * search.test_bars
            score_start = max(first_test, test_start - 1)
            score_end = min(test_start + search.test_bars - 1, len(bars) - 1)
            if score_start < score_end:
                fold_probabilities = _predict_range(
                    zscores_by_window[candidate], model, score_start, score_end,
                )
                test_probabilities[score_start:score_end] = fold_probabilities

        result = run(test_probabilities, first_test, len(bars))
        curve = equities(result)
        times = [point.time for point in result.equity_curve]
        walk_folds = []
        logistic_folds = []
        pooled_labels: list[int] = []
        pooled_probabilities: list[float] = []
        pooled_baseline_losses: list[float] = []
        for number, (start, selected) in enumerate(zip(starts, chosen, strict=True)):
            _, candidate, in_sample, _, model, train_samples, positive_rate, _ = selected
            low = number * search.test_bars
            high = low + search.test_bars - 1
            fold_start = starts[0] + search.train_bars + number * search.test_bars
            diagnostic_start = max(first_test, fold_start - 1)
            diagnostic_end = min(fold_start + search.test_bars - 1, len(bars) - 1)
            fold_labels, fold_probabilities = _fold_samples(
                zscores_by_window[candidate],
                labels,
                test_probabilities,
                diagnostic_start,
                diagnostic_end,
            )
            pooled_labels.extend(fold_labels)
            pooled_probabilities.extend(fold_probabilities)
            if positive_rate is not None:
                baseline_probability = min(
                    max(positive_rate, _SIGMOID_EPSILON),
                    1.0 - _SIGMOID_EPSILON,
                )
                pooled_baseline_losses.extend(
                    _log_loss(baseline_probability, label) for label in fold_labels
                )
            test_samples = len(fold_labels)
            accuracy = (
                sum((probability > 0.5) == bool(label)
                    for probability, label in zip(fold_probabilities, fold_labels, strict=True))
                / test_samples
                if test_samples else None
            )
            losses = [
                _log_loss(probability, label)
                for probability, label in zip(fold_probabilities, fold_labels, strict=True)
            ]
            fold_log_loss = math.fsum(losses) / test_samples if test_samples else None
            intercept, coefficients = model if model is not None else (None, None)
            logistic_folds.append(LogisticFoldReport(
                test_start=times[low],
                train_samples=train_samples,
                positive_rate=_diagnostic(positive_rate),
                intercept=_diagnostic(intercept),
                coefficients=(
                    [_diagnostic(value) for value in coefficients]
                    if coefficients is not None else None
                ),
                test_samples=test_samples,
                test_accuracy=_diagnostic(accuracy),
                test_log_loss=_diagnostic(fold_log_loss),
            ))
            walk_folds.append(WalkForwardFold(
                train_start=_timestamp(bars[start]["open_ts"]),
                test_start=times[low],
                test_end=times[high],
                params={"zscore_bars": candidate},
                in_sample=in_sample,
                out_of_sample=_segment(
                    curve[max(low - 1, 0):high + 1],
                    [fill for fill in result.fills if times[low] <= fill.fill_time <= times[high]],
                    bars_per_year,
                    slippage_bps=slippage_bps,
                ),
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
                _walk_forward_text(in_sample_sharpe)
                if in_sample_sharpe is not None else None
            ),
            out_of_sample_sharpe=(
                _walk_forward_text(out_of_sample_sharpe)
                if out_of_sample_sharpe is not None else None
            ),
            efficiency=_efficiency(in_sample_sharpe, out_of_sample_sharpe),
            profitable_folds=sum(
                Decimal(fold.out_of_sample.return_pct) > 0 for fold in walk_folds
            ),
            sharpe_variance=_walk_forward_text(
                sum(variances, Decimal("0")) / len(variances),
            ),
        )

        pooled_count = len(pooled_labels)
        pooled_accuracy = (
            sum((probability > 0.5) == bool(label)
                for probability, label in zip(pooled_probabilities, pooled_labels, strict=True))
            / pooled_count
            if pooled_count else None
        )
        pooled_log_loss = (
            math.fsum(
                _log_loss(probability, label)
                for probability, label in zip(pooled_probabilities, pooled_labels, strict=True)
            ) / pooled_count
            if pooled_count else None
        )
        baseline_log_loss = (
            math.fsum(pooled_baseline_losses) / len(pooled_baseline_losses)
            if pooled_baseline_losses else None
        )
        logistic_report = LogisticReport(
            features=logistic.features,
            horizon=logistic.horizon,
            l2=_diagnostic(Decimal(logistic.l2)),
            folds=logistic_folds,
            test_samples=pooled_count,
            test_accuracy=_diagnostic(pooled_accuracy),
            test_log_loss=_diagnostic(pooled_log_loss),
            baseline_log_loss=_diagnostic(baseline_log_loss),
        )
    return result.model_copy(update={
        "walk_forward": report,
        "logistic": logistic_report,
    })
