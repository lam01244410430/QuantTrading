import type { MarketTicker } from "@/lib/types";
import { useI18n } from "@/components/locale-provider";
import { formatCompact, formatPct, formatPrice } from "@/lib/format";

export function TickerBar({ symbol, ticker }: { symbol: string; ticker: MarketTicker | null }) {
  const { t } = useI18n();
  const up = Number(ticker?.price_change_pct ?? "0") >= 0;
  const Stat = ({ label, value }: { label: string; value: string }) => (
    <div className="min-w-24"><div className="text-[10px] uppercase text-[var(--text-muted)]">{label}</div>
      <div className="font-mono text-xs">{value}</div></div>
  );
  return <section className="flex flex-wrap items-center gap-x-8 gap-y-3 border-b border-border bg-white px-4 py-3">
    <div><div className="text-xs text-[var(--text-muted)]">{t("ticker.spot")}</div><div className="text-lg font-semibold">{symbol}</div></div>
    <div className={`font-mono text-xl font-semibold ${up ? "text-[var(--positive)]" : "text-[var(--negative)]"}`}>
      {formatPrice(ticker?.last_price)}
    </div>
    <Stat label={t("ticker.change")} value={ticker ? `${formatPrice(ticker.price_change)} (${formatPct(ticker.price_change_pct)})` : "—"} />
    <Stat label={t("ticker.high")} value={formatPrice(ticker?.high)} />
    <Stat label={t("ticker.low")} value={formatPrice(ticker?.low)} />
    <Stat label={t("ticker.volume")} value={ticker ? `${formatCompact(ticker.volume)} ${symbol.replace("USDT", "")}` : "—"} />
    <Stat label={t("ticker.quoteVolume")} value={formatCompact(ticker?.quote_volume)} />
  </section>;
}
