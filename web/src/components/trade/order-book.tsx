"use client";

import * as React from "react";
import type { MarketDepth } from "@/lib/types";
import { formatPrice, formatQty } from "@/lib/format";
import { askRowsForDisplay } from "@/lib/order-book";
import { useI18n } from "@/components/locale-provider";

export function OrderBook({ depth, lastPrice }: { depth: MarketDepth | null; lastPrice: string | null }) {
  const asks = askRowsForDisplay(depth?.asks ?? []);
  const bids = (depth?.bids ?? []).slice(0, 10);
  const { t } = useI18n();
  const previousPrice = React.useRef<number | null>(null);
  const [direction, setDirection] = React.useState<"up" | "down" | "same">("same");
  React.useEffect(() => {
    if (lastPrice === null) return;
    const current = Number(lastPrice);
    if (!Number.isFinite(current)) return;
    if (previousPrice.current !== null) {
      setDirection(current > previousPrice.current ? "up" : current < previousPrice.current ? "down" : "same");
    }
    previousPrice.current = current;
  }, [lastPrice]);
  const totals = (levels: [string, string][]) => {
    let cumulative = 0;
    return levels.map((row) => cumulative += Number(row[1]));
  };
  const bidTotals = totals(bids);
  const max = Math.max(...asks.map(({ cumulative }) => cumulative), ...bidTotals, 1);
  const rows = (levels: [string, string][], cumulative: number[], side: "ask" | "bid") =>
    levels.map((row, i) => ({ row, side, i, cumulative: cumulative[i] }));
  const renderRow = ({ row, side, i, cumulative }: {
    row: [string, string];
    side: "ask" | "bid";
    i: number;
    cumulative: number;
  }) => (
    <div key={`${side}-${i}`} className="relative grid grid-cols-3 font-mono">
      <span className={`absolute inset-y-0 right-0 ${side === "ask" ? "bg-[var(--negative-bg)]" : "bg-[var(--positive-bg)]"}`} style={{ width: `${(cumulative / max) * 65}%` }} />
      <span className={`relative ${side === "ask" ? "text-[var(--negative)]" : "text-[var(--positive)]"}`}>{formatPrice(row[0])}</span>
      <span className="relative text-right">{formatQty(row[1])}</span>
      <span className="relative text-right">{formatPrice(Number(row[0]) * Number(row[1]))}</span>
    </div>
  );
  const priceColor = direction === "up" ? "text-[var(--positive)]" : direction === "down" ? "text-[var(--negative)]" : "text-[var(--text)]";
  return <div className="min-h-0 flex-1 overflow-hidden p-3 text-xs">
    <div className="grid grid-cols-3 text-[10px] text-[var(--text-muted)]"><span>{t("trade.priceUsdt")}</span><span className="text-right">{t("common.amount")}</span><span className="text-right">{t("trade.totalUsdt")}</span></div>
    {asks.map(({ row, cumulative }, i) => renderRow({ row, side: "ask", i, cumulative }))}
    <div className={`border-y border-border py-1 text-center font-mono text-xl font-semibold ${priceColor}`}>{formatPrice(lastPrice)}</div>
    {rows(bids, bidTotals, "bid").map(renderRow)}
  </div>;
}
