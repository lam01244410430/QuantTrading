import type { MarketDepth } from "@/lib/types";

export function OrderBook({ depth, lastPrice }: { depth: MarketDepth | null; lastPrice: string | null }) {
  const asks = (depth?.asks ?? []).slice(0, 12).reverse();
  const bids = (depth?.bids ?? []).slice(0, 12);
  const totals = (levels: [string, string][]) => {
    let cumulative = 0;
    return levels.map((row) => cumulative += Number(row[1]));
  };
  const askTotals = totals(asks);
  const bidTotals = totals(bids);
  const max = Math.max(...askTotals, ...bidTotals, 1);
  const rows = (levels: [string, string][], cumulative: number[], side: "ask" | "bid") =>
    levels.map((row, i) => ({ row, side, i, total: cumulative[i] }));
  const renderRow = ({ row, side, i, total }: ReturnType<typeof rows>[number]) => (
    <div key={`${side}-${i}`} className="relative grid grid-cols-3 font-mono">
      <span className={`absolute inset-y-0 right-0 ${side === "ask" ? "bg-[var(--negative-bg)]" : "bg-[var(--positive-bg)]"}`} style={{ width: `${(total / max) * 65}%` }} />
      <span className={`relative ${side === "ask" ? "text-[var(--negative)]" : "text-[var(--positive)]"}`}>{row[0]}</span>
      <span className="relative text-right">{row[1]}</span><span className="relative text-right">{total.toFixed(4)}</span>
    </div>
  );
  return <div className="space-y-1 p-3 text-xs">
    <div className="grid grid-cols-3 text-[10px] text-[var(--text-muted)]"><span>Price (USDT)</span><span className="text-right">Amount</span><span className="text-right">Total</span></div>
    {rows(asks, askTotals, "ask").map(renderRow)}
    <div className="border-y border-border py-1 text-center font-mono text-lg font-semibold">{lastPrice ?? "—"}</div>
    {rows(bids, bidTotals, "bid").map(renderRow)}
  </div>;
}
