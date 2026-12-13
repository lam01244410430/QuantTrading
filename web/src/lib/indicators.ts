// Technical-analysis indicators, each implemented from its standard published
// definition (cited per function). No invented formulas: where a parameter is
// an implementation choice rather than part of the published method (the
// support/resistance clustering tolerance), the comment says so explicitly.

export interface NumericCandle {
  time: number; // Unix seconds, UTC
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
}

/** Series aligned with the input; null where the indicator is not yet defined. */
export type IndicatorSeries = (number | null)[];

function blank(length: number): IndicatorSeries {
  return new Array<number | null>(length).fill(null);
}

/**
 * Simple moving average: arithmetic mean of the last `period` values.
 * Standard definition (Murphy, "Technical Analysis of the Financial Markets", ch. 9).
 */
export function sma(values: number[], period: number): IndicatorSeries {
  const out = blank(values.length);
  if (period < 1) return out;
  let sum = 0;
  for (let i = 0; i < values.length; i += 1) {
    sum += values[i];
    if (i >= period) sum -= values[i - period];
    if (i >= period - 1) out[i] = sum / period;
  }
  return out;
}

/**
 * Exponential moving average: EMA_t = close_t * k + EMA_{t-1} * (1 - k) with
 * smoothing constant k = 2 / (period + 1), seeded with the SMA of the first
 * `period` values. Standard definition (Murphy, ch. 9).
 */
export function ema(values: number[], period: number): IndicatorSeries {
  const out = blank(values.length);
  if (period < 1 || values.length < period) return out;
  const k = 2 / (period + 1);
  let seed = 0;
  for (let i = 0; i < period; i += 1) seed += values[i];
  let current = seed / period;
  out[period - 1] = current;
  for (let i = period; i < values.length; i += 1) {
    current = values[i] * k + current * (1 - k);
    out[i] = current;
  }
  return out;
}

/**
 * Bollinger Bands (John Bollinger, "Bollinger on Bollinger Bands", 2001):
 * middle = SMA(period) of closes; upper/lower = middle ± mult × population
 * standard deviation of the same `period` closes. Defaults period 20, mult 2.
 */
export function bollinger(
  closes: number[],
  period: number,
  mult: number,
): { middle: IndicatorSeries; upper: IndicatorSeries; lower: IndicatorSeries } {
  const middle = sma(closes, period);
  const upper = blank(closes.length);
  const lower = blank(closes.length);
  for (let i = period - 1; i < closes.length; i += 1) {
    const mean = middle[i];
    if (mean === null) continue;
    let squares = 0;
    for (let j = i - period + 1; j <= i; j += 1) squares += (closes[j] - mean) ** 2;
    const deviation = Math.sqrt(squares / period); // population, per Bollinger
    upper[i] = mean + mult * deviation;
    lower[i] = mean - mult * deviation;
  }
  return { middle, upper, lower };
}

/**
 * VWAP (volume-weighted average price), standard intraday definition:
 * cumulative Σ(typical price × volume) / Σ(volume), where typical price =
 * (high + low + close) / 3, anchored (reset) at each UTC day start.
 * When the loaded candles start mid-day, that day's anchor is the first
 * loaded candle instead of the day start and earlier volume is missing;
 * `partialCurrentDay` flags that for the latest day so the caller can
 * label the legend honestly instead of presenting a full-session VWAP.
 */
export function vwap(candles: NumericCandle[]): { values: IndicatorSeries; partialCurrentDay: boolean } {
  const out = blank(candles.length);
  let day = -1;
  let priceVolume = 0;
  let volume = 0;
  for (let i = 0; i < candles.length; i += 1) {
    const candleDay = Math.floor(candles[i].time / 86400);
    if (candleDay !== day) {
      day = candleDay;
      priceVolume = 0;
      volume = 0;
    }
    const typical = (candles[i].high + candles[i].low + candles[i].close) / 3;
    priceVolume += typical * candles[i].volume;
    volume += candles[i].volume;
    out[i] = volume > 0 ? priceVolume / volume : null;
  }
  const last = candles.at(-1);
  const partialCurrentDay = last !== undefined
    && candles.find((candle) => Math.floor(candle.time / 86400) === Math.floor(last.time / 86400))!.time
      > Math.floor(last.time / 86400) * 86400;
  return { values: out, partialCurrentDay };
}

