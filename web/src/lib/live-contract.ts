import { PAPER_SYMBOLS } from "./paper-contract";
import type { LiveCredentialsUpdate, LiveOrderRequest, LiveRiskSettingsUpdate } from "./types";

// Mirrors backend/live.py LIVE_MAX_ORDER_NOTIONAL_USDT.
export const LIVE_MAX_ORDER_NOTIONAL_USDT = 20;

const QUANTITY_RE = /^[0-9]{1,10}(\.[0-9]{1,8})?$/;
const LIMIT_PRICE_RE = /^[0-9]{1,12}(\.[0-9]{1,8})?$/;
const LIMIT_RE = /^[0-9]{1,7}(\.[0-9]{1,8})?$/;
const ORDER_KEYS: ReadonlySet<string> = new Set(["symbol", "side", "type", "quantity", "limit_price"]);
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
  if (!isRecord(input) || Object.keys(input).some((key) => !ORDER_KEYS.has(key))) return invalid;
  const { symbol, side, type, quantity, limit_price: limitPrice } = input;
  if (
    typeof symbol !== "string" || !(PAPER_SYMBOLS as readonly string[]).includes(symbol) ||
    (side !== "BUY" && side !== "SELL") || (type !== "MARKET" && type !== "LIMIT") ||
    !positive(quantity, QUANTITY_RE)
  ) return invalid;
  if (type === "MARKET") {
    if (Object.hasOwn(input, "limit_price")) return invalid;
    return { valid: true, request: { symbol, side, type, quantity } };
  }
  if (!positive(limitPrice, LIMIT_PRICE_RE)) return invalid;
  return { valid: true, request: { symbol, side, type, quantity, limit_price: limitPrice } };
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

const MESSAGES: Record<string, string> = {
  live_order_cap: `A real-money order may be worth at most ${LIVE_MAX_ORDER_NOTIONAL_USDT} USDT.`,
  live_bots_disabled: "Bots cannot place real-money orders.",
  exchange_mode_paper: "Exchange orders are off: the backend runs in paper mode.",
  exchange_credentials_missing: "Exchange API credentials are not configured.",
  exchange_unavailable: "The exchange did not answer. Check the order list before retrying.",
  exchange_rejected: "The exchange rejected the order.",
  global_halt: "All trading is halted by the global kill switch.",
  exchange_halt: "Exchange orders are halted after repeated exchange failures.",
  sandbox_switch_pending: "A sandbox switch is pending; exchange orders are blocked until it completes.",
  live_disabled: "Exchange orders are disabled for this account. Enable them in the risk settings.",
  risk_halted: "Exchange orders are halted for this account.",
  order_rate_limited: "Too many order requests. Try again shortly.",
  order_not_open: "The order is no longer open.",
  password_confirmation_required: "Enter the correct account password to confirm.",
  credentials_rejected: "The sandbox refused this API key. Check that it belongs to the sandbox shown above.",
  credentials_storage_disabled: "Storing API keys is not set up on this server.",
  open_orders_exist: "Cancel your open exchange orders before changing the API key.",
  exchange_bots_active: "Stop your exchange bots and wait until they hold no position before changing the API key.",
  credentials_changed: "Your API key changed while the order was being placed. Try again.",
  open_reconciliation_breaks: "Resolve the open reconciliation breaks before resuming.",
  stream_gap: "Market data for this symbol has a gap; orders are blocked until it is repaired.",
};

export function liveMessage(code: string | undefined, fallback: string): string {
  if (!code) return fallback;
  return MESSAGES[code] ?? (/^[a-z0-9_-]+$/.test(code) ? `Refused: ${code}` : code);
}
