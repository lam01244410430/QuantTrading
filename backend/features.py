import math
from collections.abc import Mapping, Sequence
from collections import deque
from decimal import Decimal, InvalidOperation

import numpy as np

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
    "dollar_turnover_median": (2, 500),
    "btc_lag_response": (2, 500),
    "sell_pressure_absorption": (1, 500),
    "entry_weekday_relative_return": (7, 500),
}

# Features that cannot be computed from one symbol alone:
# btc_lag_response needs the BTC reference series, and
# entry_weekday_relative_return needs the whole aligned universe
# (its weekly entry returns are de-medianed cross-sectionally), so
# both are only available through compute_cross_section (panel and
# rotation share that one path). The reference-symbol requirement
# applies ONLY to btc_lag_response; entry_weekday_relative_return
# needs no reference symbol (the universe itself is the reference).
CROSS_SECTION_FEATURES = frozenset({"btc_lag_response", "entry_weekday_relative_return"})
REFERENCE_SYMBOL = "BTCUSDT"
_SVD_TOLERANCE = 1e-12


def _log_returns(closes: Sequence[float]) -> list[float | None]:
    returns: list[float | None] = [None] * len(closes)
    for index in range(1, len(closes)):
        previous, current = closes[index - 1], closes[index]
        if (
            math.isfinite(previous)
            and previous > 0
            and math.isfinite(current)
            and current > 0
        ):
            returns[index] = math.log(current / previous)
    return returns


