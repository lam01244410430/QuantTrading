"use client";

import * as React from "react";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { CompositeScoreFields, compositeScoreForm, compositeScoreRequest } from "@/components/composite";
import { useI18n } from "@/components/locale-provider";
import type { WalkForwardForm } from "@/components/walk-forward";
import { COIN_SYMBOLS } from "@/lib/contract";
import type { MessageKey } from "@/lib/i18n/translate";
import type {
  BacktestCoinSymbol,
  BacktestRequest,
  ContractIssue,
  RotationReport,
  RotationRequest,
  StudyFeatureName,
  WalkForwardRequest,
} from "@/lib/types";

const DEFAULT_COINS: BacktestCoinSymbol[] = ["BTCUSDT", "ETHUSDT", "BNBUSDT", "SOLUSDT", "XRPUSDT"];
export const ROTATION_FEATURES: StudyFeatureName[] = [
  "momentum", "volatility", "vol_adj_momentum", "ma_gap", "rsi", "range_position", "volume_ratio",
  "atr_share", "taker_buy_ratio", "funding_rate",
];
const SIGNED_FEATURES = new Set<StudyFeatureName>(["momentum", "vol_adj_momentum", "ma_gap"]);

export interface RotationForm {
  symbols: BacktestCoinSymbol[];
  feature: StudyFeatureName | "composite";
  period: string;
  direction: "high" | "low";
  topK: string;
  rebalanceBars: string;
  weighting: RotationRequest["weighting"];
  absoluteFilter: boolean;
  regimeSma: string;
  composite: ReturnType<typeof compositeScoreForm>;
}

export function rotationForm(
  request?: BacktestRequest | null,
  symbol: string = "BTCUSDT",
): RotationForm {
  const rotation = request?.rotation;
  if (rotation) {
    return {
      symbols: rotation.symbols,
      feature: rotation.feature,
      period: String(rotation.period ?? 20),
      direction: rotation.direction,
      topK: String(rotation.top_k),
      rebalanceBars: String(rotation.rebalance_bars),
      weighting: rotation.weighting,
      absoluteFilter: rotation.absolute_filter,
      regimeSma: rotation.regime_sma == null ? "" : String(rotation.regime_sma),
      composite: compositeScoreForm(rotation.composite),
    };
  }
  const runSymbol = COIN_SYMBOLS.has(symbol) ? symbol as BacktestCoinSymbol : "BTCUSDT";
  return {
    symbols: [runSymbol, ...DEFAULT_COINS.filter((coin) => coin !== runSymbol)],
    feature: "momentum",
    period: "20",
    direction: "high",
    topK: "2",
    rebalanceBars: "7",
    weighting: "equal",
    absoluteFilter: false,
    regimeSma: "",
    composite: compositeScoreForm(),
  };
}

export function rotationForSymbol(form: RotationForm, symbol: string): RotationForm {
  if (!COIN_SYMBOLS.has(symbol)) return form;
  const runSymbol = symbol as BacktestCoinSymbol;
  return {
    ...form,
    symbols: [runSymbol, ...form.symbols.filter((coin) => coin !== runSymbol)],
  };
}

export function rotationRequest(form: RotationForm, symbol: string): RotationRequest {
  const runSymbol = symbol as BacktestCoinSymbol;
  const symbols = [runSymbol, ...form.symbols.filter((coin) => coin !== runSymbol)];
  const common = {
    symbols,
    top_k: Number(form.topK),
    rebalance_bars: Number(form.rebalanceBars),
    weighting: form.weighting,
    direction: form.feature === "composite" ? "high" as const : form.direction,
    absolute_filter: form.feature === "composite" ? false : form.absoluteFilter,
    ...(form.symbols.includes("BTCUSDT") && form.regimeSma.trim()
      ? { regime_sma: Number(form.regimeSma) }
      : {}),
  };
  return form.feature === "composite"
    ? { ...common, feature: "composite", composite: compositeScoreRequest(form.composite) }
    : { ...common, feature: form.feature, period: Number(form.period) };
}

export function rotationWalkForwardForm(
  request?: WalkForwardRequest | null,
  feature: RotationForm["feature"] = "momentum",
): WalkForwardForm {
  const grid: Record<string, string> = feature === "composite"
    ? { top_k: "1, 2", rebalance_bars: "3, 7, 14" }
    : { period: "10, 20, 50", top_k: "1, 2", rebalance_bars: "3, 7, 14" };
  if (request) {
    for (const name of Object.keys(grid)) grid[name] = (request.grid[name] ?? []).join(", ");
  }
  return {
    enabled: Boolean(request),
    trainBars: String(request?.train_bars ?? 300),
    testBars: String(request?.test_bars ?? 100),
    objective: request?.objective ?? "sharpe" as const,
    grid,
  };
}

function issueText(issues: ContractIssue[], field: string, t: (key: MessageKey) => string): string | null {
  const found = issues.some((entry) => entry.column === `rotation.${field}`);
  return found ? t(`rotation.validation.${field}` as MessageKey) : null;
}

