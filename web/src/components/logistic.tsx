"use client";

import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { useI18n } from "@/components/locale-provider";
import type { WalkForwardForm } from "@/components/walk-forward";
import { formatDateTime } from "@/lib/format";
import { tError, type MessageKey } from "@/lib/i18n/translate";
import type {
  ContractIssue,
  LogisticFeature,
  LogisticReport,
  LogisticStrategy,
  StudyFeatureName,
  WalkForwardRequest,
} from "@/lib/types";

const FEATURES: StudyFeatureName[] = [
  "momentum", "volatility", "vol_adj_momentum", "ma_gap",
  "rsi", "range_position", "volume_ratio", "atr_share",
];

export interface LogisticFeatureForm {
  feature: StudyFeatureName;
  period: string;
}

export interface LogisticStrategyForm {
  features: LogisticFeatureForm[];
  horizon: string;
  zscoreBars: string;
  l2: string;
  entry: string;
  exit: string;
}

const DEFAULT_FEATURE: LogisticFeatureForm = { feature: "momentum", period: "20" };

export function logisticStrategyForm(strategy?: LogisticStrategy | null): LogisticStrategyForm {
  return {
    features: strategy?.features.map((feature) => ({
      feature: feature.feature,
      period: String(feature.period),
    })) ?? [{ ...DEFAULT_FEATURE }],
    horizon: String(strategy?.horizon ?? 5),
    zscoreBars: String(strategy?.zscore_bars ?? 100),
    l2: strategy?.l2 ?? "0.1",
    entry: strategy?.entry ?? "0.55",
    exit: strategy?.exit ?? "0.50",
  };
}

export function logisticStrategyRequest(form: LogisticStrategyForm): LogisticStrategy {
  return {
    features: form.features.map((feature): LogisticFeature => ({
      feature: feature.feature,
      period: Number(feature.period),
    })),
    horizon: Number(form.horizon),
    zscore_bars: Number(form.zscoreBars),
    l2: form.l2.trim(),
    entry: form.entry.trim(),
    exit: form.exit.trim(),
  };
}

export function logisticWalkForwardForm(request?: WalkForwardRequest | null): WalkForwardForm {
  const grid = { zscore_bars: "10, 25, 50, 100" };
  if (request) grid.zscore_bars = (request.grid.zscore_bars ?? []).join(", ");
  return {
    enabled: true,
    trainBars: String(request?.train_bars ?? 300),
    testBars: String(request?.test_bars ?? 100),
    objective: request?.objective ?? "sharpe",
    grid,
  };
}

function fieldError(issues: ContractIssue[], column: string, t: (key: MessageKey) => string) {
  const found = issues.find((entry) => entry.column === column);
  return found ? tError(t, found.message) : null;
}

function FieldError({ message }: { message: string | null }) {
  return message
    ? <span className="block text-[10px] normal-case tracking-normal text-[var(--negative)]">{message}</span>
    : null;
}

export function LogisticFields({
  form,
  onChange,
  issues = [],
}: {
  form: LogisticStrategyForm;
  onChange: (form: LogisticStrategyForm) => void;
  issues?: ContractIssue[];
}) {
  const { t } = useI18n();
  const updateFeature = (index: number, value: Partial<LogisticFeatureForm>) => {
    onChange({
      ...form,
      features: form.features.map((feature, row) => row === index ? { ...feature, ...value } : feature),
    });
  };
  const update = (value: Partial<LogisticStrategyForm>) => onChange({ ...form, ...value });

  return (
    <div className="space-y-3" data-testid="logistic-fields">
      <div className="space-y-2">
        {form.features.map((feature, index) => (
          <div key={index} className="space-y-2 rounded border border-[var(--border)] p-2">
            <label className="block min-w-0 space-y-1 text-meta text-[var(--text-muted)]">
              {t("logistic.feature")}
              <select
                value={feature.feature}
                onChange={(event) => updateFeature(index, { feature: event.target.value as StudyFeatureName })}
                className="h-9 w-full min-w-0 rounded border border-[var(--border)] bg-[var(--surface)] px-2 text-sm"
                aria-label={t("logistic.feature")}
              >
                {FEATURES.map((name) => (
                  <option key={name} value={name}>{t(`rotation.feature.${name}` as MessageKey)}</option>
                ))}
              </select>
            </label>
            <div className="grid grid-cols-[minmax(0,1fr)_auto] items-end gap-2">
              <label className="min-w-0 space-y-1 text-meta text-[var(--text-muted)]">
                {t("common.period")}
                <Input
                  value={feature.period}
                  onChange={(event) => updateFeature(index, { period: event.target.value })}
                  inputMode="numeric"
                />
              </label>
              <button
                type="button"
                onClick={() => onChange({
                  ...form,
                  features: form.features.filter((_, row) => row !== index),
                })}
                disabled={form.features.length <= 1}
                aria-label={t("logistic.removeFeature", { index: index + 1 })}
                className="h-9 rounded border border-[var(--border)] px-3 text-meta text-[var(--text-muted)] disabled:cursor-not-allowed disabled:opacity-40"
              >
                {t("logistic.remove")}
              </button>
            </div>
            <FieldError message={fieldError(issues, `logistic.features.${index}`, t)} />
          </div>
        ))}
        <button
          type="button"
          onClick={() => onChange({ ...form, features: [...form.features, { ...DEFAULT_FEATURE }] })}
          disabled={form.features.length >= 6}
          className="rounded border border-[var(--border)] px-3 py-1.5 text-meta text-[var(--text-muted)] disabled:cursor-not-allowed disabled:opacity-40"
        >
          {t("logistic.addFeature")}
        </button>
      </div>
      <div className="grid grid-cols-2 gap-2">
        <label className="space-y-1 text-meta text-[var(--text-muted)]">
          {t("logistic.horizon")}
          <Input value={form.horizon} onChange={(event) => update({ horizon: event.target.value })} inputMode="numeric" />
          <FieldError message={fieldError(issues, "logistic.horizon", t)} />
        </label>
        <label className="space-y-1 text-meta text-[var(--text-muted)]">
          {t("logistic.zscoreBars")}
          <Input value={form.zscoreBars} onChange={(event) => update({ zscoreBars: event.target.value })} inputMode="numeric" />
          <FieldError message={fieldError(issues, "logistic.zscore_bars", t)} />
        </label>
        <label className="space-y-1 text-meta text-[var(--text-muted)]">
          {t("logistic.l2")}
          <Input value={form.l2} onChange={(event) => update({ l2: event.target.value })} inputMode="decimal" />
          <FieldError message={fieldError(issues, "logistic.l2", t)} />
        </label>
        <label className="space-y-1 text-meta text-[var(--text-muted)]">
          {t("logistic.entry")}
          <Input value={form.entry} onChange={(event) => update({ entry: event.target.value })} inputMode="decimal" />
          <FieldError message={fieldError(issues, "logistic.entry", t)} />
        </label>
        <label className="space-y-1 text-meta text-[var(--text-muted)]">
          {t("logistic.exit")}
          <Input value={form.exit} onChange={(event) => update({ exit: event.target.value })} inputMode="decimal" />
          <FieldError message={fieldError(issues, "logistic.exit", t)} />
        </label>
      </div>
    </div>
  );
}

