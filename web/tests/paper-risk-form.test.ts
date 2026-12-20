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
  it("preserves unsaved values while dirty", () => {
    expect(paperRiskSettingsFromServer(current, server, true)).toBe(current);
  });

  it("loads server values when the form is clean", () => {
    expect(paperRiskSettingsFromServer(current, server, false)).toBe(server);
  });
});
