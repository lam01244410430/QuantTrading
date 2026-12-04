import { describe, expect, it } from "vitest";
import { validRiskPct } from "@/lib/contract";
import { validatePaperBot } from "@/lib/paper-bot-contract";

const bot = { name: "a", symbol: "BTCUSDT", interval: "1h", strategy: "sma_cross", order_notional_usdt: "100" };

describe("volatility sizing", () => {
  it.each([["1", true], ["0.25", true], ["100", true], ["0", false], ["100.01", false], ["1.234", false], [1, false]])(
    "risk_pct %s valid: %s", (value, valid) => expect(validRiskPct(value)).toBe(valid),
  );

  it("passes risk_pct through for a bot and refuses it for consensus", () => {
    const sized = validatePaperBot({ ...bot, risk_pct: "1.5" });
    expect(sized.valid && sized.request.risk_pct).toBe("1.5");
    const plain = validatePaperBot(bot);
    expect(plain.valid && "risk_pct" in plain.request).toBe(false);
    expect(validatePaperBot({ ...bot, strategy: "consensus", risk_pct: "1" }).valid).toBe(false);
    expect(validatePaperBot({ ...bot, risk_pct: "0" }).valid).toBe(false);
  });

  it("passes a research run through for a bot and refuses it for consensus", () => {
    const run = "0b0c5a4e-5f1d-4c63-9c0e-0d6a3b1f2a77";
    const linked = validatePaperBot({ ...bot, research_run_id: run });
    expect(linked.valid && linked.request.research_run_id).toBe(run);
    expect(validatePaperBot({ ...bot, research_run_id: "latest" }).valid).toBe(false);
    expect(validatePaperBot({ ...bot, strategy: "consensus", research_run_id: run }).valid).toBe(false);
  });
});
