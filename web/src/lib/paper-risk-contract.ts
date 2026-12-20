import type { PaperRiskSettingsUpdate } from "./types";

const DECIMAL_RE = /^[0-9]{1,10}(\.[0-9]{1,8})?$/;
const KEYS = new Set([
  "max_order_notional_usdt",
  "max_position_pct",
  "daily_loss_limit_usdt",
  "max_hedge_margin_pct",
]);

export function validatePaperRisk(input: unknown):
  | { valid: true; request: PaperRiskSettingsUpdate }
  | { valid: false; error: "Invalid paper risk settings" } {
  if (!input || typeof input !== "object" || Array.isArray(input)) {
    return { valid: false, error: "Invalid paper risk settings" };
  }
  const value = input as Record<string, unknown>;
  const entries = Object.entries(value);
  if (entries.length !== 4 || entries.some(([key]) => !KEYS.has(key))) {
    return { valid: false, error: "Invalid paper risk settings" };
  }
  for (const key of KEYS) {
    const raw = value[key];
    const limit = key === "max_position_pct" || key === "max_hedge_margin_pct" ? 100 : 1_000_000;
    if (typeof raw !== "string" || !DECIMAL_RE.test(raw) ||
      !Number.isFinite(Number(raw)) || Number(raw) <= 0 || Number(raw) > limit) {
      return { valid: false, error: "Invalid paper risk settings" };
    }
  }
  return {
    valid: true,
    request: {
      max_order_notional_usdt: value.max_order_notional_usdt as string,
      max_position_pct: value.max_position_pct as string,
      daily_loss_limit_usdt: value.daily_loss_limit_usdt as string,
      max_hedge_margin_pct: value.max_hedge_margin_pct as string,
    },
  };
}
