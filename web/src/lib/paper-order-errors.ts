import { tError, translator, type Translate } from "@/lib/i18n/translate";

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
    if (detail === "live_disabled") return t("orderErr.liveDisabled");
    if (detail === "exchange_mode_paper") return t("orderErr.exchangeModePaper");
    if (detail === "exchange_credentials_missing") return t("orderErr.exchangeCredentials");
    if (detail === "global_halt") return t("orderErr.globalHalt");
    if (detail === "exchange_halt") return t("orderErr.exchangeHalt");
    if (detail === "filter_lot_size") return t("orderErr.lotSize");
    if (detail === "research_not_found") return t("research.err.notFound");
    if (detail === "research_mismatch") return t("research.err.mismatch");
    if (detail === "research_required") return t("research.err.required");
    if (detail === "research_not_approved") return t("research.err.notApproved");
    if (detail === "research_too_few_folds") return t("research.err.tooFewFolds");
    if (detail === "research_too_few_trades") return t("research.err.tooFewTrades");
    if (detail === "research_no_costs") return t("research.err.noCosts");
    if (detail === "research_stale") return t("research.err.stale");
    if (detail === "research_data_gap") return t("research.err.dataGap");
    if (detail === "volatility_unavailable") return t("orderErr.volatility");
    if (typeof detail === "string" && /^(exchange|filter|sandbox|order|stream|price|risk|symbol)_[a-z0-9_-]+$/.test(detail)) {
      return t("orderErr.exchangeGate", { code: detail });
    }
    return t("orderErr.balance");
  }
  if (status === 503 && detail === "depth_unavailable") return t("orderErr.depth");
  if (status === 503) return t("orderErr.price");
  if (status === 422 && detail === "min_notional") return t("orderErr.minNotional");
  if (status === 422 && detail === "Invalid research run") return t("research.err.invalid");
  if (status === 403 && detail === "password_confirmation_required") return t("live.err.password_confirmation_required");
  if (status === 422) return t("orderErr.invalid");
  if (typeof detail === "string" && detail) return tError(t, detail);
  return t("orderErr.generic", { status });
}
