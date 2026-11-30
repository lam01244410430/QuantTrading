import { describe, expect, it } from "vitest";
import { newestFirstTrades } from "@/lib/market-trades";

describe("market trade ordering", () => {
  it("lists trades newest first without mutating the response", () => {
    const trades = [
      { id: 71, price: "1", qty: "1", time: 100, side: "BUY" as const },
      { id: 72, price: "1", qty: "1", time: 300, side: "BUY" as const },
      { id: 73, price: "1", qty: "1", time: 200, side: "SELL" as const },
    ];

    expect(newestFirstTrades(trades).map((trade) => trade.id)).toEqual([72, 73, 71]);
    expect(trades.map((trade) => trade.id)).toEqual([71, 72, 73]);
  });
});