function midpoint(candles: NumericCandle[], end: number, period: number): number | null {
  if (end + 1 < period) return null;
  let highest = -Infinity;
  let lowest = Infinity;
  for (let i = end - period + 1; i <= end; i += 1) {
    highest = Math.max(highest, candles[i].high);
    lowest = Math.min(lowest, candles[i].low);
  }
  return (highest + lowest) / 2;
}

/**
 * Ichimoku Kinko Hyo (Goichi Hosoda, 1969), standard 9/26/52 parameters:
 * Tenkan-sen = midpoint of highest high / lowest low over 9 periods;
 * Kijun-sen = same over 26; Senkou Span A = (Tenkan + Kijun) / 2 plotted
 * 26 periods ahead; Senkou Span B = midpoint over 52 plotted 26 ahead;
 * Chikou Span = close plotted 26 periods back. Returned series are aligned
 * to their source candle; the caller applies the ±26 displacement when
 * drawing (see `displacement`).
 */
export function ichimoku(candles: NumericCandle[]): {
  tenkan: IndicatorSeries;
  kijun: IndicatorSeries;
  senkouA: IndicatorSeries;
  senkouB: IndicatorSeries;
  chikou: IndicatorSeries;
  displacement: number;
} {
  const tenkan = candles.map((_, i) => midpoint(candles, i, 9));
  const kijun = candles.map((_, i) => midpoint(candles, i, 26));
  const senkouA = candles.map((_, i) =>
    tenkan[i] !== null && kijun[i] !== null ? ((tenkan[i] as number) + (kijun[i] as number)) / 2 : null,
  );
  const senkouB = candles.map((_, i) => midpoint(candles, i, 52));
  const chikou = candles.map((candle) => candle.close);
  return { tenkan, kijun, senkouA, senkouB, chikou, displacement: 26 };
}

/**
 * RSI (J. Welles Wilder Jr., "New Concepts in Technical Trading Systems",
 * 1978): RSI = 100 − 100 / (1 + avgGain / avgLoss), averages seeded with the
 * simple mean of the first `period` gains/losses, then Wilder smoothing
 * avg = (avg × (period − 1) + current) / period. Default period 14;
 * 30/70 are Wilder's oversold/overbought guides.
 */
export function rsi(closes: number[], period: number): IndicatorSeries {
  const out = blank(closes.length);
  if (period < 1 || closes.length <= period) return out;
  let avgGain = 0;
  let avgLoss = 0;
  for (let i = 1; i <= period; i += 1) {
    const change = closes[i] - closes[i - 1];
    if (change > 0) avgGain += change;
    else avgLoss -= change;
  }
  avgGain /= period;
  avgLoss /= period;
  const value = () => (avgLoss === 0 ? 100 : 100 - 100 / (1 + avgGain / avgLoss));
  out[period] = value();
  for (let i = period + 1; i < closes.length; i += 1) {
    const change = closes[i] - closes[i - 1];
    avgGain = (avgGain * (period - 1) + Math.max(change, 0)) / period;
    avgLoss = (avgLoss * (period - 1) + Math.max(-change, 0)) / period;
    out[i] = value();
  }
  return out;
}

/**
 * MACD (Gerald Appel, 1979): MACD line = EMA(fast) − EMA(slow) of closes
 * (defaults 12/26), signal line = EMA(signalPeriod) of the MACD line
 * (default 9), histogram = MACD − signal. EMAs seeded as in `ema` above.
 */
