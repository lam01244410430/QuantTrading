"use client";

import * as React from "react";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { useI18n } from "@/components/locale-provider";
import { formatDateTime } from "@/lib/format";
import type { MessageKey } from "@/lib/i18n/translate";
import { TREND_STRATEGIES } from "@/lib/trend-strategies";
import type { BacktestStrategy, WalkForwardReport, WalkForwardRequest } from "@/lib/types";

export const WALK_FORWARD_GRIDS: Record<BacktestStrategy, Record<string, string>> = {
  sma_cross: { fast: "5, 7, 10, 15", slow: "20, 25, 40, 60" },
  rsi_reversion: { period: "7, 14, 21", oversold: "20, 25, 30, 35", overbought: "65, 70, 75, 80" },
  ma_deviation: { period: "10, 25, 50", entry_pct: "3, 5, 8", exit_pct: "", stop_pct: "10, 15, 20" },
  breakout: { period: "10, 20, 55", exit_period: "5, 10, 20" },
  momentum: { period: "10, 20, 50", entry_pct: "2, 5, 10", exit_pct: "0, 5" },
  consensus: {},
};

const PARAMETER_LABELS: Record<string, MessageKey> = {
  fast: "common.fastSma",
  slow: "common.slowSma",
  period: "common.period",
  oversold: "common.oversold",
  overbought: "common.overbought",
  entry_pct: "common.entryPct",
  exit_pct: "common.exitPct",
  stop_pct: "common.stopPct",
};
const RESULT_PARAMETER_LABELS: Record<string, MessageKey> = {
  period: "common.period",
  top_k: "rotation.topK",
  rebalance_bars: "rotation.rebalanceBars",
};

export type WalkForwardForm = {
  enabled: boolean;
  trainBars: string;
  testBars: string;
  objective: "sharpe" | "return";
  grid: Record<string, string>;
};

export function walkForwardForm(strategy: BacktestStrategy, request?: WalkForwardRequest | null): WalkForwardForm {
  const grid = { ...WALK_FORWARD_GRIDS[strategy] };
  if (request) {
    for (const name of Object.keys(grid)) grid[name] = (request.grid[name] ?? []).join(", ");
  }
  return {
    enabled: Boolean(request),
    trainBars: String(request?.train_bars ?? 300),
    testBars: String(request?.test_bars ?? 100),
    objective: request?.objective ?? "sharpe",
    grid,
  };
}

/** Empty fields are left out; anything that is not a whole number becomes NaN and fails validation. */
export function walkForwardRequest(form: WalkForwardForm): WalkForwardRequest {
  const grid: Record<string, number[]> = {};
  for (const [name, text] of Object.entries(form.grid)) {
    const values = text.split(",").map((value) => value.trim()).filter(Boolean);
    if (values.length > 0) grid[name] = values.map((value) => (/^\d+$/.test(value) ? Number(value) : Number.NaN));
  }
  return { train_bars: Number(form.trainBars), test_bars: Number(form.testBars), objective: form.objective, grid };
}

export function WalkForwardFields({
  form,
  onChange,
  strategy,
  parameterLabels,
  forceEnabled = false,
}: {
  form: WalkForwardForm;
  onChange: (form: WalkForwardForm) => void;
  strategy?: string;
  parameterLabels?: Partial<Record<string, MessageKey>>;
  forceEnabled?: boolean;
}) {
  const { t } = useI18n();
  return (
    <div className="space-y-2 rounded border border-[var(--border)] p-2">
      <label className="flex items-center gap-2 text-meta font-medium text-[var(--text-muted)]">
        <input
          type="checkbox"
          checked={forceEnabled || form.enabled}
          disabled={forceEnabled}
          onChange={(event) => onChange({ ...form, enabled: event.target.checked })}
        />
        {t("wf.enable")}
        {forceEnabled ? <span className="text-[var(--text-muted)]">{t("logistic.walkForwardRequired")}</span> : null}
      </label>
      {form.enabled || forceEnabled ? (
        <>
          <div className="grid grid-cols-3 gap-2">
            <label className="space-y-1 text-meta text-[var(--text-muted)]">
              {t("wf.trainBars")}
              <Input value={form.trainBars} onChange={(event) => onChange({ ...form, trainBars: event.target.value })} inputMode="numeric" />
            </label>
            <label className="space-y-1 text-meta text-[var(--text-muted)]">
              {t("wf.testBars")}
              <Input value={form.testBars} onChange={(event) => onChange({ ...form, testBars: event.target.value })} inputMode="numeric" />
            </label>
            <label className="space-y-1 text-meta text-[var(--text-muted)]">
              {t("wf.objective")}
              <select
                value={form.objective}
                onChange={(event) => onChange({ ...form, objective: event.target.value as WalkForwardForm["objective"] })}
                className="h-9 w-full rounded border border-[var(--border)] bg-[var(--surface)] px-2 text-sm text-[var(--text)]"
              >
                <option value="sharpe">{t("wf.objectiveSharpe")}</option>
                <option value="return">{t("wf.objectiveReturn")}</option>
              </select>
            </label>
          </div>
          {Object.entries(form.grid).map(([name, value]) => (
            <label key={name} className="block space-y-1 text-meta text-[var(--text-muted)]">
              {t(
                parameterLabels?.[name] ??
                TREND_STRATEGIES[strategy ?? ""]?.find((field) => field.name === name)?.label ??
                PARAMETER_LABELS[name] ??
                "common.period"
              )}
              <Input
                value={value}
                onChange={(event) => onChange({ ...form, grid: { ...form.grid, [name]: event.target.value } })}
                className="font-mono"
              />
            </label>
          ))}
          <p className="text-meta text-[var(--text-muted)]">{t("wf.gridHint")}</p>
        </>
      ) : null}
    </div>
  );
}