function FieldError({ value }: { value: string | null }) {
  return value ? <span className="block text-[10px] normal-case tracking-normal text-[var(--negative)]">{value}</span> : null;
}

export function RotationFields({
  form,
  onChange,
  symbol,
  issues = [],
  walkForwardEnabled,
}: {
  form: RotationForm;
  onChange: (form: RotationForm) => void;
  symbol: string;
  issues?: ContractIssue[];
  walkForwardEnabled: boolean;
}) {
  const { t } = useI18n();
  const selected = form.symbols.filter((coin) => coin !== symbol);
  const coinOrder = [symbol, ...[...COIN_SYMBOLS].filter((coin) => coin !== symbol)];
  const update = (field: Partial<RotationForm>) => onChange({ ...form, ...field });
  const error = (field: string) => issueText(issues, field, t);
  const hasBtc = form.symbols.includes("BTCUSDT");
  return (
    <fieldset className="space-y-3 rounded border border-[var(--border)] p-3" data-testid="rotation-fields">
      <legend className="px-1 text-meta font-medium uppercase tracking-wider text-[var(--text-muted)]">
        {t("rotation.legend")}
      </legend>
      <div>
        <div className="mb-1 text-meta font-medium text-[var(--text-muted)]">{t("rotation.symbols")}</div>
        <div className="flex flex-wrap gap-1">
          {coinOrder.map((coin) => {
            const picked = coin === symbol || selected.includes(coin as BacktestCoinSymbol);
            return (
              <button
                key={coin}
                type="button"
                aria-pressed={picked}
                disabled={coin === symbol}
                onClick={() => {
                  const next = picked
                    ? selected.filter((other) => other !== coin)
                    : [...selected, coin as BacktestCoinSymbol];
                  update({ symbols: [symbol as BacktestCoinSymbol, ...next] });
                }}
                className={`rounded border px-1.5 py-0.5 font-mono text-[11px] ${
                  picked
                    ? "border-[var(--accent)] bg-[var(--accent)] text-[var(--bg)]"
                    : "border-[var(--border)] text-[var(--text-muted)] hover:text-[var(--text)]"
                } disabled:cursor-default`}
              >
                {coin.replace("USDT", "")}
              </button>
            );
          })}
        </div>
        <FieldError value={error("symbols")} />
      </div>
      <div className="grid grid-cols-2 gap-2">
        <label className="col-span-2 min-w-0 space-y-1 text-meta text-[var(--text-muted)]">
          {t("rotation.feature")}
          <select
            value={form.feature}
            onChange={(event) => {
              const feature = event.target.value as RotationForm["feature"];
              update({
                feature,
                absoluteFilter: feature !== "composite" && SIGNED_FEATURES.has(feature) && form.absoluteFilter,
              });
            }}
            className="h-9 w-full min-w-0 rounded border border-[var(--border)] bg-[var(--surface)] px-2 text-sm"
          >
            {ROTATION_FEATURES.map((feature) => (
              <option key={feature} value={feature}>{t(`rotation.feature.${feature}` as MessageKey)}</option>
            ))}
            <option value="composite">{t("rotation.feature.composite")}</option>
          </select>
          <FieldError value={error("feature")} />
        </label>
        {form.feature === "composite" ? (
          <div className="col-span-2">
            <CompositeScoreFields
              form={form.composite}
              onChange={(composite) => update({ composite })}
              issues={issues}
              walkForwardEnabled={walkForwardEnabled}
              prefix="rotation.composite"
            />
          </div>
        ) : (
          <label className="space-y-1 text-meta text-[var(--text-muted)]">
            {t("common.period")}
            <Input value={form.period} onChange={(event) => update({ period: event.target.value })} inputMode="numeric" />
            <FieldError value={error("period")} />
          </label>
        )}
      </div>
      <div className="grid grid-cols-2 gap-2">
        {form.feature !== "composite" ? (
          <label className="space-y-1 text-meta text-[var(--text-muted)]">
            {t("rotation.direction")}
            <select
              value={form.direction}
              onChange={(event) => update({ direction: event.target.value as RotationForm["direction"] })}
              className="h-9 w-full rounded border border-[var(--border)] bg-[var(--surface)] px-2 text-sm"
            >
              <option value="high">{t("rotation.direction.high")}</option>
              <option value="low">{t("rotation.direction.low")}</option>
            </select>
            <FieldError value={error("direction")} />
          </label>
        ) : null}
        <label className="space-y-1 text-meta text-[var(--text-muted)]">
          {t("rotation.topK")}
          <Input value={form.topK} onChange={(event) => update({ topK: event.target.value })} inputMode="numeric" />
          <FieldError value={error("top_k")} />
        </label>
      </div>
      <div className="grid grid-cols-2 gap-2">
        <label className="space-y-1 text-meta text-[var(--text-muted)]">
          {t("rotation.rebalanceBars")}
          <Input
            value={form.rebalanceBars}
            onChange={(event) => update({ rebalanceBars: event.target.value })}
            inputMode="numeric"
          />
          <FieldError value={error("rebalance_bars")} />
        </label>
        <label className="space-y-1 text-meta text-[var(--text-muted)]">
          {t("rotation.weighting")}
          <select
            value={form.weighting}
            onChange={(event) => update({ weighting: event.target.value as RotationForm["weighting"] })}
            className="h-9 w-full rounded border border-[var(--border)] bg-[var(--surface)] px-2 text-sm"
          >
            <option value="equal">{t("rotation.weighting.equal")}</option>
            <option value="inverse_volatility">{t("rotation.weighting.inverseVolatility")}</option>
          </select>
          <FieldError value={error("weighting")} />
        </label>
      </div>
      {form.feature !== "composite" ? (
        <label className="flex items-start gap-2 text-meta text-[var(--text-muted)]">
          <input
            type="checkbox"
            checked={form.absoluteFilter}
            disabled={!SIGNED_FEATURES.has(form.feature)}
            onChange={(event) => update({ absoluteFilter: event.target.checked })}
            className="mt-0.5"
          />
          <span>
            {t(form.direction === "high" ? "rotation.absoluteFilter" : "rotation.absoluteFilterLow")}
            <FieldError value={error("absolute_filter")} />
          </span>
        </label>
      ) : null}
      {hasBtc ? (
        <label className="block space-y-1 text-meta text-[var(--text-muted)]">
          {t("rotation.regimeSma")}
          <Input
            value={form.regimeSma}
            onChange={(event) => update({ regimeSma: event.target.value })}
            inputMode="numeric"
            placeholder={t("rotation.off")}
          />
          <FieldError value={error("regime_sma")} />
        </label>
      ) : null}
    </fieldset>
  );
}

