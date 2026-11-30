import { describe, expect, it } from "vitest";
import { validatePaperBot } from "@/lib/paper-bot-contract";

const valid = {
  name: "BTC bot",
  symbol: "BTCUSDT",
  interval: "15m",
  strategy: "sma_cross",
  params: { fast: 7, slow: 25 },
  order_notional_usdt: "100",
};

describe("paper bot request contract", () => {
  it("accepts valid strategy-specific parameters", () => {
    expect(validatePaperBot(valid).valid).toBe(true);
    expect(validatePaperBot({ ...valid, strategy: "rsi_reversion", params: { period: 14, oversold: 30, overbought: 70 } }).valid).toBe(true);
  });
  it("rejects invalid strategy, intervals, params, amount, and unknown fields", () => {
    for (const body of [
      { ...valid, strategy: "other" },
      { ...valid, interval: "1m" },
      { ...valid, params: { fast: 25, slow: 25 } },
      { ...valid, order_notional_usdt: "4" },
      { ...valid, unexpected: true },
    ]) expect(validatePaperBot(body).valid).toBe(false);
  });
});
