export type PaperRiskSettingsValues = {
  max_order_notional_usdt: string;
  max_position_pct: string;
  daily_loss_limit_usdt: string;
  max_hedge_margin_pct: string;
};

export function paperRiskSettingsFromServer(
  current: PaperRiskSettingsValues,
  server: PaperRiskSettingsValues,
  dirty: boolean,
): PaperRiskSettingsValues {
  return dirty ? current : server;
}
