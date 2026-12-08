import math
from collections.abc import Mapping, Sequence
from datetime import timedelta
from decimal import Decimal
from typing import Any

from . import features
from .portfolio import _rounded
from .schemas import INTERVAL_SECONDS, HistoryCoverage, StudyReport, StudyRequest

MODES = ("time_series", "cross_section")
VERDICT_ORDER = {"confirmed": 0, "in_sample_only": 1, "none": 2}


def _average_ranks(values: Sequence[float]) -> list[float]:
    ordered = sorted(range(len(values)), key=values.__getitem__)
    ranks = [0.0] * len(values)
    cursor = 0
    while cursor < len(ordered):
        end = cursor + 1
        while end < len(ordered) and values[ordered[end]] == values[ordered[cursor]]:
            end += 1
        rank = (cursor + 1 + end) / 2
        for position in ordered[cursor:end]:
            ranks[position] = rank
        cursor = end
    return ranks


def _standardize_ranks(values: Sequence[float]) -> list[float] | None:
    if len(values) < 2:
        return None
    ranks = _average_ranks(values)
    mean = math.fsum(ranks) / len(ranks)
    variance = math.fsum((rank - mean) ** 2 for rank in ranks) / len(ranks)
    if variance == 0:
        return None
    scale = math.sqrt(variance)
    return [(rank - mean) / scale for rank in ranks]


def _spearman(
    left: Sequence[float],
    right: Sequence[float],
    *,
    right_ranks: Sequence[float] | None = None,
) -> float | None:
    left_ranks = _standardize_ranks(left)
    right_ranks = _standardize_ranks(right) if right_ranks is None else right_ranks
    if left_ranks is None or right_ranks is None:
        return None
    return math.fsum(a * b for a, b in zip(left_ranks, right_ranks, strict=True)) / len(left)


def _beta_fraction(a: float, b: float, x: float) -> float:
    qab = a + b
    qap = a + 1
    qam = a - 1
    c = 1.0
    d = 1 - qab * x / qap
    tiny = 1e-300
    if abs(d) < tiny:
        d = tiny
    d = 1 / d
    result = d
    for index in range(1, 201):
        m2 = 2 * index
        aa = index * (b - index) * x / ((qam + m2) * (a + m2))
        d = 1 + aa * d
        if abs(d) < tiny:
            d = tiny
        c = 1 + aa / c
        if abs(c) < tiny:
            c = tiny
        d = 1 / d
        result *= d * c
        aa = -(a + index) * (qab + index) * x / ((a + m2) * (qap + m2))
        d = 1 + aa * d
        if abs(d) < tiny:
            d = tiny
        c = 1 + aa / c
        if abs(c) < tiny:
            c = tiny
        d = 1 / d
        delta = d * c
        result *= delta
        if abs(delta - 1) < 3e-14:
            break
    return result


def _regularized_beta(x: float, a: float, b: float) -> float:
    if x <= 0:
        return 0.0
    if x >= 1:
        return 1.0
    factor = math.exp(
        math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log1p(-x)
    )
    if x < (a + 1) / (a + b + 2):
        return factor * _beta_fraction(a, b, x) / a
    return 1 - factor * _beta_fraction(b, a, 1 - x) / b


def student_t_p_value(t_stat: float, degrees_of_freedom: int) -> float:
    """Two-sided Student t tail probability, evaluated through regularized beta."""
    if degrees_of_freedom < 1:
        raise ValueError("degrees of freedom must be positive")
    x = degrees_of_freedom / (degrees_of_freedom + t_stat * t_stat)
    return _regularized_beta(x, degrees_of_freedom / 2, 0.5)


def benjamini_hochberg(p_values: Sequence[float | None]) -> list[float]:
    ordered = sorted(
        ((1.0 if value is None else value, index) for index, value in enumerate(p_values)),
        key=lambda item: (item[0], item[1]),
    )
    count = len(ordered)
    adjusted = [1.0] * count
    running = 1.0
    for rank in range(count, 0, -1):
        value, index = ordered[rank - 1]
        running = min(running, value * count / rank)
        adjusted[index] = min(1.0, running)
    return adjusted


def _forward_returns(bars: Sequence[Mapping[str, Any]], horizon: int) -> list[float | None]:
    opens = [float(bar["open"]) for bar in bars]
    target: list[float | None] = [None] * len(bars)
    for index in range(len(bars) - horizon - 1):
        target[index] = opens[index + horizon + 1] / opens[index + 1] - 1
    return target


def _time_series_records(
    values: Mapping[str, Sequence[float | None]],
    targets: Mapping[str, Sequence[float | None]],
    start: int,
    end: int,
) -> list[tuple[int, float]]:
    totals = [0.0] * end
    counts = [0] * end
    for symbol, feature_values in values.items():
        target_values = targets[symbol]
        indexes = [
            index for index in range(start, end)
            if feature_values[index] is not None and target_values[index] is not None
        ]
        x_values = [feature_values[index] for index in indexes]
        y_values = [target_values[index] for index in indexes]
        x_ranks = _standardize_ranks(x_values)
        y_ranks = _standardize_ranks(y_values)
        if x_ranks is None or y_ranks is None:
            continue
        for index, x_rank, y_rank in zip(indexes, x_ranks, y_ranks, strict=True):
            totals[index] += x_rank * y_rank
            counts[index] += 1
    return [(index, totals[index] / counts[index]) for index in range(start, end) if counts[index]]


