import { describe, expect, it } from "vitest";
import {
  atr, bollinger, ema, fibonacciLevels, ichimoku, macd, pivotPoints, rsi, sma,
  stochastic, swingLevels, vwap, type NumericCandle,
} from "@/lib/indicators";
import {
  applyPreset, DEFAULT_TA_SETTINGS, loadTaSettings, matchingPreset,
  saveTaSettings, taSettingsKey, validateTaSettings,
} from "@/lib/ta-settings";

function candle(time: number, open: number, high: number, low: number, close: number, volume = 1): NumericCandle {
  return { time, open, high, low, close, volume };
}

describe("sma", () => {
  it("averages the last period values", () => {
    // (1+2+3)/3=2, (2+3+4)/3=3, (3+4+5)/3=4
    expect(sma([1, 2, 3, 4, 5], 3)).toEqual([null, null, 2, 3, 4]);
  });
});

describe("ema", () => {
  it("seeds with SMA then applies k=2/(n+1)", () => {
    // period 3, k=0.5; seed (1+2+3)/3=2; next 4*0.5+2*0.5=3; next 5*0.5+3*0.5=4
    expect(ema([1, 2, 3, 4, 5], 3)).toEqual([null, null, 2, 3, 4]);
  });

  it("plots the seed point when period equals the series length", () => {
    expect(ema([1, 2, 3], 3)).toEqual([null, null, 2]);
    expect(sma([1, 2, 3], 3)).toEqual([null, null, 2]);
  });
});

describe("bollinger", () => {
  it("uses SMA ± mult × population standard deviation", () => {
    // Classic example: closes mean 5, population sd 2 → 5 ± 2*2 = [1, 9]
    const bands = bollinger([2, 4, 4, 4, 5, 5, 7, 9], 8, 2);
    expect(bands.middle[7]).toBe(5);
    expect(bands.upper[7]).toBe(9);
    expect(bands.lower[7]).toBe(1);
    expect(bands.middle[6]).toBeNull();
  });
});

describe("vwap", () => {
  it("weights typical price by volume and resets each UTC day", () => {
    const day = 86400 * 20000;
    const candles = [
      candle(day, 10, 12, 8, 10, 100), // typical (12+8+10)/3 = 10
      candle(day + 3600, 20, 22, 18, 20, 300), // typical 20; (10*100+20*300)/400 = 17.5
      candle(day + 86400, 30, 32, 28, 30, 50), // new day: typical 30 alone
    ];
    const result = vwap(candles);
    expect(result.values).toEqual([10, 17.5, 30]);
    expect(result.partialCurrentDay).toBe(false);
  });

  it("flags a current day that starts mid-day in the loaded data", () => {
    const day = 86400 * 20000;
    // Series begins at 10:00 UTC: earlier volume is missing, anchor is the
    // first loaded candle, and the caller must label it as partial.
    const partial = vwap([candle(day + 36000, 10, 12, 8, 10, 100), candle(day + 39600, 20, 22, 18, 20, 300)]);
    expect(partial.values).toEqual([10, 17.5]);
    expect(partial.partialCurrentDay).toBe(true);
    // Previous day present but midnight candle missing: still partial.
    const gap = vwap([candle(day - 3600, 10, 12, 8, 10), candle(day + 3600, 10, 12, 8, 10)]);
    expect(gap.partialCurrentDay).toBe(true);
    expect(vwap([])).toEqual({ values: [], partialCurrentDay: false });
  });
});

describe("ichimoku", () => {
  it("computes Hosoda 9/26/52 midpoints", () => {
    // high=i+2, low=i: tenkan@8 = (max high 10 + min low 0)/2 = 5
    // kijun@25 = (27 + 0)/2 = 13.5; tenkan@25 = (27 + 17)/2 = 22
    // senkouA@25 = (22 + 13.5)/2 = 17.75; senkouB@51 = (53 + 0)/2 = 26.5
    const candles = Array.from({ length: 52 }, (_, i) => candle(i * 3600, i + 1, i + 2, i, i + 1));
    const cloud = ichimoku(candles);
    expect(cloud.tenkan[8]).toBe(5);
    expect(cloud.kijun[25]).toBe(13.5);
    expect(cloud.senkouA[25]).toBe(17.75);
    expect(cloud.senkouB[51]).toBe(26.5);
    expect(cloud.chikou[51]).toBe(52);
    expect(cloud.displacement).toBe(26);
  });
});

