// Technical-analysis chart settings: types, presets, validation, and
// localStorage persistence keyed by chart interval.

export interface TaSettings {
  ema: { on: boolean; periods: [number, number, number] };
  sma: { on: boolean; periods: [number, number, number] };
  bollinger: { on: boolean; period: number; mult: number };
  vwap: { on: boolean };
  ichimoku: { on: boolean };
  sr: { on: boolean; levels: number; sensitivity: number };
  fibonacci: { on: boolean };
  pivot: { on: boolean };
  rsi: { on: boolean; period: number };
  macd: { on: boolean; fast: number; slow: number; signal: number };
  stochastic: { on: boolean; period: number };
  atr: { on: boolean; period: number };
  volume: { on: boolean };
  maDeviation: { on: boolean };
}

export type TaPreset = "simple" | "trader" | "full";

/** Trader preset — also the default for a first visit. */
export const DEFAULT_TA_SETTINGS: TaSettings = {
  ema: { on: true, periods: [21, 50, 200] },
  sma: { on: false, periods: [7, 25, 99] },
  bollinger: { on: true, period: 20, mult: 2 },
  vwap: { on: false },
  ichimoku: { on: false },
  sr: { on: true, levels: 3, sensitivity: 5 },
  fibonacci: { on: false },
  pivot: { on: false },
  rsi: { on: true, period: 14 },
  macd: { on: true, fast: 12, slow: 26, signal: 9 },
  stochastic: { on: false, period: 14 },
  atr: { on: false, period: 14 },
  volume: { on: true },
  maDeviation: { on: true },
};

const PRESET_ON: Record<TaPreset, (keyof TaSettings)[]> = {
  // Đơn giản: EMA + support/resistance + volume only.
  simple: ["ema", "sr", "volume"],
  // Trader: the default set above.
  trader: ["ema", "bollinger", "sr", "rsi", "macd", "volume", "maDeviation"],
  // Đầy đủ: everything on.
  full: [
    "ema", "sma", "bollinger", "vwap", "ichimoku", "sr", "fibonacci", "pivot",
    "rsi", "macd", "stochastic", "atr", "volume", "maDeviation",
  ],
};

/** Apply a preset's on/off pattern, keeping the user's numeric parameters. */
export function applyPreset(settings: TaSettings, preset: TaPreset): TaSettings {
  const on = new Set(PRESET_ON[preset]);
  const next = structuredClone(settings);
  (Object.keys(next) as (keyof TaSettings)[]).forEach((key) => {
    next[key].on = on.has(key);
  });
  return next;
}

/** Which preset the current on/off pattern matches, if any. */
export function matchingPreset(settings: TaSettings): TaPreset | null {
  for (const preset of Object.keys(PRESET_ON) as TaPreset[]) {
    const on = new Set(PRESET_ON[preset]);
    if ((Object.keys(settings) as (keyof TaSettings)[]).every((key) => settings[key].on === on.has(key))) {
      return preset;
    }
  }
  return null;
}

function clampInt(value: unknown, fallback: number, min: number, max: number): number {
  const parsed = typeof value === "number" ? value : Number(value);
  if (!Number.isFinite(parsed)) return fallback;
  return Math.min(max, Math.max(min, Math.round(parsed)));
}

function clampFloat(value: unknown, fallback: number, min: number, max: number): number {
  const parsed = typeof value === "number" ? value : Number(value);
  if (!Number.isFinite(parsed)) return fallback;
  return Math.min(max, Math.max(min, parsed));
}

function flag(value: unknown, fallback: boolean): boolean {
  return typeof value === "boolean" ? value : fallback;
}

function periods(value: unknown, fallback: [number, number, number]): [number, number, number] {
  const list = Array.isArray(value) ? value : [];
  return [
    clampInt(list[0], fallback[0], 2, 500),
    clampInt(list[1], fallback[1], 2, 500),
    clampInt(list[2], fallback[2], 2, 500),
  ];
}

/**
 * Validate untrusted stored settings against the defaults: unknown shapes
 * fall back per-field, periods clamp to 2–500, S/R levels to 1–6, swing
 * sensitivity to 2–20, Bollinger multiplier to 0.5–5.
 */