export function macd(
  closes: number[],
  fast: number,
  slow: number,
  signalPeriod: number,
): { macd: IndicatorSeries; signal: IndicatorSeries; histogram: IndicatorSeries } {
  const fastEma = ema(closes, fast);
  const slowEma = ema(closes, slow);
  const macdLine = closes.map((_, i) =>
    fastEma[i] !== null && slowEma[i] !== null ? (fastEma[i] as number) - (slowEma[i] as number) : null,
  );
  const signalLine = blank(closes.length);
  const histogram = blank(closes.length);
  const defined = macdLine.flatMap((value, i) => (value === null ? [] : [{ i, value }]));
  const signalValues = ema(defined.map((point) => point.value), signalPeriod);
  defined.forEach((point, index) => {
    signalLine[point.i] = signalValues[index];
    if (signalValues[index] !== null) histogram[point.i] = point.value - (signalValues[index] as number);
  });
  return { macd: macdLine, signal: signalLine, histogram };
}

/**
 * Stochastic oscillator (George Lane, 1950s): %K = 100 × (close − lowest low)
 * / (highest high − lowest low) over `period` (default 14); %D = SMA(3) of
 * %K. 20/80 are Lane's oversold/overbought guides. A perfectly flat range
 * (highest = lowest) has no defined %K; 50 (midpoint) is plotted by the
 * common charting convention.
 */
export function stochastic(
  candles: NumericCandle[],
  period: number,
  smooth = 3,
): { k: IndicatorSeries; d: IndicatorSeries } {
  const k = blank(candles.length);
  for (let i = period - 1; i < candles.length; i += 1) {
    let highest = -Infinity;
    let lowest = Infinity;
    for (let j = i - period + 1; j <= i; j += 1) {
      highest = Math.max(highest, candles[j].high);
      lowest = Math.min(lowest, candles[j].low);
    }
    k[i] = highest === lowest ? 50 : (100 * (candles[i].close - lowest)) / (highest - lowest);
  }
  const defined = k.flatMap((value, i) => (value === null ? [] : [{ i, value }]));
  const smoothed = sma(defined.map((point) => point.value), smooth);
  const d = blank(candles.length);
  defined.forEach((point, index) => {
    d[point.i] = smoothed[index];
  });
  return { k, d };
}

/**
 * ATR (Wilder, 1978): true range = max(high − low, |high − prev close|,
 * |low − prev close|); ATR seeded with the SMA of the first `period` true
 * ranges, then Wilder smoothing. Default period 14.
 */
export function atr(candles: NumericCandle[], period: number): IndicatorSeries {
  const out = blank(candles.length);
  if (period < 1 || candles.length < period) return out;
  const trueRange = candles.map((candle, i) =>
    i === 0
      ? candle.high - candle.low
      : Math.max(
          candle.high - candle.low,
          Math.abs(candle.high - candles[i - 1].close),
          Math.abs(candle.low - candles[i - 1].close),
        ),
  );
  let current = 0;
  for (let i = 0; i < period; i += 1) current += trueRange[i];
  current /= period;
  out[period - 1] = current;
  for (let i = period; i < candles.length; i += 1) {
    current = (current * (period - 1) + trueRange[i]) / period;
    out[i] = current;
  }
  return out;
}

export interface SwingLevel {
  price: number;
  touches: number;
}

/**
 * Support/resistance from swing pivots — the standard swing high/low method
 * (Murphy, ch. 4): a swing high is a candle whose high is strictly the
 * highest within ±`sensitivity` candles (swing low symmetric). Nearby swing
 * prices are clustered into one level; the 0.5% clustering tolerance is an
 * implementation choice for grouping, not part of the published method.
 * Levels are ranked by touch count (then closeness to the last close), the
 * top `perSide` above the last close are resistance, below are support.
 */
