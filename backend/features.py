import math
from collections.abc import Mapping, Sequence
from collections import deque
from decimal import Decimal, InvalidOperation

from .strategies import indicators

FEATURES = {
    "momentum": (1, 500),
    "volatility": (2, 500),
    "vol_adj_momentum": (2, 500),
    "ma_gap": (2, 500),
    "rsi": (2, 100),
    "range_position": (2, 500),
    "volume_ratio": (2, 500),
    "atr_share": (2, 100),
    "taker_buy_ratio": (1, 500),
    "funding_rate": (1, 500),
    "sell_pressure_absorption": (1, 500),
    "entry_weekday_relative_return": (7, 500),
}

# Features that cannot be computed from one symbol alone:
# entry_weekday_relative_return needs the whole aligned universe (its
# weekly entry returns are de-medianed cross-sectionally), so it is only
# available through compute_cross_section (panel and rotation share that
# one path).
CROSS_SECTION_FEATURES = frozenset({"entry_weekday_relative_return"})


def _median(values: Sequence[float]) -> float:
    """Median of a non-empty sequence; an even count averages the middle two."""
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2


def _entry_weekday_relative_return(
    series: Mapping[str, Sequence[Mapping]], period: int, length: int
) -> dict[str, list[float | None]]:
    """F17 entry_weekday_relative_return for every symbol in `series`.

    `period` is the lookback in days and must be a whole number of weeks
    (the registered period is 56 = 8 weeks). For k = 1..weeks,
    e = t + 1 - 7k is the entry bar on the UTC daily grid and
    r[i, e] = O[i, e+3] / O[i, e] - 1 is the 3-day open-to-open return.
    Each r is de-medianed against the finite r values of the universe at
    that entry (needs >= 8 symbols, including the scored one); the score
    is the median of the symbol's de-medianed returns. The earliest bar
    read is t + 1 - period (t - 55 at period 56) and the latest open read
    is t - 3, so no information after close t is used. A week with a
    missing price for the symbol, or with fewer than 8 finite universe
    returns, makes the score at t None for that symbol. No earlier week
    is searched to fill a gap.
    """
    weeks = period // 7
    opens: dict[str, list[float | None]] = {}
    for symbol, bars in series.items():
        parsed: list[float | None] = []
        for bar in bars:
            try:
                value = float(bar["open"])
            except (KeyError, TypeError, ValueError):
                parsed.append(None)
                continue
            parsed.append(value if math.isfinite(value) and value > 0 else None)
        opens[symbol] = parsed
    symbols = list(series)
    result: dict[str, list[float | None]] = {
        symbol: [None] * length for symbol in symbols
    }
    for index in range(period - 1, length):
        diffs: dict[str, list[float]] = {symbol: [] for symbol in symbols}
        usable = True
        for k in range(1, weeks + 1):
            entry = index + 1 - 7 * k
            returns: dict[str, float] = {}
            for symbol in symbols:
                start = opens[symbol][entry]
                end = opens[symbol][entry + 3]
                if start is None or end is None:
                    continue
                returns[symbol] = end / start - 1
            if len(returns) < 8:
                usable = False
                break
            centre = _median(list(returns.values()))
            for symbol, value in returns.items():
                diffs[symbol].append(value - centre)
        if not usable:
            continue
        for symbol in symbols:
            if len(diffs[symbol]) != weeks:
                continue
            result[symbol][index] = _median(diffs[symbol])
    return result


def compute_cross_section(
    name: str,
    period: int,
    series: Mapping[str, Sequence[Mapping]],
) -> dict[str, list[float | None]]:
    """Cross-section feature values for every symbol in `series`.

    Single source of truth shared by the factor panel and rotation:
    entry_weekday_relative_return is de-medianed against the whole
    aligned universe on the UTC daily grid. All series must be aligned
    (same length; ``open_ts`` must match where present). Raises
    ``ValueError`` when the series are misaligned. This feature needs no
    reference symbol: the universe itself is the reference.
    """
    if name not in FEATURES:
        raise ValueError(f"unknown feature: {name}")
    minimum, maximum = FEATURES[name]
    if not minimum <= period <= maximum:
        raise ValueError(f"{name} period must be between {minimum} and {maximum}")
    if name not in CROSS_SECTION_FEATURES:
        raise ValueError(f"{name} is a single-symbol feature: use compute")
    if period % 7:
        raise ValueError(
            "entry_weekday_relative_return period must be a whole number of weeks"
        )
    symbols = list(series)
    lengths = {len(series[symbol]) for symbol in symbols}
    if len(lengths) != 1:
        raise ValueError("cross-section series must be aligned")
    length = lengths.pop() if lengths else 0
    for symbol in symbols[1:]:
        bars, reference_bars = series[symbol], series[symbols[0]]
        for index in range(length):
            reference_ts = reference_bars[index].get("open_ts")
            timestamp = bars[index].get("open_ts")
            if (
                reference_ts is not None
                and timestamp is not None
                and reference_ts != timestamp
            ):
                raise ValueError(
                    f"cross-section series misaligned at {symbol}[{index}]"
                )
    return _entry_weekday_relative_return(series, period, length)


