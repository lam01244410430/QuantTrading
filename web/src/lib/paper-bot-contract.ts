import type { PaperBotInterval, PaperBotRequest, PaperBotStrategy } from "./types";

const SYMBOLS = new Set(["BTCUSDT", "ETHUSDT", "BNBUSDT", "SOLUSDT", "XRPUSDT", "DOGEUSDT", "ADAUSDT", "TRXUSDT", "LINKUSDT", "AVAXUSDT"]);
const INTERVALS = new Set(["15m", "1h", "4h", "1d"]);

export function validatePaperBot(input: unknown): { valid: true; request: PaperBotRequest } | { valid: false; error: string } {
  if (!input || typeof input !== "object" || Array.isArray(input)) return { valid: false, error: "Invalid bot request" };
  const body = input as Record<string, unknown>;
  if (Object.keys(body).some((key) => !["name", "symbol", "interval", "strategy", "params", "order_notional_usdt"].includes(key))) {
    return { valid: false, error: "Unknown bot field" };
  }
  if (typeof body.name !== "string" || body.name.length < 1 || body.name.length > 64 || /[\u0000-\u001f\u007f-\u009f]/.test(body.name) || !body.name.trim()) {
    return { valid: false, error: "Invalid bot name" };
  }
  if (typeof body.symbol !== "string" || !SYMBOLS.has(body.symbol) || typeof body.interval !== "string" || !INTERVALS.has(body.interval)) {
    return { valid: false, error: "Invalid bot market" };
  }
  if (body.strategy !== "sma_cross" && body.strategy !== "rsi_reversion") return { valid: false, error: "Invalid strategy" };
  const params = body.params && typeof body.params === "object" && !Array.isArray(body.params)
    ? body.params as Record<string, unknown> : {};
  let normalized: Record<string, number>;
  if (body.strategy === "sma_cross") {
    if (Object.keys(params).some((key) => !["fast", "slow"].includes(key))) return { valid: false, error: "Invalid strategy parameters" };
    const fast = params.fast ?? 7; const slow = params.slow ?? 25;
    if (!Number.isInteger(fast) || Number(fast) < 2 || Number(fast) > 200 || !Number.isInteger(slow) || Number(slow) < 3 || Number(slow) > 400 || Number(fast) >= Number(slow)) {
      return { valid: false, error: "Invalid strategy parameters" };
    }
    normalized = { fast: Number(fast), slow: Number(slow) };
  } else {
    if (Object.keys(params).some((key) => !["period", "oversold", "overbought"].includes(key))) return { valid: false, error: "Invalid strategy parameters" };
    const period = params.period ?? 14; const oversold = params.oversold ?? 30; const overbought = params.overbought ?? 70;
    if (!Number.isInteger(period) || Number(period) < 2 || Number(period) > 100 || !Number.isInteger(oversold) || Number(oversold) < 1 || Number(oversold) > 49 || !Number.isInteger(overbought) || Number(overbought) < 51 || Number(overbought) > 99) {
      return { valid: false, error: "Invalid strategy parameters" };
    }
    normalized = { period: Number(period), oversold: Number(oversold), overbought: Number(overbought) };
  }
  const amount = body.order_notional_usdt;
  if (typeof amount !== "string" || !/^[0-9]{1,10}(\.[0-9]{1,8})?$/.test(amount) || Number(amount) < 5 || Number(amount) > 1_000_000) {
    return { valid: false, error: "Invalid order size" };
  }
  return { valid: true, request: {
    name: body.name, symbol: body.symbol, interval: body.interval as PaperBotInterval,
    strategy: body.strategy as PaperBotStrategy, params: normalized, order_notional_usdt: amount,
  } };
}
