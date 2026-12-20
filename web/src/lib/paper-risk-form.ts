export type PaperRiskSettingsValues = {
  max_order_notional_usdt: string;
  max_position_pct: string;
  daily_loss_limit_usdt: string;
  max_hedge_margin_pct: string;
};

export type PaperRiskSettingsDirty = Partial<Record<keyof PaperRiskSettingsValues, boolean>>;

export function paperRiskSettingsFromServer(
  current: PaperRiskSettingsValues,
  server: PaperRiskSettingsValues,
  dirty: PaperRiskSettingsDirty,
): PaperRiskSettingsValues {
  return {
    max_order_notional_usdt: dirty.max_order_notional_usdt ? current.max_order_notional_usdt : server.max_order_notional_usdt,
    max_position_pct: dirty.max_position_pct ? current.max_position_pct : server.max_position_pct,
    daily_loss_limit_usdt: dirty.daily_loss_limit_usdt ? current.daily_loss_limit_usdt : server.daily_loss_limit_usdt,
    max_hedge_margin_pct: dirty.max_hedge_margin_pct ? current.max_hedge_margin_pct : server.max_hedge_margin_pct,
  };
}
