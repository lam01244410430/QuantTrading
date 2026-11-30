"use client";

import { MarketCandleChart } from "@/components/trading-charts";
import type { Candle, MarketInterval, PaperTradeOrder } from "@/lib/types";

export function TradeChart({
  candles, symbol, interval, orders,
}: {
  candles: Candle[];
  symbol: string;
  interval: MarketInterval;
  orders: PaperTradeOrder[];
}) {
  return <MarketCandleChart candles={candles} symbol={symbol} interval={interval} orders={orders} />;
}
