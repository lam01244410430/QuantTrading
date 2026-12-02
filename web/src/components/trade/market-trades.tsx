import type { MarketTrades } from "@/lib/types";
import { formatPrice, formatQty } from "@/lib/format";
import { newestFirstTrades } from "@/lib/market-trades";
import { useI18n } from "@/components/locale-provider";

export function MarketTradesPanel({ data }: { data: MarketTrades | null }) {
  const trades = newestFirstTrades(data?.trades ?? []).slice(0, 30);
  const { t } = useI18n();
  return <div className="min-h-0 flex-1 overflow-y-auto p-3 text-xs">
    <div className="sticky top-0 z-10 grid grid-cols-3 bg-white pb-2 text-[10px] text-[var(--text-muted)]"><span>{t("trade.priceUsdt")}</span><span className="text-right">{t("common.amount")}</span><span className="text-right">{t("common.time")}</span></div>
    {trades.map((trade) => (
      <div key={trade.id} className="grid grid-cols-3 font-mono">
        <span className={trade.side === "BUY" ? "text-[var(--positive)]" : "text-[var(--negative)]"}>{formatPrice(trade.price)}</span>
        <span className="text-right">{formatQty(trade.qty)}</span>
        <span className="text-right">{new Date(trade.time).toLocaleTimeString("en-GB", { hour12: false })}</span>
      </div>
    ))}
  </div>;
}
