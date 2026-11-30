import type { PaperTradeOrder } from "@/lib/types";

export type FillMarkerOrder = Pick<
  PaperTradeOrder,
  "id" | "symbol" | "status" | "filled_at" | "side" | "quantity" | "fill_price"
>;

export function mapFilledOrdersToCandles(
  orders: readonly FillMarkerOrder[],
  symbol: string,
  candleTimes: readonly number[],
): { order: FillMarkerOrder; time: number }[] {
  const times = [...candleTimes].sort((left, right) => left - right);
  const firstTime = times[0];
  if (firstTime === undefined) return [];

  return orders.flatMap((order) => {
    if (order.symbol !== symbol || order.status !== "filled" || !order.filled_at) return [];
    const filledAt = Date.parse(order.filled_at);
    if (!Number.isFinite(filledAt)) return [];
    const filledAtSeconds = Math.floor(filledAt / 1000);
    if (filledAtSeconds < firstTime) return [];

    let low = 0;
    let high = times.length;
    while (low < high) {
      const middle = low + Math.floor((high - low) / 2);
      const middleTime = times[middle];
      if (middleTime === undefined || middleTime > filledAtSeconds) {
        high = middle;
      } else {
        low = middle + 1;
      }
    }

    const time = times[low - 1];
    return time === undefined ? [] : [{ order, time }];
  });
}
