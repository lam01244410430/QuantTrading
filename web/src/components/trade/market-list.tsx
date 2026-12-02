"use client";

import * as React from "react";
import type { MarketQuote } from "@/lib/types";
import { formatPct, formatPrice } from "@/lib/format";
import { useI18n } from "@/components/locale-provider";

export function MarketList({ markets, selected, onSelect }: {
  markets: MarketQuote[]; selected: string; onSelect: (symbol: string) => void;
}) {
  const [query, setQuery] = React.useState("");
  const { t } = useI18n();
  const rows = markets.filter((market) => market.symbol.toLowerCase().includes(query.toLowerCase()));
  return <div className="p-3">
    <input aria-label={t("markets.searchAria")} value={query} onChange={(event) => setQuery(event.target.value)}
      placeholder={t("markets.search")} className="mb-3 h-8 w-full rounded border border-border px-2 text-xs" />
    <div className="grid grid-cols-3 pb-2 text-[10px] text-[var(--text-muted)]"><span>{t("markets.pair")}</span><span className="text-right">{t("markets.last")}</span><span className="text-right">{t("markets.change")}</span></div>
    {rows.map((market) => <button key={market.symbol} onClick={() => onSelect(market.symbol)}
      className={`grid w-full grid-cols-3 py-1.5 text-left text-xs ${selected === market.symbol ? "bg-surface-subtle" : ""}`}>
      <span className="font-semibold">{market.symbol.replace("USDT", "/USDT")}</span>
      <span className="text-right font-mono">{formatPrice(market.last_price)}</span>
      <span className={`text-right font-mono ${Number(market.change_24h_pct ?? "0") >= 0 ? "text-positive" : "text-negative"}`}>{formatPct(market.change_24h_pct)}</span>
    </button>)}
  </div>;
}