def _cross_section_records(
    values: Mapping[str, Sequence[float | None]],
    targets: Mapping[str, Sequence[float | None]],
    start: int,
    end: int,
) -> list[tuple[int, float]]:
    records = []
    symbols = list(values)
    for index in range(start, end):
        valid = [
            symbol for symbol in symbols
            if values[symbol][index] is not None and targets[symbol][index] is not None
        ]
        if len(valid) < 3:
            continue
        correlation = _spearman(
            [values[symbol][index] for symbol in valid],
            [targets[symbol][index] for symbol in valid],
        )
        if correlation is not None:
            records.append((index, correlation))
    return records


def _statistics(records: Sequence[tuple[int, float]], horizon: int, segment_start: int) -> dict[str, Any]:
    values = [value for _, value in records]
    count = len(values)
    ic = math.fsum(values) / count if count else None
    hit_rate = sum(value > 0 for value in values) / count if count else None
    subsample = [
        value for index, value in records
        if (index - segment_start) % horizon == 0
    ]
    t_stat = p_value = None
    if len(subsample) >= 3:
        mean = math.fsum(subsample) / len(subsample)
        variance = math.fsum((value - mean) ** 2 for value in subsample) / (len(subsample) - 1)
        deviation = math.sqrt(variance)
        if deviation <= 1e-12 * max(1.0, abs(mean)):
            deviation = 0.0
        if deviation:
            t_stat = mean / (deviation / math.sqrt(len(subsample)))
            p_value = student_t_p_value(t_stat, len(subsample) - 1)
    return {
        "ic": _rounded_value(ic),
        "t_stat": _rounded_value(t_stat),
        "p_value": _rounded_value(p_value),
        "hit_rate": _rounded_value(hit_rate),
        "spread_pct": None,
        "samples": count,
        "_ic": ic,
        "_t_stat": t_stat,
        "_p_value": p_value,
    }


def _rounded_value(value: float | None) -> str | None:
    return _rounded(Decimal(str(value))) if value is not None else None


def _time_series_cutoffs(
    values: Mapping[str, Sequence[float | None]], split: int,
) -> dict[str, tuple[float, float]]:
    cutoffs = {}
    for symbol, series in values.items():
        valid = sorted(value for value in series[:split] if value is not None)
        if not valid:
            continue
        bucket = max(1, math.ceil(len(valid) * 0.2))
        cutoffs[symbol] = (valid[bucket - 1], valid[len(valid) - bucket])
    return cutoffs


def _time_series_spread(
    values: Mapping[str, Sequence[float | None]],
    targets: Mapping[str, Sequence[float | None]],
    cutoffs: Mapping[str, tuple[float, float]],
    start: int,
    end: int,
) -> float | None:
    top_returns = []
    bottom_returns = []
    for symbol, (low_cutoff, high_cutoff) in cutoffs.items():
        feature_values = values[symbol]
        target_values = targets[symbol]
        for index in range(start, end):
            feature = feature_values[index]
            target = target_values[index]
            if feature is None or target is None:
                continue
            if feature <= low_cutoff:
                bottom_returns.append(target)
            if feature >= high_cutoff:
                top_returns.append(target)
    if not top_returns or not bottom_returns:
        return None
    return (math.fsum(top_returns) / len(top_returns) - math.fsum(bottom_returns) / len(bottom_returns)) * 100


def _cross_section_spread(
    values: Mapping[str, Sequence[float | None]],
    targets: Mapping[str, Sequence[float | None]],
    start: int,
    end: int,
) -> float | None:
    def bucket_sum(pairs: Sequence[tuple[float, float]], size: int, reverse: bool = False) -> float:
        ordered = sorted(pairs, key=lambda pair: pair[0], reverse=reverse)
        total = 0.0
        remaining = size
        offset = 0
        while remaining:
            feature = ordered[offset][0]
            group = []
            while offset < len(ordered) and ordered[offset][0] == feature:
                group.append(ordered[offset][1])
                offset += 1
            if len(group) <= remaining:
                total += math.fsum(group)
                remaining -= len(group)
            else:
                total += remaining * (math.fsum(group) / len(group))
                remaining = 0
        return total

    per_bar = []
    symbols = list(values)
    for index in range(start, end):
        pairs = [
            (values[symbol][index], targets[symbol][index])
            for symbol in symbols
            if values[symbol][index] is not None and targets[symbol][index] is not None
        ]
        bucket = len(pairs) // 3
        if bucket == 0:
            continue
        bottom = bucket_sum(pairs, bucket) / bucket
        top = bucket_sum(pairs, bucket, reverse=True) / bucket
        per_bar.append((top - bottom) * 100)
    return math.fsum(per_bar) / len(per_bar) if per_bar else None


