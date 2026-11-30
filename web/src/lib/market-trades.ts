import type { MarketTrade } from "@/lib/types";

export function newestFirstTrades(trades: MarketTrade[]): MarketTrade[] {
  return [...trades].sort((left, right) => right.time - left.time);
}
