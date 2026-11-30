import { readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";
import { PAPER_SYMBOLS, validatePaperOrder } from "@/lib/paper-contract";

describe("manual paper order contract", () => {
  it("accepts supported market and limit orders", () => {
    expect(validatePaperOrder({
      symbol: "BTCUSDT", side: "BUY", type: "MARKET", quantity: "0.00000001",
    })).toEqual({
      valid: true,
      request: { symbol: "BTCUSDT", side: "BUY", type: "MARKET", quantity: "0.00000001" },
    });
    expect(validatePaperOrder({
      symbol: "AVAXUSDT", side: "SELL", type: "LIMIT", quantity: "1.25", limit_price: "42.50",
    }).valid).toBe(true);
    expect(PAPER_SYMBOLS).toHaveLength(10);
  });

  it("requires a positive limit price only for limit orders", () => {
    expect(validatePaperOrder({
      symbol: "BTCUSDT", side: "BUY", type: "LIMIT", quantity: "1",
    }).valid).toBe(false);
    expect(validatePaperOrder({
      symbol: "BTCUSDT", side: "BUY", type: "LIMIT", quantity: "1", limit_price: "0",
    }).valid).toBe(false);
    expect(validatePaperOrder({
      symbol: "BTCUSDT", side: "BUY", type: "MARKET", quantity: "1", limit_price: "100",
    }).valid).toBe(false);
  });

  it("rejects invalid values and unknown keys without reflecting them", () => {
    for (const body of [
      { symbol: "FAKEUSDT", side: "BUY", type: "MARKET", quantity: "1" },
      { symbol: "BTCUSDT", side: "HOLD", type: "MARKET", quantity: "1" },
      { symbol: "BTCUSDT", side: "BUY", type: "MARKET", quantity: "0" },
      { symbol: "BTCUSDT", side: "BUY", type: "MARKET", quantity: "1.123456789" },
    ]) {
      expect(validatePaperOrder(body).valid).toBe(false);
    }
    const key = `unknown_${"x".repeat(2048)}`;
    const result = validatePaperOrder({
      symbol: "BTCUSDT", side: "BUY", type: "MARKET", quantity: "1", [key]: "secret",
    });
    expect(result).toEqual({ valid: false, error: "Invalid paper order" });
    expect(JSON.stringify(result)).not.toContain(key);
    expect(JSON.stringify(result)).not.toContain("secret");
  });

  it("renders decimal quantity and limit-price patterns", () => {
    const component = readFileSync(
      path.join(__dirname, "../src/components/paper-trading-desk.tsx"),
      "utf8"
    );
    const inputPattern = (id: string) => {
      const match = component.match(new RegExp(`id="${id}"[\\s\\S]*?pattern="([^"]+)"`));
      if (!match?.[1]) throw new Error(`Missing input pattern for ${id}`);
      return new RegExp(`^(?:${match[1]})$`);
    };

    expect(inputPattern("paper-quantity").test("0.001")).toBe(true);
    expect(inputPattern("paper-quantity").test("1e3")).toBe(false);
    expect(inputPattern("paper-limit-price").test("65000.00")).toBe(true);
  });

});
