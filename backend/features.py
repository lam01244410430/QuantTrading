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
    "open_interest_change": (1, 500),
    "basis": (1, 500),
}


def compute(name: str, period: int, bars: Sequence[Mapping]) -> list[float | None]:
    if name not in FEATURES:
        raise ValueError(f"unknown feature: {name}")
    minimum, maximum = FEATURES[name]
    if not minimum <= period <= maximum:
        raise ValueError(f"{name} period must be between {minimum} and {maximum}")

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

    if name == "open_interest_change":
        levels = []
        for bar in bars:
            try:
                level = float(bar["open_interest"]) if bar.get("open_interest") is not None else None
            except (TypeError, ValueError):
                level = None
            levels.append(level if level is not None and math.isfinite(level) and level > 0 else None)
        for index in range(period, count):
            if all(level is not None for level in levels[index - period:index + 1]):
                values[index] = levels[index] / levels[index - period] - 1
        return values

    if name == "basis":
        premiums = []
        for bar in bars:
            try:
                premium = float(bar["premium"]) if bar.get("premium") is not None else None
            except (TypeError, ValueError):
                premium = None
            premiums.append(premium if premium is not None and math.isfinite(premium) else None)
        for index in range(period - 1, count):
            window = premiums[index - period + 1:index + 1]
            if all(value is not None for value in window):
                values[index] = math.fsum(window) / period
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
