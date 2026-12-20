import math
from bisect import bisect_left
from collections.abc import Mapping, Sequence
from datetime import date, datetime, time, timedelta, timezone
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


def holm_adjusted(p_values: Sequence[float | None]) -> list[float]:
    """Holm-adjusted one-sided p-values; undefined values remain worst-case."""
    ordered = sorted(
        ((1.0 if value is None else value, index) for index, value in enumerate(p_values)),
        key=lambda item: (item[0], item[1]),
    )
    count = len(ordered)
    adjusted = [1.0] * count
    running = 0.0
    for rank, (value, index) in enumerate(ordered, start=1):
        running = max(running, (count - rank + 1) * value)
        adjusted[index] = min(1.0, running)
    return adjusted


def _one_sided_student_p_value(t_stat: float, degrees_of_freedom: int) -> float:
    two_sided = student_t_p_value(t_stat, degrees_of_freedom)
    return two_sided / 2 if t_stat > 0 else 1 - two_sided / 2


def _newey_west(
    values: Sequence[float],
    lag: int,
    positions: Sequence[int] | None = None,
) -> tuple[float | None, float | None]:
    """Mean t-statistic and long-run variance for a non-overlapping IC grid.

    `positions` are integer grid slots. Missing observations remain holes, so a
    lag covariance is formed only from observations exactly that many grid steps
    apart rather than by compressing the series.
    """
    count = len(values)
    if count < 2 or lag < 0:
        return None, None
    positions = list(range(count)) if positions is None else list(positions)
    if len(positions) != count or len(set(positions)) != count:
        raise ValueError("Newey-West positions must be unique and aligned")
    mean = math.fsum(values) / count
    centered_by_position = {
        position: value - mean
        for position, value in zip(positions, values, strict=True)
    }
    gamma = []
    for offset in range(lag + 1):
        gamma.append(math.fsum(
            centered_by_position[position] * centered_by_position[position - offset]
            for position in positions
            if position - offset in centered_by_position
        ) / count)
    long_run_variance = gamma[0] + 2 * math.fsum(
        (1 - offset / (lag + 1)) * gamma[offset]
        for offset in range(1, lag + 1)
    )
    if math.isfinite(long_run_variance) and 0 < long_run_variance <= 1e-30:
        long_run_variance = 0.0
    if not math.isfinite(long_run_variance) or long_run_variance <= 0:
        return None, long_run_variance
    return mean / math.sqrt(long_run_variance / count), long_run_variance


def _utc_milliseconds(value) -> int:
    if isinstance(value, datetime):
        moment = value
    elif isinstance(value, date):
        moment = datetime.combine(value, time.min, tzinfo=timezone.utc)
    elif isinstance(value, str):
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    else:
        return int(value)
    if moment.tzinfo is None:
        raise ValueError("segment datetimes must include UTC timezone")
    return int(moment.timestamp() * 1000)


def _bar_open_ms(bar: Mapping[str, Any]) -> int:
    if "open_ms" in bar:
        return int(bar["open_ms"])
    return int(bar["open_ts"].timestamp() * 1000)


def _exclusive_end_ms(clock: Sequence[Mapping[str, Any]], end: int) -> int:
    if end < len(clock):
        return _bar_open_ms(clock[end])
    last = clock[end - 1]
    if last.get("close_ms") is not None:
        return int(last["close_ms"]) + 1
    if len(clock) >= 2:
        return 2 * _bar_open_ms(last) - _bar_open_ms(clock[end - 2])
    return _bar_open_ms(last)


def _segment_bounds(series: Mapping[str, Sequence[Mapping[str, Any]]], segment: Mapping) -> tuple[int, int, dict]:
    symbols = list(series)
    clock = series[symbols[0]]
    if "start_index" in segment or "end_index" in segment:
        start = int(segment["start_index"])
        end = int(segment["end_index"])
    else:
        opens = [_bar_open_ms(bar) for bar in clock]
        start_value = segment["start_ms"] if "start_ms" in segment else segment["start"]
        end_value = segment["end_ms"] if "end_ms" in segment else segment["end"]
        start_ms = _utc_milliseconds(start_value)
        end_ms = _utc_milliseconds(end_value)
        start = bisect_left(opens, start_ms)
        end = bisect_left(opens, end_ms)
    start = max(0, start)
    end = min(len(clock), end)
    if end <= start:
        raise ValueError("factor panel segment is empty")
    label = {
        "start_index": start,
        "end_index": end,
        "start_ms": _bar_open_ms(clock[start]),
        "end_ms": _exclusive_end_ms(clock, end),
    }
    if "name" in segment:
        label["name"] = segment["name"]
    return start, end, label