describe("rsi", () => {
  it("applies Wilder smoothing", () => {
    // period 2, closes 10,11,10,11,10: changes +1,-1,+1,-1
    // seed avgGain=avgLoss=0.5 → RSI 50
    // +1: avgGain=(0.5+1)/2=0.75, avgLoss=0.25, RS=3 → RSI 75
    // -1: avgGain=0.375, avgLoss=(0.25+1)/2=0.625, RS=0.6 → RSI 37.5
    expect(rsi([10, 11, 10, 11, 10], 2)).toEqual([null, null, 50, 75, 37.5]);
  });
});

describe("macd", () => {
  it("is EMA(fast) − EMA(slow) with EMA signal", () => {
    // closes 1..6, fast 2 (k=2/3): seed 1.5, then 2.5, 3.5, 4.5, 5.5
    // slow 3 (k=0.5): seed 2, then 3, 4, 5 → MACD = 0.5 from index 2
    // signal EMA(2) of [0.5,0.5,...] seeded 0.5 at index 3, histogram 0
    const result = macd([1, 2, 3, 4, 5, 6], 2, 3, 2);
    expect(result.macd).toEqual([null, null, 0.5, 0.5, 0.5, 0.5]);
    expect(result.signal).toEqual([null, null, null, 0.5, 0.5, 0.5]);
    expect(result.histogram[5]).toBe(0);
  });
});

describe("stochastic", () => {
  it("computes %K position in range and %D as SMA(3) of %K", () => {
    // period 3, range high 12 low 8 throughout; closes 11,10,9
    // %K = 100*(11-8)/4=75, 50, 25; %D at last = (75+50+25)/3 = 50
    const candles = [
      candle(0, 10, 12, 8, 10), candle(1, 10, 12, 8, 10), candle(2, 10, 12, 8, 11),
      candle(3, 10, 12, 8, 10), candle(4, 10, 12, 8, 9),
    ];
    const result = stochastic(candles, 3);
    expect(result.k).toEqual([null, null, 75, 50, 25]);
    expect(result.d[4]).toBe(50);
  });
});

describe("atr", () => {
  it("smooths true range the Wilder way", () => {
    // TR: candle0 10-8=2; candle1 max(2, |11-9|, |9-9|)=2 → ATR(2) seed = 2
    // candle2 max(4, |14-10|, |10-10|)=4 → ATR = (2*1+4)/2 = 3
    const candles = [
      candle(0, 9, 10, 8, 9), candle(1, 10, 11, 9, 10), candle(2, 11, 14, 10, 11),
    ];
    expect(atr(candles, 2)).toEqual([null, 2, 3]);
  });
});

describe("swingLevels", () => {
  it("clusters swing highs/lows and ranks by touches", () => {
    // Two swing highs at 100, two swing lows at 90, last close 95.
    const highs = [95, 97, 100, 97, 95, 97, 100, 97, 95, 96, 95, 96];
    const lows = [93, 92, 94, 92, 90, 92, 94, 92, 90, 94, 93, 94];
    const candles = highs.map((high, i) => candle(i * 3600, 95, high, lows[i], i === 11 ? 95 : 94));
    const levels = swingLevels(candles, 2, 3);
    expect(levels.resistance[0]).toEqual({ price: 100, touches: 2 });
    expect(levels.support[0]).toEqual({ price: 90, touches: 2 });
  });
});

describe("fibonacciLevels", () => {
  it("retraces the latest major swing at standard ratios", () => {
    // Low 10 first, high 20 later: upswing, 61.8% level = 20 − 0.618*10 = 13.82
    const candles = [candle(0, 12, 13, 10, 12), candle(1, 15, 20, 14, 18), candle(2, 17, 18, 16, 17)];
    const fib = fibonacciLevels(candles);
    expect(fib?.direction).toBe("up");
    expect(fib?.levels.map((level) => level.ratio)).toEqual([0, 0.236, 0.382, 0.5, 0.618, 0.786, 1]);
    expect(fib?.levels[4].price).toBeCloseTo(13.82);
  });
});

