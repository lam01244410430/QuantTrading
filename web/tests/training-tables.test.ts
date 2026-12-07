import { describe, expect, it } from "vitest";
import { formatTickPrice, orderPositions, priceProgress, type Position } from "@/app/training/training-tables";

describe("training positions", () => {
  it("rounds to the tick increment, not only the number of digits", () => {
    expect(formatTickPrice("82.05477621", "0.01000000")).toBe("82,05");
    expect(formatTickPrice("1.13", "0.25")).toBe("1,25");
    expect(formatTickPrice(null, "0.01")).toBe("—");
  });

  it("sorts PnL numerically with unavailable marks last", () => {
    const position = (symbol: string, unrealized_pnl: string | null): Position => ({
      id: symbol, symbol, setup: "breakout", state: "open", tick_size: null,
      mark_at: null, current_price: null, unrealized_pnl, unrealized_pct: null, details: {},
    });
    const rows = [position("A", null), position("B", "-2"), position("C", "10"), position("D", "2")];
    expect(orderPositions(rows, 5, true).map(({ symbol }) => symbol)).toEqual(["C", "D", "B", "A"]);
  });

  it("bounds price progress and hides it for missing or invalid ranges", () => {
    expect(priceProgress("12", "10", "14")).toBe(50);
    expect(priceProgress("9", "10", "14")).toBe(0);
    expect(priceProgress("15", "10", "14")).toBe(100);
    expect(priceProgress(null, "10", "14")).toBeNull();
    expect(priceProgress("10", "10", "10")).toBeNull();
  });
});