def _panel_day_records(
    values: Mapping[str, Sequence[float | None]],
    targets: Mapping[str, Sequence[float | None]],
    start: int,
    end: int,
    horizon: int,
    *,
    min_symbols: int,
) -> tuple[list[tuple[int, float]], list[tuple[int, int]]]:
    records = []
    counts = []
    symbols = list(values)
    for index in range(start, end):
        if index + horizon + 1 >= end:
            continue
        valid = [
            symbol for symbol in symbols
            if index < len(values[symbol])
            and index < len(targets[symbol])
            and values[symbol][index] is not None
            and targets[symbol][index] is not None
        ]
        if valid:
            counts.append((index, len(valid)))
        if len(valid) < min_symbols:
            continue
        correlation = _spearman(
            [values[symbol][index] for symbol in valid],
            [targets[symbol][index] for symbol in valid],
        )
        if correlation is not None:
            records.append((index, correlation))
    return records, counts


def _mean(values: Sequence[float]) -> float | None:
    return math.fsum(values) / len(values) if values else None


def _sample_deviation(values: Sequence[float]) -> float | None:
    if len(values) < 2:
        return None
    mean = math.fsum(values) / len(values)
    variance = math.fsum((value - mean) ** 2 for value in values) / (len(values) - 1)
    # Constant IC grids can otherwise acquire a tiny positive variance solely
    # from floating-point rounding of the mean, producing a huge false ICIR.
    if variance <= 1e-30:
        return 0.0
    return math.sqrt(variance)


def _hypothesis_parts(hypothesis) -> tuple[str, str, int, str]:
    if isinstance(hypothesis, Mapping):
        return (
            str(hypothesis["id"]),
            str(hypothesis.get("feature", hypothesis.get("name"))),
            int(hypothesis["period"]),
            str(hypothesis["direction"]),
        )
    identifier, feature, period, direction = hypothesis
    return str(identifier), str(feature), int(period), str(direction)


