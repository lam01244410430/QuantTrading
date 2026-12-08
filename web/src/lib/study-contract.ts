import { COIN_SYMBOLS } from "./contract";
import type { ContractIssue, Interval, StudyFeature, StudyFeatureName, StudyRequest } from "./types";

const INTERVAL_SECONDS: Record<Interval, number> = {
  "15m": 900,
  "1h": 3600,
  "4h": 14400,
  "1d": 86400,
};
const PERIODS: Record<StudyFeatureName, readonly [number, number]> = {
  momentum: [1, 500],
  volatility: [2, 500],
  vol_adj_momentum: [2, 500],
  ma_gap: [2, 500],
  rsi: [2, 100],
  range_position: [2, 500],
  volume_ratio: [2, 500],
  atr_share: [2, 100],
  taker_buy_ratio: [1, 500],
  funding_rate: [1, 500],
};
const FEATURES = new Set<string>(Object.keys(PERIODS));
const INTERVALS = new Set<string>(Object.keys(INTERVAL_SECONDS));
const ALLOWED_KEYS = new Set([
  "symbols",
  "interval",
  "start_time",
  "end_time",
  "features",
  "horizons",
  "split_pct",
]);

function issue(column: string, message: string): ContractIssue {
  return { code: "E102_BAD_PARAMETER", row: 0, column, message };
}

function record(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}

function strictInteger(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value);
}

export function validateStudyRequest(input: Record<string, unknown>): {
  valid: boolean;
  request?: StudyRequest;
  issues: ContractIssue[];
} {
  const issues: ContractIssue[] = [];
  for (const key of Object.keys(input)) {
    if (!ALLOWED_KEYS.has(key)) {
      issues.push(issue("request", "Unexpected parameter."));
      break;
    }
  }

  const rawSymbols = input.symbols;
  const symbols = Array.isArray(rawSymbols)
    ? rawSymbols.filter((value): value is string => typeof value === "string")
    : [];
  if (
    !Array.isArray(rawSymbols)
    || symbols.length !== rawSymbols.length
    || symbols.length < 1
    || symbols.length > 10
    || symbols.some((symbol) => !COIN_SYMBOLS.has(symbol))
    || new Set(symbols).size !== symbols.length
  ) {
    issues.push(issue("symbols", "Select 1–10 distinct supported coins."));
  }

  const rawInterval = input.interval;
  const interval = typeof rawInterval === "string" ? rawInterval : "";
  if (!INTERVALS.has(interval)) issues.push(issue("interval", "Select a supported interval."));

  const rawStart = input.start_time;
  const rawEnd = input.end_time;
  let start_time: number | undefined;
  let end_time: number | undefined;
  const hasRange = rawStart !== undefined || rawEnd !== undefined;
  if (hasRange) {
    if (
      !strictInteger(rawStart)
      || !strictInteger(rawEnd)
      || rawStart < 0
      || rawEnd < 0
      || rawStart > 253402300799
      || rawEnd > 253402300799
    ) {
      issues.push(issue("date_range", "Enter a valid start and end date."));
    } else {
      start_time = rawStart;
      end_time = rawEnd;
      if (INTERVALS.has(interval)) {
        const step = INTERVAL_SECONDS[interval as Interval];
        const bars = Math.ceil(end_time / step) - Math.ceil(start_time / step);
        if (bars < 2 || bars > 10_000) {
          issues.push(issue("date_range", "The date range must cover 2–10,000 bars."));
        }
      }
    }
  }

  const rawFeatures = input.features;
  const features: StudyFeature[] = [];
  const featureKeys = new Set<string>();
  if (!Array.isArray(rawFeatures) || rawFeatures.length < 1 || rawFeatures.length > 8) {
    issues.push(issue("features", "Select 1–8 features."));
  } else {
    rawFeatures.forEach((raw, index) => {
      if (!record(raw) || Object.keys(raw).some((key) => key !== "name" && key !== "period")) {
        issues.push(issue(`features.${index}`, "Feature fields are invalid."));
        return;
      }
      const name = raw.name;
      const period = raw.period;
      if (typeof name !== "string" || !FEATURES.has(name)) {
        issues.push(issue(`features.${index}.name`, "Select a supported feature."));
        return;
      }
      if (!strictInteger(period)) {
        issues.push(issue(`features.${name}.period`, "Enter a whole-number period."));
        return;
      }
      const [minimum, maximum] = PERIODS[name as StudyFeatureName];
      if (period < minimum || period > maximum) {
        issues.push(issue(`features.${name}.period`, `Use a period from ${minimum} to ${maximum}.`));
        return;
      }
      const key = `${name}:${period}`;
      if (featureKeys.has(key)) {
        issues.push(issue("features", "Feature and period pairs must be distinct."));
        return;
      }
      featureKeys.add(key);
      features.push({ name: name as StudyFeatureName, period });
    });
  }

  const rawHorizons = input.horizons;
  const horizons = Array.isArray(rawHorizons) ? rawHorizons : [];
  if (
    !Array.isArray(rawHorizons)
    || horizons.length < 1
    || horizons.length > 4
    || horizons.some((value) => !strictInteger(value) || value < 1 || value > 100)
    || new Set(horizons).size !== horizons.length
  ) {
    issues.push(issue("horizons", "Enter 1–4 distinct whole-number horizons from 1 to 100."));
  }

  const split_pct = input.split_pct === undefined ? 70 : input.split_pct;
  if (!strictInteger(split_pct) || split_pct < 50 || split_pct > 90) {
    issues.push(issue("split_pct", "Choose an in-sample split from 50% to 90%."));
  }

  const rangeBars = hasRange && start_time !== undefined && end_time !== undefined && INTERVALS.has(interval)
    ? Math.ceil(end_time / INTERVAL_SECONDS[interval as Interval])
      - Math.ceil(start_time / INTERVAL_SECONDS[interval as Interval])
    : 1000;
  const budget = symbols.length * rangeBars * features.length * horizons.length;
  if (budget > 3_200_000) issues.push(issue("request", "The study exceeds the calculation budget."));

  if (issues.length > 0) return { valid: false, issues };
  return {
    valid: true,
    request: {
      symbols,
      interval: interval as Interval,
      ...(start_time !== undefined && end_time !== undefined ? { start_time, end_time } : {}),
      features,
      horizons: horizons as number[],
      split_pct: split_pct as number,
    },
    issues,
  };
}