export function RotationCard({
  report,
  request,
}: {
  report: RotationReport;
  request: RotationRequest;
}) {
  const { t } = useI18n();
  const maximum = Math.max(1, ...request.symbols.map((symbol) => report.held_rebalances[symbol] ?? 0));
  const composite = report.feature === "composite";
  const cells: [string, string][] = [
    [t("rotation.feature"), composite
      ? `${t("rotation.feature.composite")} ${request.composite?.components.length ?? "—"}`
      : `${t(`rotation.feature.${report.feature}` as MessageKey)} ${report.period ?? "—"}`],
    ...(!composite ? [
      [t("rotation.direction"), t(`rotation.direction.${report.direction}` as MessageKey)],
    ] as [string, string][] : []),
    [t("rotation.topK"), String(report.top_k)],
    [t("rotation.rebalanceBars"), String(request.rebalance_bars)],
    [t("rotation.weighting"), t(`rotation.weighting.${request.weighting === "equal" ? "equal" : "inverseVolatility"}` as MessageKey)],
    ...(composite ? [
      [t("composite.weighting"), t(`composite.weighting.${request.composite?.weighting ?? "equal"}` as MessageKey)],
      [t("composite.icHorizon"), request.composite ? String(request.composite.ic_horizon) : "—"],
    ] as [string, string][] : [
      [
        t(report.direction === "high" ? "rotation.absoluteFilter" : "rotation.absoluteFilterLow"),
        report.absolute_filter ? t("rotation.on") : t("rotation.off"),
      ],
    ] as [string, string][]),
    [t("rotation.regimeSma"), report.regime_sma === null ? t("rotation.off") : String(report.regime_sma)],
    [t("rotation.decisions"), report.decisions == null ? "—" : String(report.decisions)],
    [t("rotation.averageHoldings"), report.average_holdings],
    [t("rotation.cashRebalances"), String(report.cash_rebalances)],
  ];
  return (
    <Card data-testid="rotation-report">
      <CardHeader className="pb-3">
        <CardTitle>{t("rotation.reportTitle")}</CardTitle>
        <CardDescription>{t("rotation.lastSelection")}:{" "}
          {report.last_selection.length
            ? report.last_selection.map((symbol) => symbol.replace("USDT", "")).join(", ")
            : t("rotation.cash")}
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
          {cells.map(([label, value]) => (
            <div key={label} className="rounded border border-[var(--border)] p-2">
              <div className="text-meta uppercase text-[var(--text-muted)]">{label}</div>
              <div className="mt-1 font-mono text-sm font-semibold">{value}</div>
            </div>
          ))}
        </div>
        <div className="space-y-2" data-testid="rotation-held-counts">
          <div className="text-meta uppercase text-[var(--text-muted)]">{t("rotation.heldRebalances")}</div>
          {request.symbols.map((symbol) => {
            const count = report.held_rebalances[symbol] ?? 0;
            return (
              <div key={symbol} className="grid grid-cols-[3rem_1fr_3rem] items-center gap-2 font-mono text-meta">
                <span>{symbol.replace("USDT", "")}</span>
                <div className="h-2 overflow-hidden rounded bg-surface-subtle">
                  <div className="h-full bg-[var(--accent)]" style={{ width: `${count / maximum * 100}%` }} />
                </div>
                <span className="text-right">{count}</span>
              </div>
            );
          })}
        </div>
      </CardContent>
    </Card>
  );
}
