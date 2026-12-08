"use client";

import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { useI18n } from "@/components/locale-provider";
import type { WalkForwardForm } from "@/components/walk-forward";
import { tError, type MessageKey } from "@/lib/i18n/translate";
import type {
  CompositeComponent,
  CompositeReport,
  CompositeScore,
  CompositeStrategy,
  ContractIssue,
  StudyFeatureName,
  WalkForwardRequest,
} from "@/lib/types";

const FEATURES: StudyFeatureName[] = [
  "momentum", "volatility", "vol_adj_momentum", "ma_gap", "rsi", "range_position", "volume_ratio",
  "atr_share", "taker_buy_ratio", "funding_rate",
];

export interface CompositeComponentForm {
  feature: StudyFeatureName;
  period: string;
  direction: "high" | "low";
}

export interface CompositeScoreForm {
  components: CompositeComponentForm[];
  weighting: "equal" | "ic";
  icHorizon: string;
}

export interface CompositeStrategyForm extends CompositeScoreForm {
  zscoreBars: string;
  entry: string;
  exit: string;
}

const DEFAULT_COMPONENT: CompositeComponentForm = {
  feature: "momentum",
  period: "20",
  direction: "high",
};

export function compositeScoreForm(score?: CompositeScore | null): CompositeScoreForm {
  return {
    components: score?.components.map((component) => ({
      feature: component.feature,
      period: String(component.period),
      direction: component.direction,
    })) ?? [{ ...DEFAULT_COMPONENT }],
    weighting: score?.weighting ?? "equal",
    icHorizon: String(score?.ic_horizon ?? 5),
  };
}

export function compositeStrategyForm(strategy?: CompositeStrategy | null): CompositeStrategyForm {
  return {
    ...compositeScoreForm(strategy?.score),
    zscoreBars: String(strategy?.zscore_bars ?? 100),
    entry: strategy?.entry ?? "0.5",
    exit: strategy?.exit ?? "0",
  };
}

export function compositeScoreRequest(form: CompositeScoreForm): CompositeScore {
  return {
    components: form.components.map((component) => ({
      feature: component.feature,
      period: Number(component.period),
      direction: component.direction,
    })),
    weighting: form.weighting,
    ic_horizon: Number(form.icHorizon),
  };
}

export function compositeStrategyRequest(form: CompositeStrategyForm): CompositeStrategy {
  return {
    score: compositeScoreRequest(form),
    zscore_bars: Number(form.zscoreBars),
    entry: form.entry.trim(),
    exit: form.exit.trim(),
  };
}

export function compositeWalkForwardForm(request?: WalkForwardRequest | null): WalkForwardForm {
  const grid = { zscore_bars: "10, 25, 50, 100" };
  if (request) grid.zscore_bars = (request.grid.zscore_bars ?? []).join(", ");
  return {
    enabled: Boolean(request),
    trainBars: String(request?.train_bars ?? 300),
    testBars: String(request?.test_bars ?? 100),
    objective: request?.objective ?? "sharpe" as const,
    grid,
  };
}

function FieldError({ message }: { message: string | null }) {
  return message
    ? <span className="block text-[10px] normal-case tracking-normal text-[var(--negative)]">{message}</span>
    : null;
}