export function swingLevels(
  candles: NumericCandle[],
  sensitivity: number,
  perSide: number,
  tolerance = 0.005,
): { support: SwingLevel[]; resistance: SwingLevel[] } {
  const points: number[] = [];
  for (let i = sensitivity; i < candles.length - sensitivity; i += 1) {
    let swingHigh = true;
    let swingLow = true;
    for (let j = i - sensitivity; j <= i + sensitivity; j += 1) {
      if (j === i) continue;
      if (candles[j].high >= candles[i].high) swingHigh = false;
      if (candles[j].low <= candles[i].low) swingLow = false;
    }
    if (swingHigh) points.push(candles[i].high);
    if (swingLow) points.push(candles[i].low);
  }
  const clusters: { sum: number; touches: number }[] = [];
  for (const price of [...points].sort((a, b) => a - b)) {
    const last = clusters[clusters.length - 1];
    if (last && Math.abs(price - last.sum / last.touches) <= (last.sum / last.touches) * tolerance) {
      last.sum += price;
      last.touches += 1;
    } else {
      clusters.push({ sum: price, touches: 1 });
    }
  }
  const lastClose = candles.at(-1)?.close ?? 0;
  const levels = clusters.map((cluster) => ({ price: cluster.sum / cluster.touches, touches: cluster.touches }));
  const rank = (a: SwingLevel, b: SwingLevel) =>
    b.touches - a.touches || Math.abs(a.price - lastClose) - Math.abs(b.price - lastClose);
  return {
    resistance: levels.filter((level) => level.price > lastClose).sort(rank).slice(0, perSide),
    support: levels.filter((level) => level.price < lastClose).sort(rank).slice(0, perSide),
  };
}

/**
 * Fibonacci retracement of the most recent major swing (highest high vs
 * lowest low in the loaded candles; whichever came later sets direction).
 * Levels are the standard retracement ratios 0 / 23.6 / 38.2 / 50 / 61.8 /
 * 78.6 / 100% of the swing range (ratios from the Fibonacci sequence;
 * 50% is the conventional midpoint, not a Fibonacci ratio).
 */
export function fibonacciLevels(
  candles: NumericCandle[],
): { direction: "up" | "down"; levels: { ratio: number; price: number }[] } | null {
  if (candles.length < 2) return null;
  let highIndex = 0;
  let lowIndex = 0;
  candles.forEach((candle, i) => {
    if (candle.high > candles[highIndex].high) highIndex = i;
    if (candle.low < candles[lowIndex].low) lowIndex = i;
  });
  const high = candles[highIndex].high;
  const low = candles[lowIndex].low;
  if (high === low) return null;
  const ratios = [0, 0.236, 0.382, 0.5, 0.618, 0.786, 1];
  // High after low: upswing, retracement measured down from the high.
  // Low after high: downswing, retracement measured up from the low.
  const direction = highIndex > lowIndex ? "up" : "down";
  return {
    direction,
    levels: ratios.map((ratio) => ({
      ratio,
      price: direction === "up" ? high - ratio * (high - low) : low + ratio * (high - low),
    })),
  };
}

/**
 * Classic floor-trader pivot points from the previous UTC day's OHLC in the
 * loaded candles: P = (H + L + C) / 3, R1 = 2P − L, S1 = 2P − H,
 * R2 = P + (H − L), S2 = P − (H − L). The formulas need the full previous
 * day, so this returns null (caller omits the component entirely) unless
 * the previous day is completely covered at the given candle interval:
 * first candle at the day start, last candle ending at the day boundary,
 * and no missing candles in between. Intervals longer than a day (weekly
 * candles) never qualify.
 */
export function pivotPoints(
  candles: NumericCandle[],
  intervalSeconds: number,
): { p: number; r1: number; s1: number; r2: number; s2: number } | null {
  if (candles.length === 0 || intervalSeconds < 1 || intervalSeconds > 86400) return null;
  const lastDay = Math.floor(candles[candles.length - 1].time / 86400);
  const dayStart = (lastDay - 1) * 86400;
  const previous = candles.filter((candle) => Math.floor(candle.time / 86400) === lastDay - 1);
  if (previous.length === 0) return null;
  const coversStart = previous[0].time - dayStart < intervalSeconds;
  const coversEnd = previous[previous.length - 1].time + intervalSeconds >= dayStart + 86400;
  const expected = 86400 / intervalSeconds;
  const complete = Number.isInteger(expected) ? previous.length >= expected : coversStart && coversEnd;
  if (!coversStart || !coversEnd || !complete) return null;
  const high = Math.max(...previous.map((candle) => candle.high));
  const low = Math.min(...previous.map((candle) => candle.low));
  const close = previous[previous.length - 1].close;
  const p = (high + low + close) / 3;
  return { p, r1: 2 * p - low, s1: 2 * p - high, r2: p + (high - low), s2: p - (high - low) };
}
