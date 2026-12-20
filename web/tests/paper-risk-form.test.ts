import { describe, expect, it } from "vitest";
import { paperRiskSettingsFromServer, type PaperRiskSettingsValues } from "@/lib/paper-risk-form";

const current: PaperRiskSettingsValues = {
  max_order_notional_usdt: "6000",
  max_position_pct: "45",
  daily_loss_limit_usdt: "400",
  max_hedge_margin_pct: "30",
};

const server: PaperRiskSettingsValues = {
  max_order_notional_usdt: "5000",
  max_position_pct: "50",
  daily_loss_limit_usdt: "500",
  max_hedge_margin_pct: "25",
};

describe("paper risk form polling", () => {
  it("preserves only edited values while dirty", () => {
    expect(paperRiskSettingsFromServer(current, server, { max_order_notional_usdt: true })).toEqual({
      ...server,
      max_order_notional_usdt: current.max_order_notional_usdt,
    });
  });

  it("loads server values when the form is clean", () => {
    expect(paperRiskSettingsFromServer(current, server, {})).toEqual(server);
  });

  it("does not reset an unedited hedge cap after another field is edited", () => {
    expect(paperRiskSettingsFromServer(current, server, { daily_loss_limit_usdt: true }).max_hedge_margin_pct).toBe("25");
  });
});
