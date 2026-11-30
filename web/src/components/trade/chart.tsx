"use client";

import { MarketCandleChart } from "@/components/trading-charts";
import type { Candle, MarketInterval, PaperTradeOrder } from "@/lib/types";

export function TradeChart({
  candles, symbol, interval, orders, className, onIntervalChange,
}: {
  candles: Candle[];
  symbol: string;
  interval: MarketInterval;
  orders: PaperTradeOrder[];
  className?: string;
  onIntervalChange: (interval: MarketInterval) => void;
}) {
  return <MarketCandleChart
    className={className}
    candles={candles}
    symbol={symbol}
    interval={interval}
    orders={orders}
    onIntervalChange={onIntervalChange}
  />;
}
