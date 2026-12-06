// Mirrors BreakoutParams and MomentumParams in backend/schemas.py; the backend decides bot and backtest orders.
import type { MessageKey } from "./i18n/translate";

type Field = { name: string; label: MessageKey; fallback: number; min: number; max: number };

export const TREND_STRATEGIES: Record<string, Field[]> = {
  breakout: [
    { name: "period", label: "common.breakoutPeriod", fallback: 20, min: 2, max: 200 },
    { name: "exit_period", label: "common.breakoutExitPeriod", fallback: 10, min: 1, max: 200 },
  ],
  momentum: [
    { name: "period", label: "common.momentumPeriod", fallback: 20, min: 1, max: 200 },
    { name: "entry_pct", label: "common.momentumEntryPct", fallback: 5, min: 1, max: 100 },
    { name: "exit_pct", label: "common.momentumExitPct", fallback: 0, min: 0, max: 50 },
  ],
};

export function isTrendStrategy(strategy: unknown): strategy is "breakout" | "momentum" {
  return typeof strategy === "string" && Object.hasOwn(TREND_STRATEGIES, strategy);
}

export function trendDefaults(strategy: string): Record<string, number> {
  return Object.fromEntries(TREND_STRATEGIES[strategy].map((field) => [field.name, field.fallback]));
}

/** Exactly the strategy's fields, each a whole number in range. */
export function validTrend(strategy: string, params: Record<string, unknown>): params is Record<string, number> {
  const fields = TREND_STRATEGIES[strategy];
  if (Object.keys(params).length !== fields.length) return false;
  for (const field of fields) {
    const value = params[field.name];
    if (typeof value !== "number" || !Number.isInteger(value) || value < field.min || value > field.max) return false;
  }
  return strategy !== "breakout" || (params.exit_period as number) <= (params.period as number);
}
