export type PaperRiskSettingsValues = {
  max_order_notional_usdt: string;
  max_position_pct: string;
  daily_loss_limit_usdt: string;
};

export function paperRiskSettingsFromServer(
  current: PaperRiskSettingsValues,
  server: PaperRiskSettingsValues,
  dirty: boolean,
): PaperRiskSettingsValues {
  return dirty ? current : server;
}
