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
const validComposite = {
  name: "Composite bot",
  symbol: "BTCUSDT",
  interval: "1d",
  strategy: "composite",
  order_notional_usdt: "100",
  research_run_id: "f6b4d7b1-46fc-4f83-9c38-fb5c30a4a71d",
};

describe("paper bot request contract", () => {
  it("accepts valid strategy-specific parameters", () => {
    expect(validatePaperBot(valid).valid).toBe(true);
    expect(validatePaperBot({ ...valid, strategy: "rsi_reversion", params: { period: 14, oversold: 30, overbought: 70 } }).valid).toBe(true);
  });
  it("accepts paper composite bots with a required research run and no parameter payload", () => {
    const result = validatePaperBot(validComposite);
    expect(result.valid && result.request).toMatchObject({
      strategy: "composite",
      research_run_id: validComposite.research_run_id,
      order_notional_usdt: "100",
    });
    expect(result.valid && "params" in result.request).toBe(false);
    expect(validatePaperBot({ ...validComposite, venue: "paper" }).valid).toBe(true);
  });
  it("returns the backend's exact composite request errors", () => {
    for (const [body, message] of [
      [{ ...validComposite, research_run_id: undefined }, "composite: research run is required"],
      [{ ...validComposite, params: {} }, "composite: parameters come from the research run"],
      [{ ...validComposite, risk_pct: "1" }, "composite: risk_pct is not supported"],
      [{ ...validComposite, venue: "exchange" }, "composite: paper bots only"],
      [{ ...validComposite, venue: "live" }, "composite: paper bots only"],
    ] as const) {
      expect(validatePaperBot(body)).toEqual({ valid: false, error: message });
    }
  });
  it("accepts one-minute bots", () => {
    const oneMinute = validatePaperBot({ ...valid, interval: "1m" });
    expect(oneMinute.valid && oneMinute.request.interval).toBe("1m");
  });
  it("defaults only absent parameters and rejects null or non-integer values", () => {
    const { params: _params, ...withoutParams } = valid;
    const defaults = validatePaperBot(withoutParams);
    expect(defaults.valid && defaults.request.params).toEqual({ fast: 7, slow: 25 });
    for (const body of [
      { ...valid, params: null },
      { ...valid, params: { fast: null, slow: 25 } },
      { ...valid, params: { fast: 7.5, slow: 25 } },
      { ...valid, params: { fast: undefined, slow: 25 } },
    ]) expect(validatePaperBot(body).valid).toBe(false);
  });
  it("sends the exchange venue only when asked and rejects unknown venues", () => {
    const paper = validatePaperBot({ ...valid, venue: "paper" });
    expect(paper.valid && "venue" in paper.request).toBe(false);
    const sandbox = validatePaperBot({ ...valid, venue: "exchange" });
    expect(sandbox.valid && sandbox.request.venue).toBe("exchange");
    expect(validatePaperBot({ ...valid, venue: "live" }).valid).toBe(false);
    expect(validatePaperBot({ ...valid, venue: "other" }).valid).toBe(false);
  });
  it("accepts fixed-size live bots for every strategy and rejects other sizes or risk_pct", () => {
    const strategies = [
      { ...valid, strategy: "sma_cross", params: { fast: 7, slow: 25 } },
      { ...valid, strategy: "rsi_reversion", params: { period: 14, oversold: 30, overbought: 70 } },
      { ...valid, strategy: "ma_deviation", params: { period: 25, entry_pct: 5, exit_pct: 0, stop_pct: 10 } },
      { ...valid, strategy: "breakout", params: { period: 20, exit_period: 10 } },
      { ...valid, strategy: "momentum", params: { period: 20, entry_pct: 5, exit_pct: 2 } },
      { ...valid, strategy: "consensus", params: {} },
    ];
    for (const strategy of strategies) {
      const live = validatePaperBot({
        ...strategy, order_notional_usdt: "10", venue: "live", password: "pw",
      });
      expect(live.valid && live.request).toMatchObject({ venue: "live", password: "pw" });
      expect(validatePaperBot({ ...strategy, order_notional_usdt: "20", venue: "live", password: "pw" }).valid)
        .toBe(false);
    }
    expect(validatePaperBot({ ...valid, order_notional_usdt: "10.5", venue: "live", password: "pw" }).valid)
      .toBe(false);
    expect(validatePaperBot({
      ...valid, order_notional_usdt: "10", venue: "live", password: "pw", risk_pct: "1",
    }).valid).toBe(false);
    expect(validatePaperBot({
      ...valid, order_notional_usdt: "10", venue: "live", password: "",
    }).valid).toBe(false);
  });
  it("requires a minimum bot order size of 10 USDT", () => {
    expect(validatePaperBot({ ...valid, order_notional_usdt: "10" }).valid).toBe(true);
    expect(validatePaperBot({ ...valid, order_notional_usdt: "9" }).valid).toBe(false);
  });
  it("rejects invalid strategy, intervals, params, amount, and unknown fields", () => {
    for (const body of [
      { ...valid, strategy: "other" },
      { ...valid, interval: "5m" },
      { ...valid, params: { fast: 25, slow: 25 } },
      { ...valid, order_notional_usdt: "4" },
      { ...valid, unexpected: true },
    ]) expect(validatePaperBot(body).valid).toBe(false);
  });
});
