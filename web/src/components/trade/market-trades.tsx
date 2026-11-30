import type { MarketTrades } from "@/lib/types";

export function MarketTradesPanel({ data }: { data: MarketTrades | null }) {
  return <div className="space-y-1 p-3 text-xs">
    <div className="grid grid-cols-3 text-[10px] text-[var(--text-muted)]"><span>Price (USDT)</span><span className="text-right">Amount</span><span className="text-right">Time</span></div>
    {(data?.trades ?? []).slice(0, 30).map((trade) => (
      <div key={trade.id} className="grid grid-cols-3 font-mono">
        <span className={trade.side === "BUY" ? "text-[var(--positive)]" : "text-[var(--negative)]"}>{trade.price}</span>
        <span className="text-right">{trade.qty}</span>
        <span className="text-right">{new Date(trade.time).toLocaleTimeString("en-GB", { hour12: false })}</span>
      </div>
    ))}
  </div>;
}