describe("pivotPoints", () => {
  it("uses classic floor-trader formulas on the previous UTC day", () => {
    // Previous day H=110 L=90 C=100: P=100, R1=2*100−90=110, S1=2*100−110=90,
    // R2=100+20=120, S2=100−20=80 (daily candles: one candle covers the day)
    const day = 86400 * 20000;
    const candles = [
      candle(day, 95, 110, 90, 100),
      candle(day + 86400, 101, 105, 99, 102),
    ];
    expect(pivotPoints(candles, 86400)).toEqual({ p: 100, r1: 110, s1: 90, r2: 120, s2: 80 });
  });

  it("returns null when the previous day is absent", () => {
    expect(pivotPoints([candle(86400 * 20000, 1, 2, 0.5, 1.5)], 3600)).toBeNull();
  });

  it("returns null when the previous day is only partially covered", () => {
    const day = 86400 * 20000;
    const hourly = (startHour: number, hours: number) =>
      Array.from({ length: hours }, (_, i) => candle(day + (startHour + i) * 3600, 95, 110, 90, 100));
    const today = [candle(day + 86400, 101, 105, 99, 102)];
    // Full previous day: 24 hourly candles from 00:00.
    expect(pivotPoints([...hourly(0, 24), ...today], 3600)).not.toBeNull();
    // Starts mid-day (early hours missing): H/L/C would be wrong.
    expect(pivotPoints([...hourly(6, 18), ...today], 3600)).toBeNull();
    // Ends before the day boundary (close is not the day close).
    expect(pivotPoints([...hourly(0, 20), ...today], 3600)).toBeNull();
    // Gap in the middle.
    expect(pivotPoints([...hourly(0, 12), ...hourly(13, 11), ...today], 3600)).toBeNull();
    // Weekly candles can never give a previous-day OHLC.
    expect(pivotPoints([candle(day, 95, 110, 90, 100), ...today], 604800)).toBeNull();
  });
});

describe("ta-settings", () => {
  it("defaults to the Trader preset", () => {
    expect(matchingPreset(DEFAULT_TA_SETTINGS)).toBe("trader");
    expect(DEFAULT_TA_SETTINGS.ema.periods).toEqual([21, 50, 200]);
    expect(DEFAULT_TA_SETTINGS.sma.periods).toEqual([7, 25, 99]);
  });

  it("presets switch on/off patterns and keep numeric parameters", () => {
    const custom = structuredClone(DEFAULT_TA_SETTINGS);
    custom.ema.periods = [9, 21, 50];
    const simple = applyPreset(custom, "simple");
    expect(matchingPreset(simple)).toBe("simple");
    expect(simple.ema.on).toBe(true);
    expect(simple.sr.on).toBe(true);
    expect(simple.volume.on).toBe(true);
    expect(simple.rsi.on).toBe(false);
    expect(simple.maDeviation.on).toBe(false);
    expect(simple.ema.periods).toEqual([9, 21, 50]);
    const full = applyPreset(custom, "full");
    expect(matchingPreset(full)).toBe("full");
    expect(Object.values(full).every((group) => group.on)).toBe(true);
  });

  it("validates and clamps stored settings, ignoring corrupt shapes", () => {
    const validated = validateTaSettings({
      ema: { on: "yes", periods: [1, 9999, "x"] },
      sr: { on: true, levels: 99, sensitivity: 1 },
      bollinger: { on: true, period: 20, mult: 99 },
      rsi: null,
    });
    expect(validated.ema.on).toBe(DEFAULT_TA_SETTINGS.ema.on);
    expect(validated.ema.periods).toEqual([2, 500, 200]);
    expect(validated.sr.levels).toBe(6);
    expect(validated.sr.sensitivity).toBe(2);
    expect(validated.bollinger.mult).toBe(5);
    expect(validated.rsi).toEqual(DEFAULT_TA_SETTINGS.rsi);
    expect(validateTaSettings("garbage")).toEqual(DEFAULT_TA_SETTINGS);
    expect(validateTaSettings(null)).toEqual(DEFAULT_TA_SETTINGS);
  });

  it("round-trips through storage keyed by interval", () => {
    const store = new Map<string, string>();
    const storage = {
      getItem: (key: string) => store.get(key) ?? null,
      setItem: (key: string, value: string) => { store.set(key, value); },
    };
    expect(loadTaSettings("1h", storage)).toEqual(DEFAULT_TA_SETTINGS);
    const changed = applyPreset(DEFAULT_TA_SETTINGS, "full");
    saveTaSettings("1h", changed, storage);
    expect(store.has(taSettingsKey("1h"))).toBe(true);
    expect(loadTaSettings("1h", storage)).toEqual(changed);
    expect(loadTaSettings("1d", storage)).toEqual(DEFAULT_TA_SETTINGS);
    store.set(taSettingsKey("1h"), "{corrupt");
    expect(loadTaSettings("1h", storage)).toEqual(DEFAULT_TA_SETTINGS);
  });

  it("falls back to in-memory settings when storage throws", () => {
    // Blocked cookies / private mode: getItem and setItem both throw.
    const blocked = {
      getItem: (): string | null => { throw new Error("SecurityError"); },
      setItem: (): void => { throw new Error("SecurityError"); },
    };
    expect(loadTaSettings("4h", blocked)).toEqual(DEFAULT_TA_SETTINGS);
    const changed = applyPreset(DEFAULT_TA_SETTINGS, "simple");
    expect(() => saveTaSettings("4h", changed, blocked)).not.toThrow();
    // Session copy survives even though storage never accepted the write.
    expect(loadTaSettings("4h", blocked)).toEqual(changed);
  });
});