def compute(name: str, period: int, bars: Sequence[Mapping]) -> list[float | None]:
    if name not in FEATURES:
        raise ValueError(f"unknown feature: {name}")
    minimum, maximum = FEATURES[name]
    if not minimum <= period <= maximum:
        raise ValueError(f"{name} period must be between {minimum} and {maximum}")
    if name == "entry_weekday_relative_return":
        raise ValueError(
            "entry_weekday_relative_return is a cross-section feature: "
            "use compute_cross_section with the aligned universe series"
        )

    # F16 is placed before the closes parse below on purpose: a missing or
    # invalid open/close in the window must yield None, not raise.
    if name == "sell_pressure_absorption":
        # Mean over the last `period` closed bars of the per-bar absorption
        # s[j] = max(0, 1 - 2*T[j]/V[j]) when C[j] > O[j], else 0, where T
        # is taker-buy base volume and V is base volume. Valid input only:
        # finite positive open/close, V > 0, 0 <= T <= V on every bar in
        # the window; anything missing or invalid yields None. A score of
        # 0.0 is a valid signal when the input is complete.
        count = len(bars)
        values: list[float | None] = [None] * count
        for index in range(period - 1, count):
            total = 0.0
            valid = True
            for offset in range(index - period + 1, index + 1):
                bar = bars[offset]
                try:
                    open_price = float(bar["open"])
                    close_price = float(bar["close"])
                    volume = float(bar["volume"])
                    taker = float(bar["taker_buy_volume"])
                except (KeyError, TypeError, ValueError):
                    valid = False
                    break
                if (
                    not math.isfinite(open_price)
                    or open_price <= 0
                    or not math.isfinite(close_price)
                    or close_price <= 0
                    or not math.isfinite(volume)
                    or volume <= 0
                    or not math.isfinite(taker)
                    or taker < 0
                    or taker > volume
                ):
                    valid = False
                    break
                if close_price > open_price:
                    total += max(0.0, 1.0 - 2.0 * taker / volume)
            if valid:
                values[index] = total / period
        return values

    closes = [float(bar["close"]) for bar in bars]
    count = len(closes)
    values: list[float | None] = [None] * count

    if name == "rsi":
        return [
            float(value) if value is not None else None
            for value in indicators(
                "rsi_reversion", {"period": period}, [Decimal(str(bar["close"])) for bar in bars],
            )
        ]

    if name == "taker_buy_ratio":
        taker_values = []
        volume_values = []
        missing = []
        for bar in bars:
            taker, volume = bar.get("taker_buy_volume"), bar["volume"]
            if bar.get("symbol") == "SYNTH" or bar.get("market") == "synthetic" or taker is None:
                taker_values.append(Decimal(0))
                volume_values.append(Decimal(0))
                missing.append(True)
                continue
            try:
                taker_value, volume_value = Decimal(str(taker)), Decimal(str(volume))
            except (InvalidOperation, OverflowError, TypeError, ValueError):
                taker_value, volume_value = Decimal(0), Decimal(0)
                is_missing = True
            else:
                is_missing = (
                    not taker_value.is_finite()
                    or not volume_value.is_finite()
                    or taker_value < 0
                    or volume_value < 0
                    or taker_value > volume_value
                )
                if is_missing:
                    taker_value, volume_value = Decimal(0), Decimal(0)
            missing.append(is_missing)
            taker_values.append(taker_value)
            volume_values.append(volume_value)
        taker_sum = volume_sum = Decimal(0)
        missing_count = 0
        for index, (taker, volume) in enumerate(zip(taker_values, volume_values, strict=True)):
            taker_sum += taker
            volume_sum += volume
            missing_count += missing[index]
            if index >= period:
                taker_sum -= taker_values[index - period]
                volume_sum -= volume_values[index - period]
                missing_count -= missing[index - period]
            if index >= period - 1 and missing_count == 0 and volume_sum != 0:
                values[index] = float(taker_sum / volume_sum)
        return values

    if name == "funding_rate":
        buckets = []
        invalid = []
        for bar in bars:
            bucket = bar.get("funding")
            unavailable = (
                "funding" not in bar
                or not isinstance(bucket, (list, tuple))
                or "close_ms" not in bar
                or "funding_first_ms" not in bar
                or bar.get("symbol") == "SYNTH"
                or bar.get("market") == "synthetic"
            )
            rates = []
            if not unavailable:
                for item in bucket:
                    try:
                        rate = Decimal(str(item[1]))
                    except (IndexError, InvalidOperation, TypeError, ValueError):
                        unavailable = True
                        break
                    if not rate.is_finite():
                        unavailable = True
                        break
                    rates.append(rate)
            buckets.append(rates)
            invalid.append(unavailable)
        running_sum = Decimal(0)
        running_count = 0
        missing_count = 0
        for index, rates in enumerate(buckets):
            if index >= period:
                old_rates = buckets[index - period]
                running_sum -= sum(old_rates, Decimal(0))
                running_count -= len(old_rates)
            running_sum += sum(rates, Decimal(0))
            running_count += len(rates)
            if index >= period:
                missing_count -= invalid[index - period]
            missing_count += invalid[index]
            if index < period or missing_count or not running_count:
                continue
            start_ms = bars[index - period].get("close_ms")
            first_ms = bars[index].get("funding_first_ms")
            if start_ms is None or first_ms is None or start_ms < first_ms:
                continue
            values[index] = float(running_sum / running_count)
        return values

    if name == "momentum":
        for index in range(period, count):
            values[index] = closes[index] / closes[index - period] - 1
        return values

    if name in ("volatility", "vol_adj_momentum"):
        returns = [math.log(closes[index] / closes[index - 1]) for index in range(1, count)]
        if len(returns) < period:
            return values
        window = returns[:period]
        mean = math.fsum(window) / period
        squared_deviations = math.fsum((value - mean) ** 2 for value in window)
        consecutive_equal = 1
        for index in range(1, period):
            consecutive_equal = consecutive_equal + 1 if returns[index] == returns[index - 1] else 1
        for index in range(period, count):
            if consecutive_equal >= period:
                volatility = 0.0
                mean = returns[index - 1]
                squared_deviations = 0.0
            else:
                volatility = math.sqrt(max(0.0, squared_deviations) / (period - 1))
            if name == "volatility":
                values[index] = volatility
            elif volatility:
                values[index] = (closes[index] / closes[index - period] - 1) / volatility
            if index + 1 < count:
                removed = returns[index - period]
                next_mean = (period * mean - removed) / (period - 1)
                squared_deviations -= (removed - mean) * (removed - next_mean)
                added = returns[index]
                consecutive_equal = consecutive_equal + 1 if added == returns[index - 1] else 1
                delta = added - next_mean
                mean = next_mean + delta / period
                squared_deviations += delta * (added - mean)
        return values

    if name == "ma_gap":
        running = 0.0
        for index, close in enumerate(closes):
            running += close
            if index >= period:
                running -= closes[index - period]
            if index >= period - 1:
                values[index] = close / (running / period) - 1
        return values

    if name == "range_position":
        highs = [float(bar["high"]) for bar in bars]
        lows = [float(bar["low"]) for bar in bars]
        high_indexes: deque[int] = deque()
        low_indexes: deque[int] = deque()
        for index in range(count):
            while high_indexes and highs[high_indexes[-1]] <= highs[index]:
                high_indexes.pop()
            high_indexes.append(index)
            while low_indexes and lows[low_indexes[-1]] >= lows[index]:
                low_indexes.pop()
            low_indexes.append(index)
            cutoff = index - period + 1
            while high_indexes[0] < cutoff:
                high_indexes.popleft()
            while low_indexes[0] < cutoff:
                low_indexes.popleft()
            if index >= period - 1:
                low, high = lows[low_indexes[0]], highs[high_indexes[0]]
                if high != low:
                    values[index] = (closes[index] - low) / (high - low)
        return values

    if name == "volume_ratio":
        volumes = [float(bar["volume"]) for bar in bars]
        running = 0.0
        nonzero_count = 0
        for index, volume in enumerate(volumes):
            if index >= period:
                if nonzero_count:
                    mean = running / period
                    if mean:
                        values[index] = volume / mean
                outgoing = volumes[index - period]
                if outgoing:
                    nonzero_count -= 1
                running -= outgoing
            if volume:
                nonzero_count += 1
            running += volume
        return values

    highs = [float(bar["high"]) for bar in bars]
    lows = [float(bar["low"]) for bar in bars]
    true_ranges = [0.0] * count
    for index in range(1, count):
        true_ranges[index] = max(
            highs[index] - lows[index],
            abs(highs[index] - closes[index - 1]),
            abs(lows[index] - closes[index - 1]),
        )
    running = sum(true_ranges[1:period])
    for index in range(period, count):
        running += true_ranges[index]
        values[index] = running / period / closes[index]
        running -= true_ranges[index - period + 1]
    return values