def study_factor_panel(
    series: dict[str, Sequence[Mapping[str, Any]]],
    hypotheses: Sequence,
    segments: Sequence[Mapping],
    *,
    horizon: int,
    min_symbols: int = 8,
    hac_lag: int | None = None,
) -> dict:
    """Measure signed cross-sectional factor IC/ICIR for independent segments.

    `segments` are half-open UTC windows (or explicit start/end indexes). The
    signed grid uses `t = start + horizon*k`; therefore no HAC pair is created
    across segment, fold or embargo boundaries. Undefined p-values are corrected
    as worst-case p=1 by both BH and Holm helpers.
    """
    symbols = list(series)
    if not symbols:
        raise ValueError("factor panel requires at least one symbol")
    bars = len(series[symbols[0]])
    if any(len(symbol_bars) != bars for symbol_bars in series.values()):
        raise ValueError("factor panel series must be aligned")
    if horizon < 1:
        raise ValueError("horizon must be positive")
    lag = horizon if hac_lag is None else hac_lag
    targets = {
        symbol: _forward_returns(symbol_bars, horizon)
        for symbol, symbol_bars in series.items()
    }
    feature_cache: dict[tuple[str, int], dict[str, list[float | None]]] = {}
    parsed = [_hypothesis_parts(hypothesis) for hypothesis in hypotheses]
    for _identifier, feature, period, _direction in parsed:
        key = (feature, period)
        if key not in feature_cache:
            feature_cache[key] = {
                symbol: features.compute(feature, period, symbol_bars)
                for symbol, symbol_bars in series.items()
            }

    segment_results = []
    for segment in segments:
        start, end, label = _segment_bounds(series, segment)
        rows = []
        for identifier, feature, period, direction in parsed:
            normalized_direction = direction.lower()
            if normalized_direction in {"low", "lower", "-1", "negative"}:
                sign = -1
            elif normalized_direction in {"high", "higher", "1", "+1", "positive"}:
                sign = 1
            else:
                raise ValueError(f"unknown factor direction for {identifier}: {direction}")
            values = feature_cache[(feature, period)]
            all_records, symbol_counts = _panel_day_records(
                values, targets, start, end, horizon, min_symbols=min_symbols,
            )
            grid_records = [
                (index, value) for index, value in all_records
                if (index - start) % horizon == 0
            ]
            raw_values = [value for _, value in all_records]
            signed_values = [sign * value for _, value in grid_records]
            mean_signed = _mean(signed_values)
            deviation = _sample_deviation(signed_values)
            icir = (
                mean_signed / deviation
                if mean_signed is not None and deviation not in (None, 0)
                else None
            )
            grid_positions = [
                (index - start) // horizon for index, _value in grid_records
            ]
            t_stat, long_run_variance = _newey_west(signed_values, lag, grid_positions)
            p_value = (
                _one_sided_student_p_value(t_stat, len(signed_values) - 1)
                if t_stat is not None else None
            )
            last_label_index = end - horizon - 2
            theoretical = (
                math.floor((last_label_index - start) / horizon) + 1
                if last_label_index >= start else 0
            )
            spread = _cross_section_spread(values, targets, start, max(start, end - horizon - 1))
            counts = [count for _, count in symbol_counts]
            rows.append({
                "id": identifier,
                "feature": feature,
                "period": period,
                "direction": direction,
                "raw_ic": _mean(raw_values),
                "signed_ic": mean_signed,
                "icir": icir,
                "n_all": len(all_records),
                "n_eff": len(signed_values),
                "coverage": len(signed_values) / theoretical if theoretical else 0,
                "min_symbols": min(counts) if counts else 0,
                "max_symbols": max(counts) if counts else 0,
                "hit_rate": (
                    sum(value > 0 for value in signed_values) / len(signed_values)
                    if signed_values else None
                ),
                "spread": spread * sign if spread is not None else None,
                "t_stat": t_stat,
                "p_value": p_value,
                "hac_lrv": long_run_variance,
            })
        q_values = benjamini_hochberg([row["p_value"] for row in rows])
        holm_values = holm_adjusted([row["p_value"] for row in rows])
        for row, q_value, holm_value in zip(rows, q_values, holm_values, strict=True):
            row["q_value"] = q_value
            row["holm_p"] = holm_value
        segment_results.append({"segment": label, "rows": rows})
    return {"horizon": horizon, "min_symbols": min_symbols, "hac_lag": lag, "segments": segment_results}


def select_discovery_factors(
    rows: Sequence[Mapping[str, Any]],
    *,
    max_factors: int = 3,
    min_factors: int = 2,
) -> dict:
    """Apply the pre-registered discovery-selection rule to one factor panel.

    Families are represented by feature name: for each feature, only the higher-ICIR
    lookback can proceed, with the lower ID breaking ties. Selected families are
    then ordered by discovery ICIR descending and ID ascending.
    """
    eligible = [
        row for row in rows
        if row.get("n_eff", 0) >= 150
        and row.get("coverage", 0) >= 0.90
        and row.get("signed_ic") is not None
        and row["signed_ic"] >= 0.03
        and row.get("icir") is not None
        and row["icir"] >= 0.15
        and row.get("q_value", 1) <= 0.10
    ]
    winners = {}
    for row in eligible:
        family = row.get("family", row["feature"])
        current = winners.get(family)
        if (
            current is None
            or row["icir"] > current["icir"]
            or (row["icir"] == current["icir"] and row["id"] < current["id"])
        ):
            winners[family] = row
    selected_rows = list(winners.values())
    selected_rows.sort(key=lambda row: (-row["icir"], row["id"]))
    selected = selected_rows[:max_factors]
    return {
        "status": "pass" if len(selected) >= min_factors else "insufficient_factors",
        "selected_ids": [row["id"] for row in selected],
        "eligible_ids": [row["id"] for row in sorted(eligible, key=lambda item: item["id"])],
        "family_winners": {
            family: row["id"] for family, row in sorted(winners.items())
        },
    }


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