export function CompositeScoreFields({
  form,
  onChange,
  issues = [],
  walkForwardEnabled,
  prefix = "composite",
}: {
  form: CompositeScoreForm;
  onChange: (form: CompositeScoreForm) => void;
  issues?: ContractIssue[];
  walkForwardEnabled: boolean;
  prefix?: string;
}) {
  const { t } = useI18n();
  const error = (column: string) => {
    const found = issues.find((entry) => entry.column === column);
    return found ? tError(t, found.message) : null;
  };
  const componentError = (index: number) => {
    const found = issues.find((entry) => entry.column === `${prefix}.components.${index}`);
    return found ? tError(t, found.message) : null;
  };
  const updateComponent = (index: number, value: Partial<CompositeComponentForm>) => {
    onChange({
      ...form,
      components: form.components.map((component, row) => row === index ? { ...component, ...value } : component),
    });
  };

  return (
    <div className="space-y-3" data-testid="composite-score-fields">
      <div className="space-y-2">
        {form.components.map((component, index) => (
          <div key={index} className="space-y-1 rounded border border-[var(--border)] p-2">
            <div className="space-y-2">
              <label className="min-w-0 space-y-1 text-meta text-[var(--text-muted)]">
                {t("composite.feature")}
                <select
                  value={component.feature}
                  onChange={(event) => updateComponent(index, { feature: event.target.value as StudyFeatureName })}
                  className="h-9 w-full min-w-0 rounded border border-[var(--border)] bg-[var(--surface)] px-1 text-sm"
                  aria-label={t("composite.feature")}
                >
                  {FEATURES.map((feature) => (
                    <option key={feature} value={feature}>{t(`rotation.feature.${feature}` as MessageKey)}</option>
                  ))}
                </select>
              </label>
              <div className="grid grid-cols-2 gap-2">
                <label className="space-y-1 text-meta text-[var(--text-muted)]">
                  {t("common.period")}
                  <Input
                    value={component.period}
                    onChange={(event) => updateComponent(index, { period: event.target.value })}
                    inputMode="numeric"
                    aria-label={t("common.period")}
                  />
                </label>
                <label className="min-w-0 space-y-1 text-meta text-[var(--text-muted)]">
                  {t("rotation.direction")}
                  <select
                    value={component.direction}
                    onChange={(event) => updateComponent(index, { direction: event.target.value as CompositeComponent["direction"] })}
                    className="h-9 w-full rounded border border-[var(--border)] bg-[var(--surface)] px-1 text-sm"
                    aria-label={t("rotation.direction")}
                  >
                    <option value="high">{t("rotation.direction.high")}</option>
                    <option value="low">{t("rotation.direction.low")}</option>
                  </select>
                </label>
              </div>
            </div>
            <div className="flex items-center justify-between gap-2">
              <FieldError message={componentError(index)} />
              <button
                type="button"
                disabled={form.components.length <= 1}
                onClick={() => onChange({
                  ...form,
                  components: form.components.filter((_, row) => row !== index),
                })}
                className="shrink-0 text-meta text-[var(--text-muted)] hover:text-[var(--negative)] disabled:opacity-40"
                aria-label={t("composite.removeComponent", { index: index + 1 })}
              >
                {t("composite.remove")}
              </button>
            </div>
          </div>
        ))}
        <div className="flex items-center justify-between gap-2">
          <FieldError message={error(`${prefix}.components`)} />
          <button
            type="button"
            disabled={form.components.length >= 6}
            onClick={() => onChange({ ...form, components: [...form.components, { ...DEFAULT_COMPONENT }] })}
            className="rounded border border-[var(--border)] px-2 py-1 text-meta text-[var(--text-muted)] hover:text-[var(--text)] disabled:opacity-40"
          >
            {t("composite.addComponent")}
          </button>
        </div>
      </div>
      <div className="grid grid-cols-2 gap-2">
        <label className="space-y-1 text-meta text-[var(--text-muted)]">
          {t("composite.weighting")}
          <select
            value={form.weighting}
            onChange={(event) => onChange({ ...form, weighting: event.target.value as CompositeScoreForm["weighting"] })}
            className="h-9 w-full rounded border border-[var(--border)] bg-[var(--surface)] px-2 text-sm"
          >
            <option value="equal">{t("composite.weighting.equal")}</option>
            <option value="ic" disabled={!walkForwardEnabled}>{t("composite.weighting.ic")}</option>
          </select>
          <FieldError message={error(`${prefix}.weighting`)} />
        </label>
        <label className="space-y-1 text-meta text-[var(--text-muted)]">
          {t("composite.icHorizon")}
          <Input
            value={form.icHorizon}
            onChange={(event) => onChange({ ...form, icHorizon: event.target.value })}
            inputMode="numeric"
          />
          <FieldError message={error(`${prefix}.ic_horizon`)} />
        </label>
      </div>
    </div>
  );
}

export function CompositeCard({ report }: { report: CompositeReport }) {
  const { t, locale } = useI18n();
  const feature = (component: CompositeComponent) =>
    `${t(`rotation.feature.${component.feature}` as MessageKey)} ${component.period} · ${t(`rotation.direction.${component.direction}` as MessageKey)}`;
  return (
    <Card data-testid="composite-report">
      <CardHeader className="pb-3">
        <CardTitle>{t("composite.reportTitle")}</CardTitle>
        <CardDescription>
          {t(`composite.weighting.${report.weighting}` as MessageKey)} · {t(`composite.mode.${report.mode}` as MessageKey)}
          {" · "}{t("composite.icHorizon")}: {report.ic_horizon}
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="text-meta uppercase text-[var(--text-muted)]">
              <tr>
                <th className="py-1 text-left font-medium">{t("composite.component")}</th>
                <th className="py-1 text-right font-medium">{t("composite.weight")}</th>
              </tr>
            </thead>
            <tbody>
              {report.components.map((component, index) => (
                <tr key={`${component.feature}-${component.period}`} className="border-t border-[var(--border)]">
                  <td className="py-1">{feature(component)}</td>
                  <td className="py-1 text-right font-mono">{report.weights[index] ?? "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {report.folds?.length ? (
          <div className="overflow-x-auto">
            <div className="mb-1 text-meta uppercase text-[var(--text-muted)]">{t("composite.foldWeights")}</div>
            <table className="w-full text-sm">
              <thead className="text-meta uppercase text-[var(--text-muted)]">
                <tr>
                  <th className="py-1 text-left font-medium">{t("composite.testStart")}</th>
                  <th className="py-1 text-left font-medium">{t("composite.component")}</th>
                  <th className="py-1 text-right font-medium">{t("composite.ic")}</th>
                  <th className="py-1 text-right font-medium">{t("composite.weight")}</th>
                </tr>
              </thead>
              <tbody>
                {report.folds.map((fold) => report.components.map((component, index) => (
                  <tr key={`${fold.test_start}-${component.feature}-${component.period}`} className="border-t border-[var(--border)]">
                    <td className="whitespace-nowrap py-1 font-mono text-meta">{new Intl.DateTimeFormat(locale).format(fold.test_start * 1000)}</td>
                    <td className="py-1">{feature(component)}</td>
                    <td className="py-1 text-right font-mono">{fold.ics[index] ?? "—"}</td>
                    <td className="py-1 text-right font-mono">{fold.weights[index] ?? "—"}</td>
                  </tr>
                )))}
              </tbody>
            </table>
          </div>
        ) : null}
      </CardContent>
    </Card>
  );
}
