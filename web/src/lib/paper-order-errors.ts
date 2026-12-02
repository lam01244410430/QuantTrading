export function paperOrderError(status: number, detail: unknown): string {
  if (status === 409) {
    if (detail === "risk_halted") return "Trading is halted. Resume trading before placing orders.";
    if (detail === "risk_order_notional") return "Order exceeds your maximum order notional.";
    if (detail === "risk_daily_loss") return "Daily loss limit reached. New Buy orders are paused.";
    if (detail === "risk_position_limit") return "Order would exceed your maximum position size.";
    if (detail === "insufficient_liquidity") return "Order book depth is too thin for this market order. Reduce the amount or use a limit order.";
    if (detail === "live_disabled") return "Exchange orders are disabled for this account. Enable them in the exchange risk settings.";
    if (detail === "exchange_mode_paper") return "Exchange orders are off: the backend runs in paper mode.";
    if (detail === "exchange_credentials_missing") return "Exchange API credentials are not configured.";
    if (detail === "global_halt") return "All trading is halted by the global kill switch.";
    if (detail === "exchange_halt") return "Exchange orders are halted after repeated exchange failures.";
    if (detail === "filter_lot_size") return "Order size is below the exchange's minimum quantity.";
    if (typeof detail === "string" && /^(exchange|filter|sandbox|order|stream|price|risk|max)_[a-z0-9_-]+$/.test(detail)) {
      return `Refused by the exchange risk gate: ${detail}`;
    }
    return "Insufficient available balance.";
  }
  if (status === 503 && detail === "depth_unavailable") return "503 — Order book unavailable. Try again in a moment.";
  if (status === 503) return "503 — Price unavailable. Wait for a recent Binance candle.";
  if (status === 422 && detail === "min_notional") return "422 — Order notional must be at least 5 USDT.";
  if (status === 422) return "422 — Check the symbol, quantity, and order fields.";
  if (typeof detail === "string" && detail) return detail;
  return `Request failed (${status}).`;
}
