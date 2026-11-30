import type { MarketTicker } from "@/lib/types";

export function TickerBar({ symbol, ticker }: { symbol: string; ticker: MarketTicker | null }) {
  const up = Number(ticker?.price_change_pct ?? "0") >= 0;
  const Stat = ({ label, value }: { label: string; value: string }) => (
    <div className="min-w-24"><div className="text-[10px] uppercase text-[var(--text-muted)]">{label}</div>
      <div className="font-mono text-xs">{value}</div></div>
  );
  return <section className="flex flex-wrap items-center gap-x-8 gap-y-3 border-b border-border bg-white px-4 py-3">
    <div><div className="text-xs text-[var(--text-muted)]">Spot</div><div className="text-lg font-semibold">{symbol}</div></div>
    <div className={`font-mono text-xl font-semibold ${up ? "text-[var(--positive)]" : "text-[var(--negative)]"}`}>
      {ticker?.last_price ?? "—"}
    </div>
    <Stat label="24h change" value={ticker ? `${ticker.price_change} (${ticker.price_change_pct}%)` : "—"} />
    <Stat label="24h high" value={ticker?.high ?? "—"} />
    <Stat label="24h low" value={ticker?.low ?? "—"} />
    <Stat label="24h volume" value={ticker ? `${ticker.volume} ${symbol.replace("USDT", "")}` : "—"} />
    <Stat label="Quote volume" value={ticker?.quote_volume ?? "—"} />
  </section>;
}
