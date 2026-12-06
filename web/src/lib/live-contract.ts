import { en } from "@/lib/i18n/messages/en";
import { tError, translator, type MessageKey, type Translate } from "@/lib/i18n/translate";
import { LIVE_BOT_CAPITAL_USDT } from "./paper-bot-contract";
import { PAPER_SYMBOLS } from "./paper-contract";
import type { LiveCredentialsUpdate, LiveOrderRequest, LiveRiskSettingsUpdate } from "./types";

// Mirrors backend/live.py LIVE_MAX_ORDER_NOTIONAL_USDT.
export const LIVE_MAX_ORDER_NOTIONAL_USDT = 20;

const QUANTITY_RE = /^[0-9]{1,10}(\.[0-9]{1,8})?$/;
const LIMIT_PRICE_RE = /^[0-9]{1,12}(\.[0-9]{1,8})?$/;
const LIMIT_RE = /^[0-9]{1,7}(\.[0-9]{1,8})?$/;
const ORDER_KEYS: ReadonlySet<string> = new Set([
  "symbol", "side", "type", "quantity", "limit_price", "client_request_id",
]);
const LIMIT_KEYS = [
  "max_order_notional_usdt", "max_position_notional_usdt",
  "max_total_exposure_usdt", "daily_loss_limit_usdt",
] as const;
const RISK_KEYS: ReadonlySet<string> = new Set([...LIMIT_KEYS, "live_enabled", "max_open_orders", "password"]);
export const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

function isRecord(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function positive(value: unknown, pattern: RegExp): value is string {
  return typeof value === "string" && pattern.test(value) && Number(value) > 0;
}

export function validateLiveOrder(input: unknown):
  | { valid: true; request: LiveOrderRequest }
  | { valid: false; error: "Invalid exchange order" } {
  const invalid = { valid: false, error: "Invalid exchange order" } as const;
  if (
    !isRecord(input) || Object.keys(input).some((key) => !ORDER_KEYS.has(key)) ||
    (input.client_request_id !== undefined &&
      (typeof input.client_request_id !== "string" || !UUID_RE.test(input.client_request_id)))
  ) return invalid;
  const { symbol, side, type, quantity, limit_price: limitPrice } = input;
  const clientRequestId = input.client_request_id as string | undefined;
  if (
    typeof symbol !== "string" || !(PAPER_SYMBOLS as readonly string[]).includes(symbol) ||
    (side !== "BUY" && side !== "SELL") || (type !== "MARKET" && type !== "LIMIT") ||
    !positive(quantity, QUANTITY_RE)
  ) return invalid;
  if (type === "MARKET") {
    if (Object.hasOwn(input, "limit_price")) return invalid;
    return { valid: true, request: {
      symbol, side, type, quantity,
      ...(clientRequestId ? { client_request_id: clientRequestId } : {}),
    } };
  }
  if (!positive(limitPrice, LIMIT_PRICE_RE)) return invalid;
  return { valid: true, request: {
    symbol, side, type, quantity, limit_price: limitPrice,
    ...(clientRequestId ? { client_request_id: clientRequestId } : {}),
  } };
}

export async function withLiveOrderRequestId<T>(
  requestKey: { current: string | null },
  request: Omit<LiveOrderRequest, "client_request_id">,
  send: (body: LiveOrderRequest) => Promise<T>,
  createId: () => string = () => crypto.randomUUID(),
): Promise<T> {
  const id = requestKey.current ?? (requestKey.current = createId());
  try {
    const result = await send({ ...request, client_request_id: id });
    requestKey.current = null;
    return result;
  } catch (error) {
    const status = typeof error === "object" && error !== null && "status" in error
      ? (error as { status?: unknown }).status : undefined;
    if (
      typeof status === "number" && status >= 400 && status < 500 && status !== 429
    ) requestKey.current = null;
    throw error;
  }
}

export function validateLiveRisk(input: unknown):
  | { valid: true; request: LiveRiskSettingsUpdate }
  | { valid: false; error: "Invalid exchange risk settings" } {
  const invalid = { valid: false, error: "Invalid exchange risk settings" } as const;
  if (!isRecord(input) || Object.keys(input).some((key) => !RISK_KEYS.has(key))) return invalid;
  const openOrders = input.max_open_orders;
  const password = input.password;
  if (
    typeof input.live_enabled !== "boolean" ||
    LIMIT_KEYS.some((key) => !positive(input[key], LIMIT_RE)) ||
    typeof openOrders !== "number" || !Number.isInteger(openOrders) || openOrders < 1 || openOrders > 50 ||
    (password !== undefined && (typeof password !== "string" || !password || password.length > 1024))
  ) return invalid;
  return {
    valid: true,
    request: {
      live_enabled: input.live_enabled,
      max_order_notional_usdt: input.max_order_notional_usdt as string,
      max_position_notional_usdt: input.max_position_notional_usdt as string,
      max_total_exposure_usdt: input.max_total_exposure_usdt as string,
      max_open_orders: openOrders,
      daily_loss_limit_usdt: input.daily_loss_limit_usdt as string,
      ...(password === undefined ? {} : { password }),
    },
  };
}

const API_KEY_RE = /^[A-Za-z0-9]{16,128}$/;

export function validateLiveCredentials(input: unknown):
  | { valid: true; request: LiveCredentialsUpdate }
  | { valid: false; error: "Invalid exchange credentials" } {
  const invalid = { valid: false, error: "Invalid exchange credentials" } as const;
  if (!isRecord(input) || Object.keys(input).some((key) => !["api_key", "api_secret", "password"].includes(key))) {
    return invalid;
  }
  const { api_key: apiKey, api_secret: apiSecret, password } = input;
  if (
    typeof apiKey !== "string" || !API_KEY_RE.test(apiKey) ||
    typeof apiSecret !== "string" || !API_KEY_RE.test(apiSecret) ||
    typeof password !== "string" || !password || password.length > 1024
  ) return invalid;
  return { valid: true, request: { api_key: apiKey, api_secret: apiSecret, password } };
}

export function validatePasswordConfirmation(input: unknown):
  | { valid: true; request: { password?: string } }
  | { valid: false; error: "Invalid password confirmation" } {
  const invalid = { valid: false, error: "Invalid password confirmation" } as const;
  if (!isRecord(input) || Object.keys(input).some((key) => key !== "password")) return invalid;
  const password = input.password;
  if (password !== undefined && (typeof password !== "string" || !password || password.length > 1024)) return invalid;
  return { valid: true, request: password === undefined ? {} : { password } };
}

export function liveMessage(
  code: string | undefined,
  fallback: string,
  t: Translate = translator("en"),
): string {
  if (!code) return fallback;
  const key = `live.err.${code}`;
  if (key !== "live.err.refused" && Object.hasOwn(en, key)) {
    return t(key as MessageKey, { max: LIVE_MAX_ORDER_NOTIONAL_USDT, total: LIVE_BOT_CAPITAL_USDT });
  }
  return /^[a-z0-9_-]+$/.test(code) ? t("live.err.refused", { code }) : tError(t, code);
}
