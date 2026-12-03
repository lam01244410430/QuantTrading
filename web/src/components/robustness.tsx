"use client";

import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { useI18n } from "@/components/locale-provider";
import type { Robustness } from "@/lib/types";

/** "good": the 90% interval of the Sharpe is above zero; "bad": it is below; otherwise not distinguishable. */
export function robustnessVerdict(report: Robustness): "good" | "unclear" | "bad" {
  if (Number(report.sharpe_low) > 0) return "good";
  return Number(report.sharpe_high) < 0 ? "bad" : "unclear";
}

export function RobustnessCard({ report }: { report: Robustness }) {
  const { t } = useI18n();
  const outcome = robustnessVerdict(report);
  const tone = outcome === "good" ? "var(--positive)" : outcome === "bad" ? "var(--negative)" : "var(--warning)";
  const percent = (value: string | null) => (value === null ? "—" : `${(Number(value) * 100).toFixed(1)}%`);
  const cells: [string, string][] = [
    [t("rb.sharpe"), `${report.sharpe_low} … ${report.sharpe_high}`],
    [t("rb.return"), `${report.return_low_pct} … ${report.return_high_pct}`],
    [t("rb.pValue"), percent(report.sharpe_p_value)],
    [
      t("rb.drawdown"),
      report.drawdown_median_pct === null
        ? "—"
        : `${report.drawdown_median_pct} / ${report.drawdown_p95_pct}`,
    ],
    [
      report.trials > 1 ? t("rb.deflated", { trials: report.trials }) : t("rb.probabilistic"),
      percent(report.deflated_sharpe),
    ],
  ];
  return (
    <Card data-testid="robustness-report">
      <CardHeader className="pb-3">
        <CardTitle>{t("rb.title")}</CardTitle>
        <CardDescription>{t("rb.description", { samples: report.samples })}</CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        <p className="text-sm font-medium" style={{ color: tone }} data-testid="robustness-verdict">
          {t(`rb.verdict.${outcome}`)}
        </p>
        <div className="grid grid-cols-2 gap-2 md:grid-cols-3 xl:grid-cols-5">
          {cells.map(([label, value]) => (
            <div key={label} className="rounded border border-[var(--border)] p-2">
              <div className="text-meta uppercase text-[var(--text-muted)]">{label}</div>
              <div className="mt-1 font-mono text-base font-semibold">{value}</div>
            </div>
          ))}
        </div>
      </CardContent>
    </Card>
  );
}
