import type { PaperOrderRequest, PaperOrderType, PaperSide } from "./types";

export const PAPER_SYMBOLS = [
  "BTCUSDT",
  "ETHUSDT",
  "BNBUSDT",
  "SOLUSDT",
  "XRPUSDT",
  "DOGEUSDT",
  "ADAUSDT",
  "TRXUSDT",
  "LINKUSDT",
  "AVAXUSDT",
] as const;

const QUANTITY_RE = /^[0-9]{1,10}(\.[0-9]{1,8})?$/;
const LIMIT_PRICE_RE = /^[0-9]{1,12}(\.[0-9]{1,8})?$/;
const STOP_PRICE_RE = /^[0-9]{1,10}(\.[0-9]{1,8})?$/;
const ALLOWED_KEYS: ReadonlySet<string> = new Set([
  "symbol", "side", "type", "quantity", "limit_price", "stop_price",
]);

export type PaperOrderValidation =
  | { valid: true; request: PaperOrderRequest }
  | { valid: false; error: "Invalid paper order" };

function isRecord(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

export function validatePaperOrder(input: unknown): PaperOrderValidation {
  if (!isRecord(input) || Object.keys(input).some((key) => !ALLOWED_KEYS.has(key))) {
    return { valid: false, error: "Invalid paper order" };
  }

  const symbol = input.symbol;
  const side = input.side;
  const type = input.type;
  const quantity = input.quantity;
  const hasLimitPrice = Object.hasOwn(input, "limit_price");
  const hasStopPrice = Object.hasOwn(input, "stop_price");

  if (
    typeof symbol !== "string" ||
    !PAPER_SYMBOLS.some((allowed) => allowed === symbol) ||
    (side !== "BUY" && side !== "SELL") ||
    (type !== "MARKET" && type !== "LIMIT" && type !== "STOP_LIMIT") ||
    typeof quantity !== "string" ||
    !QUANTITY_RE.test(quantity) ||
    Number(quantity) <= 0
  ) {
    return { valid: false, error: "Invalid paper order" };
  }

  if (type === "LIMIT" || type === "STOP_LIMIT") {
    const limitPrice = input.limit_price;
    if (
      !hasLimitPrice ||
      typeof limitPrice !== "string" ||
      !LIMIT_PRICE_RE.test(limitPrice) ||
      Number(limitPrice) <= 0
    ) {
      return { valid: false, error: "Invalid paper order" };
    }
    if (type === "STOP_LIMIT") {
      const stopPrice = input.stop_price;
      if (
        typeof stopPrice !== "string" ||
        !STOP_PRICE_RE.test(stopPrice) ||
        Number(stopPrice) <= 0
      ) {
        return { valid: false, error: "Invalid paper order" };
      }
      return {
        valid: true,
        request: { symbol, side: side as PaperSide, type, quantity, limit_price: limitPrice, stop_price: stopPrice },
      };
    }
    if (hasStopPrice) return { valid: false, error: "Invalid paper order" };
    return { valid: true, request: { symbol, side: side as PaperSide, type, quantity, limit_price: limitPrice } };
  }

  if (hasLimitPrice || hasStopPrice) {
    return { valid: false, error: "Invalid paper order" };
  }

  return {
    valid: true,
    request: {
      symbol,
      side: side as PaperSide,
      type: type as PaperOrderType,
      quantity,
    },
  };
}
