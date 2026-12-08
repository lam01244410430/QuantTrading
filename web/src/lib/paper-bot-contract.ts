import { validRiskPct } from "./contract";
import { CONSENSUS_DEFAULTS, validConsensus } from "./consensus";
import { MA_DEVIATION_DEFAULTS, validMaDeviation } from "./ma-deviation";
import { isTrendStrategy, trendDefaults, validTrend } from "./trend-strategies";
import type { PaperBotInterval, PaperBotRequest, PaperBotStrategy } from "./types";

const SYMBOLS = new Set(["BTCUSDT", "ETHUSDT", "BNBUSDT", "SOLUSDT", "XRPUSDT", "DOGEUSDT", "ADAUSDT", "TRXUSDT", "LINKUSDT", "AVAXUSDT"]);
const INTERVALS = new Set(["1m", "15m", "1h", "4h", "1d"]);

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

export const LIVE_BOT_ENTRY_NOTIONAL_USDT = 10;
export const LIVE_BOT_CAPITAL_USDT = 50;

export function validatePaperBot(input: unknown): { valid: true; request: PaperBotRequest } | { valid: false; error: string } {
  if (!input || typeof input !== "object" || Array.isArray(input)) return { valid: false, error: "Invalid bot request" };
  const body = input as Record<string, unknown>;
  if (Object.keys(body).some((key) => !["name", "symbol", "interval", "strategy", "params", "order_notional_usdt", "venue", "risk_pct", "research_run_id", "password"].includes(key))) {
    return { valid: false, error: "Unknown bot field" };
  }
  if (typeof body.name !== "string" || body.name.length < 1 || body.name.length > 64 || /[\u0000-\u001f\u007f-\u009f]/.test(body.name) || !body.name.trim()) {
    return { valid: false, error: "Invalid bot name" };
  }
  if (typeof body.symbol !== "string" || !SYMBOLS.has(body.symbol) || typeof body.interval !== "string" || !INTERVALS.has(body.interval)) {
    return { valid: false, error: "Invalid bot market" };
  }
  if (body.strategy !== "sma_cross" && body.strategy !== "rsi_reversion" && body.strategy !== "ma_deviation" && body.strategy !== "consensus" && body.strategy !== "composite" && !isTrendStrategy(body.strategy)) return { valid: false, error: "Invalid strategy" };
  const compositeBot = body.strategy === "composite";
  if (compositeBot) {
    if (Object.prototype.hasOwnProperty.call(body, "params")) {
      return { valid: false, error: "composite: parameters come from the research run" };
    }
    if (Object.prototype.hasOwnProperty.call(body, "risk_pct")) {
      return { valid: false, error: "composite: risk_pct is not supported" };
    }
    if (body.venue !== undefined && body.venue !== "paper") {
      return { valid: false, error: "composite: paper bots only" };
    }
    if (body.research_run_id === undefined || body.research_run_id === null) {
      return { valid: false, error: "composite: research run is required" };
    }
  }
  if (body.params !== undefined && (
    body.params === null || typeof body.params !== "object" || Array.isArray(body.params)
  )) return { valid: false, error: "Invalid strategy parameters" };
  const params = body.params === undefined ? {} : body.params as Record<string, unknown>;
  const parameter = (key: string, defaultValue: number) =>
    Object.prototype.hasOwnProperty.call(params, key) ? params[key] : defaultValue;
  let normalized: Record<string, number> = {};
  if (compositeBot) {
    if (typeof body.research_run_id !== "string" || !UUID_RE.test(body.research_run_id)) {
      return { valid: false, error: "Invalid research run" };
    }
  } else if (body.strategy === "sma_cross") {
    if (Object.keys(params).some((key) => !["fast", "slow"].includes(key))) return { valid: false, error: "Invalid strategy parameters" };
    const fast = parameter("fast", 7); const slow = parameter("slow", 25);
    if (!Number.isInteger(fast) || Number(fast) < 2 || Number(fast) > 200 || !Number.isInteger(slow) || Number(slow) < 3 || Number(slow) > 400 || Number(fast) >= Number(slow)) {
      return { valid: false, error: "Invalid strategy parameters" };
    }
    normalized = { fast: Number(fast), slow: Number(slow) };
  } else if (body.strategy === "consensus") {
    const merged: Record<string, unknown> = { ...CONSENSUS_DEFAULTS, ...params };
    if (!validConsensus(merged)) return { valid: false, error: "Invalid strategy parameters" };
    normalized = { ...merged };
  } else if (isTrendStrategy(body.strategy)) {
    const merged: Record<string, unknown> = { ...trendDefaults(body.strategy), ...params };
    if (!validTrend(body.strategy, merged)) return { valid: false, error: "Invalid strategy parameters" };
    normalized = { ...merged };
  } else if (body.strategy === "ma_deviation") {
    const merged: Record<string, unknown> = { ...MA_DEVIATION_DEFAULTS, ...params };
    if (Object.keys(merged).length !== 4 || !validMaDeviation(merged)) return { valid: false, error: "Invalid strategy parameters" };
    normalized = { period: merged.period, entry_pct: merged.entry_pct, exit_pct: merged.exit_pct, stop_pct: merged.stop_pct };
  } else {
    if (Object.keys(params).some((key) => !["period", "oversold", "overbought"].includes(key))) return { valid: false, error: "Invalid strategy parameters" };
    const period = parameter("period", 14); const oversold = parameter("oversold", 30); const overbought = parameter("overbought", 70);
    if (!Number.isInteger(period) || Number(period) < 2 || Number(period) > 100 || !Number.isInteger(oversold) || Number(oversold) < 1 || Number(oversold) > 49 || !Number.isInteger(overbought) || Number(overbought) < 51 || Number(overbought) > 99) {
      return { valid: false, error: "Invalid strategy parameters" };
    }
    normalized = { period: Number(period), oversold: Number(oversold), overbought: Number(overbought) };
  }
  const amount = body.order_notional_usdt;
  if (typeof amount !== "string" || !/^[0-9]{1,10}(\.[0-9]{1,8})?$/.test(amount) || Number(amount) < 10 || Number(amount) > 1_000_000) {
    return { valid: false, error: "Invalid order size" };
  }
  if (body.venue !== undefined && body.venue !== "paper" && body.venue !== "exchange" && body.venue !== "live") {
    return { valid: false, error: "Invalid venue" };
  }
  const password = body.password;
  if (
    (password !== undefined && (typeof password !== "string" || !password || password.length > 1024)) ||
    (body.venue === "live" && typeof password !== "string")
  ) return { valid: false, error: "Invalid password confirmation" };
  // Real-money bots use the fixed entry size; research approval determines strategy eligibility (ADR 017).
  if (body.venue === "live" && Number(amount) !== LIVE_BOT_ENTRY_NOTIONAL_USDT) {
    return { valid: false, error: "Invalid venue" };
  }
  if (body.risk_pct !== undefined && (
    !validRiskPct(body.risk_pct) || body.strategy === "consensus" || body.venue === "live"
  )) {
    return { valid: false, error: "Invalid volatility sizing" };
  }
  if (body.research_run_id !== undefined && (
    typeof body.research_run_id !== "string" || !UUID_RE.test(body.research_run_id) || body.strategy === "consensus"
  )) {
    return { valid: false, error: "Invalid research run" };
  }
  return { valid: true, request: {
    name: body.name, symbol: body.symbol, interval: body.interval as PaperBotInterval,
    strategy: body.strategy as PaperBotStrategy,
    ...(!compositeBot ? { params: normalized } : {}),
    order_notional_usdt: amount,
    ...(body.venue === "exchange" || body.venue === "live" ? { venue: body.venue } : {}),
    ...(body.risk_pct !== undefined ? { risk_pct: body.risk_pct } : {}),
    ...(body.research_run_id !== undefined ? { research_run_id: body.research_run_id } : {}),
    ...(password === undefined ? {} : { password: password as string }),
  } };
}
