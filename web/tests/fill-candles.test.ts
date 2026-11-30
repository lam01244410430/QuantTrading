import { describe, expect, it } from "vitest";
import type { PaperTradeOrder } from "@/lib/types";
import { mapFilledOrdersToCandles } from "@/lib/fill-candles";

function filledOrder(id: string, filledAt: string): PaperTradeOrder {
  return {
    id,
    symbol: "BTCUSDT",
    side: "BUY",
    type: "MARKET",
    quantity: "0.001",
    limit_price: null,
    stop_price: null,
    triggered_at: null,
    reserved: "0",
    status: "filled",
    created_at: filledAt,
    updated_at: filledAt,
    fill_price: "100",
    fee: "0.1",
    filled_at: filledAt,
  };
}

describe("filled-order candle mapping", () => {
  it("maps weekly fills to the candle containing their fill time", () => {
    const monday = Date.parse("2026-01-05T00:00:00Z") / 1000;
    const nextMonday = Date.parse("2026-01-12T00:00:00Z") / 1000;
    const orders = [
      filledOrder("older", "2026-01-04T23:59:59Z"),
      filledOrder("tuesday", "2026-01-06T12:00:00Z"),
      filledOrder("saturday", "2026-01-17T12:00:00Z"),
    ];

    const mappings = mapFilledOrdersToCandles(orders, "BTCUSDT", [nextMonday, monday]);

    expect(mappings.map(({ order, time }) => [order.id, time])).toEqual([
      ["tuesday", monday],
      ["saturday", nextMonday],
    ]);
  });
});