def study(series: dict[str, Sequence[Mapping[str, Any]]], request: StudyRequest) -> StudyReport:
    symbols = list(series)
    if not symbols:
        raise ValueError("study requires at least one symbol")
    bars = len(series[symbols[0]])
    if any(len(symbol_bars) != bars for symbol_bars in series.values()):
        raise ValueError("study series must be aligned")
    split = math.floor(bars * request.split_pct / 100)
    feature_values: dict[tuple[str, int], dict[str, list[float | None]]] = {}
    for feature in request.features:
        key = (feature.name, feature.period)
        feature_values[key] = {
            symbol: features.compute(feature.name, feature.period, symbol_bars)
            for symbol, symbol_bars in series.items()
        }
    targets = {
        horizon: {symbol: _forward_returns(symbol_bars, horizon) for symbol, symbol_bars in series.items()}
        for horizon in request.horizons
    }
    raw_rows = []
    for feature in request.features:
        key = (feature.name, feature.period)
        values_by_symbol = feature_values[key]
        cutoffs = _time_series_cutoffs(values_by_symbol, split)
        for horizon in request.horizons:
            target_by_symbol = targets[horizon]
            in_end = min(bars, split - horizon - 1)
            out_end = max(split, bars - horizon - 1)
            modes = MODES if len(symbols) >= 3 else ("time_series",)
            for mode in modes:
                calculate = _time_series_records if mode == "time_series" else _cross_section_records
                in_records = calculate(values_by_symbol, target_by_symbol, 0, max(0, in_end))
                out_records = calculate(values_by_symbol, target_by_symbol, split, out_end)
                in_stats = _statistics(in_records, horizon, 0)
                out_stats = _statistics(out_records, horizon, split)
                spread = _time_series_spread if mode == "time_series" else _cross_section_spread
                in_stats["spread_pct"] = _rounded_value(
                    spread(values_by_symbol, target_by_symbol, cutoffs, 0, max(0, in_end))
                    if mode == "time_series"
                    else spread(values_by_symbol, target_by_symbol, 0, max(0, in_end))
                )
                out_stats["spread_pct"] = _rounded_value(
                    spread(values_by_symbol, target_by_symbol, cutoffs, split, out_end)
                    if mode == "time_series"
                    else spread(values_by_symbol, target_by_symbol, split, out_end)
                )
                raw_rows.append({
                    "feature": feature.name,
                    "period": feature.period,
                    "horizon": horizon,
                    "mode": mode,
                    "in_sample": in_stats,
                    "out_of_sample": out_stats,
                })

    q_values = benjamini_hochberg([row["in_sample"]["_p_value"] for row in raw_rows])
    rows = []
    for row, q_value in zip(raw_rows, q_values, strict=True):
        in_sample = row["in_sample"]
        out_sample = row["out_of_sample"]
        in_ic, out_ic, out_t = in_sample["_ic"], out_sample["_ic"], out_sample["_t_stat"]
        q_cutoff = q_value <= 0.10
        confirmed = False
        if q_cutoff and in_ic and out_ic and out_t is not None and in_ic * out_ic > 0:
            two_sided = out_sample["_p_value"]
            directional = two_sided / 2 if out_t * in_ic > 0 else 1 - two_sided / 2
            confirmed = directional <= 0.05
        verdict = "confirmed" if confirmed else "in_sample_only" if q_cutoff else "none"
        rows.append({
            "feature": row["feature"],
            "period": row["period"],
            "horizon": row["horizon"],
            "mode": row["mode"],
            "in_sample": {name: value for name, value in in_sample.items() if not name.startswith("_")},
            "out_of_sample": {name: value for name, value in out_sample.items() if not name.startswith("_")},
            "q_value": _rounded_value(q_value),
            "verdict": verdict,
            "_out_ic": out_ic,
        })
    rows.sort(key=lambda row: (
        VERDICT_ORDER[row["verdict"]],
        -(abs(row["_out_ic"]) if row["_out_ic"] is not None else -1),
    ))
    for row in rows:
        del row["_out_ic"]
    clock = series[symbols[0]]
    first_time, last_time = clock[0]["open_ts"], clock[-1]["open_ts"]
    expected = int((last_time - first_time) // timedelta(seconds=INTERVAL_SECONDS[request.interval])) + 1
    history = HistoryCoverage(
        first_time=int(first_time.timestamp()),
        last_time=int(last_time.timestamp()),
        bars=bars,
        missing_bars=expected - bars,
    )
    split_time = int(clock[split]["open_ts"].timestamp())
    return StudyReport.model_validate({
        "bars": bars,
        "symbols": len(symbols),
        "split_time": split_time,
        "history": history,
        "tests": len(rows),
        "rows": rows,
    })