function verdict(report: WalkForwardReport): "good" | "weak" | "bad" {
  const outOfSample = Number(report.out_of_sample_sharpe ?? 0);
  if (outOfSample <= 0) return "bad";
  return Number(report.efficiency ?? 0) >= 0.5 && report.profitable_folds * 2 > report.folds.length ? "good" : "weak";
}

export function walkForwardVerdict(report: WalkForwardReport): {
  outcome: "good" | "weak" | "bad";
  message: MessageKey;
} {
  const outcome = verdict(report);
  return {
    outcome,
    message: outcome === "weak" && Number(report.in_sample_sharpe ?? 0) <= 0
      ? "wf.verdict.weakNoInSample"
      : `wf.verdict.${outcome}` as MessageKey,
  };
}

export function WalkForwardCard({ report }: { report: WalkForwardReport }) {
  const { t, locale } = useI18n();
  const assessment = walkForwardVerdict(report);
  const { outcome } = assessment;
  const tone = outcome === "good" ? "var(--positive)" : outcome === "weak" ? "var(--warning)" : "var(--negative)";
  const cells: [string, string][] = [
    [t("wf.inSampleSharpe"), report.in_sample_sharpe ?? "—"],
    [t("wf.outSharpe"), report.out_of_sample_sharpe ?? "—"],
    [t("wf.efficiency"), report.efficiency ?? "—"],
    [t("wf.profitable"), `${report.profitable_folds} / ${report.folds.length}`],
    [t("wf.combinations"), String(report.combinations)],
  ];
  return (
    <Card data-testid="walk-forward-report">
      <CardHeader className="pb-3">
        <CardTitle>{t("wf.title")}</CardTitle>
        <CardDescription>{t("wf.description")}</CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        <p className="text-sm font-medium" style={{ color: tone }} data-testid="walk-forward-verdict">
          {t(assessment.message)}
        </p>
        <div className="grid grid-cols-2 gap-2 sm:grid-cols-5">
          {cells.map(([label, value]) => (
            <div key={label} className="rounded border border-[var(--border)] p-2">
              <div className="text-meta uppercase text-[var(--text-muted)]">{label}</div>
              <div className="mt-1 font-mono text-base font-semibold">{value}</div>
            </div>
          ))}
        </div>
        <div className="overflow-x-auto">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>{t("wf.testWindow")}</TableHead>
                <TableHead>{t("wf.params")}</TableHead>
                <TableHead className="text-right">{t("wf.inReturn")}</TableHead>
                <TableHead className="text-right">{t("wf.inSharpe")}</TableHead>
                <TableHead className="text-right">{t("wf.outReturn")}</TableHead>
                <TableHead className="text-right">{t("wf.outSharpeCol")}</TableHead>
                <TableHead className="text-right">{t("wf.outDd")}</TableHead>
                <TableHead className="text-right">{t("wf.fills")}</TableHead>
                <TableHead className="text-right">{t("wf.turnoverPct")}</TableHead>
                <TableHead className="text-right">{t("wf.fees")}</TableHead>
                <TableHead className="text-right">{t("wf.slippage")}</TableHead>
                <TableHead className="text-right">{t("wf.funding")}</TableHead>
                <TableHead className="text-right">{t("wf.costPct")}</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {report.folds.map((fold) => (
                <TableRow key={fold.test_start}>
                  <TableCell className="whitespace-nowrap font-mono text-meta">
                    {formatDateTime(fold.test_start * 1000, locale)} → {formatDateTime(fold.test_end * 1000, locale)}
                  </TableCell>
                  <TableCell className="font-mono text-meta">
                    {Object.entries(fold.params)
                      .map(([name, value]) => `${RESULT_PARAMETER_LABELS[name] ? t(RESULT_PARAMETER_LABELS[name]) : name}=${value}`)
                      .join(" ")}
                  </TableCell>
                  <TableCell className="text-right font-mono">{fold.in_sample.return_pct}</TableCell>
                  <TableCell className="text-right font-mono">{fold.in_sample.sharpe ?? "—"}</TableCell>
                  <TableCell
                    className="text-right font-mono"
                    style={{ color: Number(fold.out_of_sample.return_pct) < 0 ? "var(--negative)" : "var(--positive)" }}
                  >
                    {fold.out_of_sample.return_pct}
                  </TableCell>
                  <TableCell className="text-right font-mono">{fold.out_of_sample.sharpe ?? "—"}</TableCell>
                  <TableCell className="text-right font-mono">{fold.out_of_sample.max_drawdown_pct}</TableCell>
                  <TableCell className="text-right font-mono">{fold.out_of_sample.fills}</TableCell>
                  <TableCell className="text-right font-mono">{fold.out_of_sample.turnover_pct ?? "—"}</TableCell>
                  <TableCell className="text-right font-mono">{fold.out_of_sample.fees ?? "—"}</TableCell>
                  <TableCell className="text-right font-mono">{fold.out_of_sample.slippage_cost ?? "—"}</TableCell>
                  <TableCell className="text-right font-mono">{fold.out_of_sample.funding_pnl ?? "—"}</TableCell>
                  <TableCell className="text-right font-mono">{fold.out_of_sample.cost_pct ?? "—"}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      </CardContent>
    </Card>
  );
}
