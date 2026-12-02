import { translator, type Translate } from "@/lib/i18n/translate";

export function paperOrderError(
  status: number,
  detail: unknown,
  t: Translate = translator("en"),
): string {
  if (status === 409) {
    if (detail === "risk_halted") return t("orderErr.riskHalted");
    if (detail === "risk_order_notional") return t("orderErr.riskOrderNotional");
    if (detail === "risk_daily_loss") return t("orderErr.riskDailyLoss");
    if (detail === "risk_position_limit") return t("orderErr.riskPosition");
    if (detail === "insufficient_liquidity") return t("orderErr.liquidity");
    return t("orderErr.balance");
  }
  if (status === 503 && detail === "depth_unavailable") return t("orderErr.depth");
  if (status === 503) return t("orderErr.price");
  if (status === 422 && detail === "min_notional") return t("orderErr.minNotional");
  if (status === 422) return t("orderErr.invalid");
  if (typeof detail === "string" && detail) return detail;
  return t("orderErr.generic", { status });
}
