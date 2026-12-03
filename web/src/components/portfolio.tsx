"use client";

import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { useI18n } from "@/components/locale-provider";
import { COIN_SYMBOLS } from "@/lib/contract";
import type { BacktestRequest, PortfolioReport, PortfolioRequest } from "@/lib/types";

export interface PortfolioForm {
  /** Coins traded beside the run's own symbol. */
  others: string[];
  weighting: PortfolioRequest["weighting"];
  rebalanceBars: string;
}

export function portfolioForm(request?: BacktestRequest | null): PortfolioForm {
  const portfolio = request?.portfolio;
  return {
    others: portfolio?.symbols.slice(1) ?? [],
    weighting: portfolio?.weighting ?? "equal",
    rebalanceBars: portfolio?.rebalance_bars ? String(portfolio.rebalance_bars) : "",
  };
}

/** The `portfolio` field for `symbol`, or nothing when no other coin is picked. */
export function portfolioRequest(form: PortfolioForm, symbol: string): { portfolio?: PortfolioRequest } {
  const others = form.others.filter((coin) => coin !== symbol);
  if (others.length === 0) return {};
  const rebalance = form.rebalanceBars.trim();
  return {
    portfolio: {
      symbols: [symbol, ...others],
      weighting: form.weighting,
      ...(rebalance ? { rebalance_bars: Number(rebalance) } : {}),
    },
  };
}

export function PortfolioFields({ form, onChange, symbol, sized }: {
  form: PortfolioForm;
  onChange: (form: PortfolioForm) => void;
  symbol: string;
  /** Volatility sizing is on, which cannot be combined with rebalancing. */
  sized: boolean;
}) {
  const { t } = useI18n();
  const others = form.others.filter((coin) => coin !== symbol);
  return (
    <fieldset className="space-y-2 rounded border border-[var(--border)] p-2" data-testid="portfolio-fields">
      <legend className="px-1 text-meta font-medium uppercase tracking-wider text-[var(--text-muted)]">
        {t("pf.legend")}
      </legend>
      <div className="flex flex-wrap gap-1">
        {[...COIN_SYMBOLS].filter((coin) => coin !== symbol).map((coin) => {
          const picked = others.includes(coin);
          return (
            <button
              key={coin}
              type="button"
              aria-pressed={picked}
              onClick={() => onChange({
                ...form, others: picked ? others.filter((other) => other !== coin) : [...others, coin],
              })}
              className={`rounded border px-1.5 py-0.5 font-mono text-[11px] ${
                picked
                  ? "border-[var(--accent)] bg-[var(--accent)] text-[var(--bg)]"
                  : "border-[var(--border)] text-[var(--text-muted)] hover:text-[var(--text)]"
              }`}
            >
              {coin.replace("USDT", "")}
            </button>
          );
        })}
      </div>
      {others.length > 0 ? (
        <div className="grid grid-cols-2 gap-2">
          <label className="space-y-1 text-meta text-[var(--text-muted)]">{t("pf.weighting")}
            <select
              value={form.weighting}
              onChange={(event) => onChange({ ...form, weighting: event.target.value as PortfolioForm["weighting"] })}
              className="h-9 w-full rounded border border-[var(--border)] bg-[var(--surface)] px-2 text-sm"
              data-testid="portfolio-weighting"
            >
              <option value="equal">{t("pf.weighting.equal")}</option>
              <option value="inverse_volatility">{t("pf.weighting.inverse_volatility")}</option>
            </select>
          </label>
          <label className="space-y-1 text-meta text-[var(--text-muted)]">{t("pf.rebalance")}
            <Input
              value={sized ? "" : form.rebalanceBars}
              disabled={sized}
              onChange={(event) => onChange({ ...form, rebalanceBars: event.target.value })}
              inputMode="numeric"
              placeholder={t("sizing.off")}
              data-testid="portfolio-rebalance"
            />
          </label>
        </div>
      ) : null}
      <p className="text-[10px] text-[var(--text-muted)]">
        {others.length > 0 && sized ? t("pf.noRebalanceSized") : t("pf.hint")}
      </p>
    </fieldset>
  );
}

/** Background for a correlation cell: stronger colour for a stronger link, red when the coins move together. */
export function correlationTone(value: string | null): string {
  if (value === null) return "transparent";
  const strength = Math.round(Math.min(1, Math.abs(Number(value))) * 45);
  return `color-mix(in srgb, var(${Number(value) >= 0 ? "--negative" : "--positive"}) ${strength}%, transparent)`;
}

export function PortfolioCard({ report }: { report: PortfolioReport }) {
  const { t } = useI18n();
  const short = (symbol: string) => symbol.replace("USDT", "");
  return (
    <Card data-testid="portfolio-report">
      <CardHeader className="pb-3">
        <CardTitle>{t("pf.title")}</CardTitle>
        <CardDescription>
          {t(`pf.weighting.${report.weighting}`)}
          {" · "}
          {report.rebalance_bars
            ? t("pf.rebalanced", { bars: report.rebalance_bars, count: report.rebalances })
            : t("pf.notRebalanced")}
        </CardDescription>
      </CardHeader>
      <CardContent className="grid gap-4 lg:grid-cols-2">
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="text-meta uppercase text-[var(--text-muted)]">
              <tr>
                <th className="py-1 text-left font-medium">{t("pf.coin")}</th>
                <th className="py-1 text-right font-medium">{t("pf.avgWeight")}</th>
                <th className="py-1 text-right font-medium">{t("pf.netPnl")}</th>
                <th className="py-1 text-right font-medium">{t("pf.buyHold")}</th>
                <th className="py-1 text-right font-medium">{t("pf.fills")}</th>
              </tr>
            </thead>
            <tbody className="font-mono">
              {report.symbols.map((row) => (
                <tr key={row.symbol} className="border-t border-[var(--border)]">
                  <td className="py-1">{short(row.symbol)}</td>
                  <td className="py-1 text-right">{Number(row.average_weight_pct).toFixed(1)}%</td>
                  <td
                    className="py-1 text-right"
                    style={{ color: Number(row.net_pnl) < 0 ? "var(--negative)" : "var(--positive)" }}
                  >
                    {Number(row.net_pnl).toFixed(2)}
                  </td>
                  <td className="py-1 text-right">{Number(row.buy_hold_return_pct).toFixed(1)}%</td>
                  <td className="py-1 text-right">{row.fills}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <div className="overflow-x-auto">
          <div className="mb-1 text-meta uppercase text-[var(--text-muted)]">{t("pf.correlation")}</div>
          <table className="text-xs" data-testid="portfolio-correlation">
            <thead>
              <tr>
                <th />
                {report.symbols.map((row) => (
                  <th key={row.symbol} className="px-1.5 py-1 font-mono font-medium">{short(row.symbol)}</th>
                ))}
              </tr>
            </thead>
            <tbody className="font-mono">
              {report.correlation.map((cells, index) => (
                <tr key={report.symbols[index].symbol}>
                  <th className="pr-1.5 text-left font-medium">{short(report.symbols[index].symbol)}</th>
                  {cells.map((value, column) => (
                    <td
                      key={report.symbols[column].symbol}
                      className="px-1.5 py-1 text-center"
                      style={{ background: correlationTone(value) }}
                    >
                      {value === null ? "—" : Number(value).toFixed(2)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </CardContent>
    </Card>
  );
}
