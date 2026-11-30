import { describe, expect, it } from "vitest";
import { quantityFromBalancePercentage } from "@/lib/order-quantity";

describe("balance percentage order quantities", () => {
  it("floors Buy quantities rather than rounding above the available balance", () => {
    const balance = "0.1235802463896";
    const rounded = (Number(balance) / 1.001).toFixed(8);
    const quantity = quantityFromBalancePercentage("BUY", balance, "1", 100);

    expect(rounded).toBe("0.12345679");
    expect(quantity).toBe("0.12345678");
    expect(Number(quantity) * 1.001).toBeLessThanOrEqual(Number(balance));
  });

  it("returns the exact available balance for a 100% Sell", () => {
    expect(quantityFromBalancePercentage("SELL", "0.29", "", 100)).toBe("0.29");
    expect(quantityFromBalancePercentage("SELL", "0.29000000", "", 100)).toBe("0.29");
  });

  it("keeps a partial Sell from losing quantity to floating-point dust", () => {
    expect(quantityFromBalancePercentage("SELL", "0.58", "", 50)).toBe("0.29");
  });

  it("floors partial Sell quantities to eight decimal places", () => {
    expect(quantityFromBalancePercentage("SELL", "1.975308658", "", 50)).toBe("0.98765432");
  });
});