def _fit_lag_coefficient(
    own_returns: Sequence[float | None],
    btc_returns: Sequence[float | None],
    index: int,
    period: int,
) -> float | None:
    """OLS lag coefficient c_i for the score at bar `index`.

    Fits ``r_i[j] = a + b*r_BTC[j] + c*r_BTC[j-1]`` on ``j = index-period
    .. index-1`` (``period`` rows, 3 parameters) by truncated SVD, keeping
    only singular values above ``1e-12`` times the largest. The earliest bar
    read is ``index-period-2`` (``r_BTC[j-1]`` at ``j = index-period`` needs
    closes at ``index-period-2`` and ``index-period-1``). Returns ``None``
    when the fit is rank-deficient (rank < 3), any input is missing, or the
    coefficient is not finite.
    """
    if index < period + 2:
        return None
    rows: list[tuple[float, float, float]] = []
    targets: list[float] = []
    for j in range(index - period, index):
        own = own_returns[j]
        current_btc = btc_returns[j]
        lagged_btc = btc_returns[j - 1]
        if own is None or current_btc is None or lagged_btc is None:
            return None
        rows.append((1.0, current_btc, lagged_btc))
        targets.append(own)
    matrix = np.asarray(rows, dtype=np.float64)
    target = np.asarray(targets, dtype=np.float64)
    try:
        u, singular, vt = np.linalg.svd(matrix, full_matrices=False)
    except np.linalg.LinAlgError:
        return None
    if singular.size == 0 or singular[0] <= 0:
        return None
    kept = singular > _SVD_TOLERANCE * singular[0]
    if int(kept.sum()) < 3:
        return None
    inverted = np.zeros_like(singular)
    inverted[kept] = 1.0 / singular[kept]
    coefficients = vt.T @ (inverted * (u.T @ target))
    lag = float(coefficients[2])
    return lag if math.isfinite(lag) else None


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
    *,
    reference_symbol: str = REFERENCE_SYMBOL,
) -> dict[str, list[float | None]]:
    """Cross-section feature values for every symbol in `series`.

    Single source of truth shared by the factor panel and rotation:
    F14 delegates to :func:`compute` per symbol, F15 fits the
    lagged-BTC OLS against the reference series supplied here, and
    F17 is de-medianed against the whole aligned universe on the UTC
    daily grid. All series must be aligned (same length; ``open_ts``
    must match where present). Raises ``ValueError`` when the series
    are misaligned, when the reference symbol is absent for
    btc_lag_response (the ONLY feature that needs a reference
    symbol), or when the period is out of range.
    """
    if name not in FEATURES:
        raise ValueError(f"unknown feature: {name}")
    minimum, maximum = FEATURES[name]
    if not minimum <= period <= maximum:
        raise ValueError(f"{name} period must be between {minimum} and {maximum}")
    if name not in CROSS_SECTION_FEATURES and name != "dollar_turnover_median":
        raise ValueError(f"{name} is a single-symbol feature: use compute")
    if name == "btc_lag_response" and reference_symbol not in series:
        raise ValueError(
            f"cross-section feature {name} requires reference symbol {reference_symbol}"
        )
    if name == "entry_weekday_relative_return" and period % 7:
        raise ValueError(
            "entry_weekday_relative_return period must be a whole number of weeks"
        )
    symbols = list(series)
    lengths = {len(series[symbol]) for symbol in symbols}
    if len(lengths) != 1:
        raise ValueError("cross-section series must be aligned")
    length = lengths.pop() if lengths else 0
    anchor_symbol = reference_symbol if name == "btc_lag_response" else symbols[0]
    reference_bars = series[anchor_symbol]
    for symbol in symbols:
        bars = series[symbol]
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
    if name == "dollar_turnover_median":
        return {
            symbol: compute(name, period, series[symbol]) for symbol in symbols
        }
    if name == "entry_weekday_relative_return":
        return _entry_weekday_relative_return(series, period, length)
    closes: dict[str, list[float]] = {}
    for symbol in symbols:
        parsed: list[float] = []
        for bar in series[symbol]:
            try:
                parsed.append(float(bar["close"]))
            except (KeyError, TypeError, ValueError):
                parsed.append(float("nan"))
        closes[symbol] = parsed
    btc_returns = _log_returns(closes[reference_symbol])
    result: dict[str, list[float | None]] = {}
    for symbol in symbols:
        own_returns = _log_returns(closes[symbol])
        values: list[float | None] = [None] * length
        for index in range(length):
            lag = _fit_lag_coefficient(own_returns, btc_returns, index, period)
            if lag is None:
                continue
            current_btc_return = btc_returns[index]
            if current_btc_return is None:
                continue
            if symbol == reference_symbol:
                # Structural identity: the dependent variable is itself a
                # regressor, so the OLS lag coefficient is exactly 0 when
                # the fit is valid (rank 3, finite inputs, checked above).
                values[index] = 0.0
                continue
            score = lag * current_btc_return
            values[index] = score if math.isfinite(score) else None
        result[symbol] = values
    return result



def compute(name: str, period: int, bars: Sequence[Mapping]) -> list[float | None]:
    if name not in FEATURES:
        raise ValueError(f"unknown feature: {name}")
    minimum, maximum = FEATURES[name]
    if not minimum <= period <= maximum:
        raise ValueError(f"{name} period must be between {minimum} and {maximum}")
    if name == "btc_lag_response":
        raise ValueError(
            "btc_lag_response is a cross-section feature: "
            "use compute_cross_section with the BTC reference series"
        )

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

    if name == "dollar_turnover_median":
        for index in range(period - 1, count):
            products: list[float] = []
            valid = True
            for offset in range(index - period + 1, index + 1):
                try:
                    close = float(bars[offset]["close"])
                    volume = float(bars[offset]["volume"])
                except (KeyError, TypeError, ValueError):
                    valid = False
                    break
                if (
                    not math.isfinite(close)
                    or close <= 0
                    or not math.isfinite(volume)
                    or volume < 0
                ):
                    valid = False
                    break
                products.append(close * volume)
            if not valid:
                continue
            ordered = sorted(products)
            middle = period // 2
            if period % 2:
                values[index] = ordered[middle]
            else:
                values[index] = (ordered[middle - 1] + ordered[middle]) / 2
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