export function validateTaSettings(raw: unknown): TaSettings {
  const d = DEFAULT_TA_SETTINGS;
  if (typeof raw !== "object" || raw === null) return structuredClone(d);
  const s = raw as Record<string, Record<string, unknown> | undefined>;
  const group = (key: keyof TaSettings) =>
    typeof s[key] === "object" && s[key] !== null ? (s[key] as Record<string, unknown>) : {};
  return {
    ema: { on: flag(group("ema").on, d.ema.on), periods: periods(group("ema").periods, d.ema.periods) },
    sma: { on: flag(group("sma").on, d.sma.on), periods: periods(group("sma").periods, d.sma.periods) },
    bollinger: {
      on: flag(group("bollinger").on, d.bollinger.on),
      period: clampInt(group("bollinger").period, d.bollinger.period, 2, 500),
      mult: clampFloat(group("bollinger").mult, d.bollinger.mult, 0.5, 5),
    },
    vwap: { on: flag(group("vwap").on, d.vwap.on) },
    ichimoku: { on: flag(group("ichimoku").on, d.ichimoku.on) },
    sr: {
      on: flag(group("sr").on, d.sr.on),
      levels: clampInt(group("sr").levels, d.sr.levels, 1, 6),
      sensitivity: clampInt(group("sr").sensitivity, d.sr.sensitivity, 2, 20),
    },
    fibonacci: { on: flag(group("fibonacci").on, d.fibonacci.on) },
    pivot: { on: flag(group("pivot").on, d.pivot.on) },
    rsi: { on: flag(group("rsi").on, d.rsi.on), period: clampInt(group("rsi").period, d.rsi.period, 2, 500) },
    macd: {
      on: flag(group("macd").on, d.macd.on),
      fast: clampInt(group("macd").fast, d.macd.fast, 2, 500),
      slow: clampInt(group("macd").slow, d.macd.slow, 2, 500),
      signal: clampInt(group("macd").signal, d.macd.signal, 2, 500),
    },
    stochastic: {
      on: flag(group("stochastic").on, d.stochastic.on),
      period: clampInt(group("stochastic").period, d.stochastic.period, 2, 500),
    },
    atr: { on: flag(group("atr").on, d.atr.on), period: clampInt(group("atr").period, d.atr.period, 2, 500) },
    volume: { on: flag(group("volume").on, d.volume.on) },
    maDeviation: { on: flag(group("maDeviation").on, d.maDeviation.on) },
  };
}

export function taSettingsKey(interval: string): string {
  return `qt-ta-settings:${interval}`;
}

type StorageLike = Pick<Storage, "getItem" | "setItem">;

// In-memory fallback for when Web Storage is unavailable or throws
// (blocked cookies, private mode): settings then live for the session
// instead of crashing the chart. Note even reading `window.localStorage`
// can throw in those contexts, so resolution happens inside try/catch.
const memoryFallback = new Map<string, string>();

function resolveStorage(storage?: StorageLike): StorageLike | null {
  try {
    return storage ?? globalThis.localStorage ?? null;
  } catch {
    return null;
  }
}

/** Load settings for an interval; corrupt or missing storage yields defaults. */
export function loadTaSettings(interval: string, storage?: StorageLike): TaSettings {
  const key = taSettingsKey(interval);
  let raw: string | null | undefined;
  try {
    raw = resolveStorage(storage)?.getItem(key);
  } catch {
    raw = undefined; // storage blocked: fall back to the in-memory copy
  }
  if (raw === null || raw === undefined) raw = memoryFallback.get(key);
  if (!raw) return structuredClone(DEFAULT_TA_SETTINGS);
  try {
    return validateTaSettings(JSON.parse(raw));
  } catch {
    return structuredClone(DEFAULT_TA_SETTINGS);
  }
}

export function saveTaSettings(interval: string, settings: TaSettings, storage?: StorageLike): void {
  const key = taSettingsKey(interval);
  const raw = JSON.stringify(settings);
  memoryFallback.set(key, raw);
  try {
    resolveStorage(storage)?.setItem(key, raw);
  } catch {
    // Storage blocked/full: the in-memory copy above keeps the session working.
  }
}
