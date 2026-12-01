export function paperOrderError(status: number, detail: unknown): string {
  if (status === 409) {
    if (detail === "risk_halted") return "Trading is halted. Resume trading before placing orders.";
    if (detail === "risk_order_notional") return "Order exceeds your maximum order notional.";
    if (detail === "risk_daily_loss") return "Daily loss limit reached. New Buy orders are paused.";
    if (detail === "risk_position_limit") return "Order would exceed your maximum position size.";
    if (detail === "insufficient_liquidity") return "Order book depth is too thin for this market order. Reduce the amount or use a limit order.";
    return "Insufficient available balance.";
  }
  if (status === 503 && detail === "depth_unavailable") return "503 — Order book unavailable. Try again in a moment.";
  if (status === 503) return "503 — Price unavailable. Wait for a recent Binance candle.";
  if (status === 422 && detail === "min_notional") return "422 — Order notional must be at least 5 USDT.";
  if (status === 422) return "422 — Check the symbol, quantity, and order fields.";
  if (typeof detail === "string" && detail) return detail;
  return `Request failed (${status}).`;
}