export function LogisticCard({ report }: { report: LogisticReport }) {
  const { t, locale } = useI18n();
  const beatsBaseline = report.test_log_loss !== null && report.baseline_log_loss !== null
    ? Number(report.test_log_loss) < Number(report.baseline_log_loss)
    : null;
  const summary: [MessageKey, string][] = [
    ["logistic.testSamples", String(report.test_samples)],
    ["logistic.accuracy", report.test_accuracy ?? "—"],
    ["logistic.logLoss", report.test_log_loss ?? "—"],
    ["logistic.baselineLogLoss", report.baseline_log_loss ?? "—"],
    ["logistic.beatsBaseline", beatsBaseline === null ? "—" : t(beatsBaseline ? "logistic.yes" : "logistic.no")],
  ];

  return (
    <Card data-testid="logistic-report">
      <CardHeader className="pb-3">
        <CardTitle>{t("logistic.reportTitle")}</CardTitle>
        <CardDescription>
          {report.features.map((feature) =>
            `${t(`rotation.feature.${feature.feature}` as MessageKey)} ${feature.period}`,
          ).join(" · ")}
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        <div className="grid grid-cols-2 gap-2 sm:grid-cols-5">
          {summary.map(([key, value]) => (
            <div key={key} className="rounded border border-[var(--border)] p-2">
              <div className="text-meta uppercase text-[var(--text-muted)]">{t(key)}</div>
              <div className="mt-1 font-mono text-base font-semibold">{value}</div>
            </div>
          ))}
        </div>
        <div className="overflow-x-auto">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>{t("logistic.testStart")}</TableHead>
                <TableHead className="text-right">{t("logistic.testSamples")}</TableHead>
                <TableHead className="text-right">{t("logistic.trainSamples")}</TableHead>
                <TableHead className="text-right">{t("logistic.positiveRate")}</TableHead>
                <TableHead className="text-right">{t("logistic.intercept")}</TableHead>
                <TableHead>{t("logistic.coefficients")}</TableHead>
                <TableHead className="text-right">{t("logistic.accuracy")}</TableHead>
                <TableHead className="text-right">{t("logistic.logLoss")}</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {report.folds.map((fold, index) => (
                <TableRow key={`${fold.test_start}-${index}`}>
                  <TableCell className="whitespace-nowrap font-mono text-meta">
                    {formatDateTime(fold.test_start * 1000, locale)}
                  </TableCell>
                  <TableCell className="text-right font-mono">{fold.test_samples}</TableCell>
                  <TableCell className="text-right font-mono">{fold.train_samples}</TableCell>
                  <TableCell className="text-right font-mono">{fold.positive_rate ?? "—"}</TableCell>
                  <TableCell className="text-right font-mono">{fold.intercept ?? "—"}</TableCell>
                  <TableCell className="whitespace-nowrap font-mono text-meta">
                    {fold.coefficients?.join(", ") ?? "—"}
                  </TableCell>
                  <TableCell className="text-right font-mono">{fold.test_accuracy ?? "—"}</TableCell>
                  <TableCell className="text-right font-mono">{fold.test_log_loss ?? "—"}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      </CardContent>
    </Card>
  );
}
