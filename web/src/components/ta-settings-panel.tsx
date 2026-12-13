"use client";

import * as React from "react";
import type { Translate } from "@/lib/i18n/translate";
import {
  applyPreset, matchingPreset, type TaPreset, type TaSettings,
} from "@/lib/ta-settings";

/** Line colors shared by the chart overlays and the header legend. */
export const TA_LINE_COLORS = {
  ema: ["#D97706", "#2563EB", "#9333EA"],
  sma: ["#707A8A", "#1E2329", "#0E7490"],
  bollinger: "#2563EB",
  vwap: "#DB2777",
  ichimoku: { tenkan: "#2563EB", kijun: "#DC2626", senkouA: "#0ECB81", senkouB: "#F6465D", chikou: "#9333EA" },
  rsi: "#9333EA",
  macd: "#2563EB",
  macdSignal: "#D97706",
  stochasticK: "#2563EB",
  stochasticD: "#D97706",
  atr: "#0E7490",
  fibonacci: "#B45309",
  pivot: "#707A8A",
} as const;

function NumInput({
  value, min, max, step, ariaLabel, onCommit,
}: {
  value: number;
  min: number;
  max: number;
  step?: number;
  ariaLabel: string;
  onCommit: (value: number) => void;
}) {
  const [text, setText] = React.useState(String(value));
  React.useEffect(() => setText(String(value)), [value]);
  const commit = () => {
    const parsed = Number(text);
    if (Number.isFinite(parsed) && text.trim() !== "") {
      onCommit(Math.min(max, Math.max(min, step ? parsed : Math.round(parsed))));
    } else {
      setText(String(value));
    }
  };
  return (
    <input
      className="h-6 w-12 shrink-0 rounded border border-[var(--border-strong)] bg-[var(--surface)] px-1 text-center font-mono text-xs text-[var(--text)]"
      inputMode="decimal"
      aria-label={ariaLabel}
      value={text}
      onChange={(event) => setText(event.target.value)}
      onBlur={commit}
      onKeyDown={(event) => {
        if (event.key === "Enter") (event.target as HTMLInputElement).blur();
      }}
    />
  );
}

function Row({
  label, checked, onToggle, children, indent,
}: {
  label: string;
  checked?: boolean;
  onToggle?: (on: boolean) => void;
  children?: React.ReactNode;
  indent?: boolean;
}) {
  return (
    <div className={`flex items-center gap-2 py-1 text-[13px] ${indent ? "pl-6" : ""}`}>
      {onToggle && (
        <input
          type="checkbox"
          className="h-4 w-4 shrink-0 accent-[#B45309]"
          aria-label={label}
          checked={checked}
          onChange={(event) => onToggle(event.target.checked)}
        />
      )}
      <span className="min-w-0 flex-1">{label}</span>
      {children}
    </div>
  );
}

function Group({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div className="mt-3">
      <div className="mb-1 text-[10px] font-medium uppercase tracking-wider text-[var(--text-muted)]">{title}</div>
      {children}
    </div>
  );
}

export function TaSettingsPanel({
  settings, onChange, t, candleCount,
}: {
  settings: TaSettings;
  onChange: (next: TaSettings) => void;
  t: Translate;
  /** Loaded candle count: period inputs clamp to it so a period can always plot. */
  candleCount: number;
}) {
  const maxPeriod = Math.max(2, Math.min(500, candleCount));
  const activePreset = matchingPreset(settings);
  const patch = (next: Partial<TaSettings>) => onChange({ ...settings, ...next });
  const periodInputs = (
    label: string,
    periods: [number, number, number],
    commit: (periods: [number, number, number]) => void,
  ) =>
    periods.map((period, index) => (
      <NumInput
        key={index}
        value={period}
        min={2}
        max={maxPeriod}
        ariaLabel={`${label} ${index + 1}`}
        onCommit={(value) => {
          const next = [...periods] as [number, number, number];
          next[index] = value;
          commit(next);
        }}
      />
    ));

  return (
    <div className="w-[300px] max-w-[calc(100vw-2rem)] rounded-lg border border-[var(--border-strong)] bg-[var(--surface)] p-3.5 shadow-xl">
      <div className="text-[13px] font-semibold text-[var(--text)]">{t("chart.ta.title")}</div>
      <div className="mb-2.5 text-[11px] text-[var(--text-muted)]">{t("chart.ta.subtitle")}</div>
      <div className="flex gap-1.5">
        {(["simple", "trader", "full"] as TaPreset[]).map((preset) => (
          <button
            key={preset}
            type="button"
            aria-pressed={activePreset === preset}
            onClick={() => onChange(applyPreset(settings, preset))}
            className={`flex-1 rounded border px-2 py-1 text-xs font-medium ${
              activePreset === preset
                ? "border-[#B45309] text-[#B45309]"
                : "border-[var(--border-strong)] text-[var(--text-muted)] hover:text-[var(--text)]"
            }`}
          >
            {t(`chart.ta.preset.${preset}`)}
          </button>
        ))}
      </div>

      <Group title={t("chart.ta.group.trend")}>
        <Row label={t("chart.ta.ema")} checked={settings.ema.on}
          onToggle={(on) => patch({ ema: { ...settings.ema, on } })}>
          {periodInputs(t("chart.ta.ema"), settings.ema.periods, (periods) => patch({ ema: { ...settings.ema, periods } }))}
        </Row>
        <Row label={t("chart.ta.sma")} checked={settings.sma.on}
          onToggle={(on) => patch({ sma: { ...settings.sma, on } })}>
          {periodInputs(t("chart.ta.sma"), settings.sma.periods, (periods) => patch({ sma: { ...settings.sma, periods } }))}
        </Row>
        <Row label={t("chart.ta.bollinger")} checked={settings.bollinger.on}
          onToggle={(on) => patch({ bollinger: { ...settings.bollinger, on } })}>
          <NumInput value={settings.bollinger.period} min={2} max={maxPeriod} ariaLabel={t("chart.ta.bollinger")}
            onCommit={(period) => patch({ bollinger: { ...settings.bollinger, period } })} />
          <NumInput value={settings.bollinger.mult} min={0.5} max={5} step={0.5} ariaLabel={`${t("chart.ta.bollinger")} σ`}
            onCommit={(mult) => patch({ bollinger: { ...settings.bollinger, mult } })} />
        </Row>
        <Row label={t("chart.ta.vwap")} checked={settings.vwap.on}
          onToggle={(on) => patch({ vwap: { on } })} />
        <Row label={t("chart.ta.ichimoku")} checked={settings.ichimoku.on}
          onToggle={(on) => patch({ ichimoku: { on } })} />
      </Group>

      <Group title={t("chart.ta.group.sr")}>
        <Row label={t("chart.ta.srAuto")} checked={settings.sr.on}
          onToggle={(on) => patch({ sr: { ...settings.sr, on } })} />
        <Row label={t("chart.ta.srLevels")} indent>
          <NumInput value={settings.sr.levels} min={1} max={6} ariaLabel={t("chart.ta.srLevels")}
            onCommit={(levels) => patch({ sr: { ...settings.sr, levels } })} />
        </Row>
        <Row label={t("chart.ta.srSensitivity")} indent>
          <NumInput value={settings.sr.sensitivity} min={2} max={20} ariaLabel={t("chart.ta.srSensitivity")}
            onCommit={(sensitivity) => patch({ sr: { ...settings.sr, sensitivity } })} />
        </Row>
        <Row label={t("chart.ta.fibonacci")} checked={settings.fibonacci.on}
          onToggle={(on) => patch({ fibonacci: { on } })} />
        <Row label={t("chart.ta.pivot")} checked={settings.pivot.on}
          onToggle={(on) => patch({ pivot: { on } })} />
      </Group>

      <Group title={t("chart.ta.group.momentum")}>
        <Row label={t("chart.ta.rsi")} checked={settings.rsi.on}
          onToggle={(on) => patch({ rsi: { ...settings.rsi, on } })}>
          <NumInput value={settings.rsi.period} min={2} max={Math.max(2, maxPeriod - 1)} ariaLabel={t("chart.ta.rsi")}
            onCommit={(period) => patch({ rsi: { ...settings.rsi, period } })} />
        </Row>
        <Row label={t("chart.ta.macd")} checked={settings.macd.on}
          onToggle={(on) => patch({ macd: { ...settings.macd, on } })}>
          {(["fast", "slow", "signal"] as const).map((key) => (
            <NumInput key={key} value={settings.macd[key]} min={2} max={maxPeriod}
              ariaLabel={`${t("chart.ta.macd")} ${key}`}
              onCommit={(value) => patch({ macd: { ...settings.macd, [key]: value } })} />
          ))}
        </Row>
        <Row label={t("chart.ta.stochastic")} checked={settings.stochastic.on}
          onToggle={(on) => patch({ stochastic: { ...settings.stochastic, on } })}>
          <NumInput value={settings.stochastic.period} min={2} max={maxPeriod} ariaLabel={t("chart.ta.stochastic")}
            onCommit={(period) => patch({ stochastic: { ...settings.stochastic, period } })} />
        </Row>
        <Row label={t("chart.ta.atr")} checked={settings.atr.on}
          onToggle={(on) => patch({ atr: { ...settings.atr, on } })}>
          <NumInput value={settings.atr.period} min={2} max={maxPeriod} ariaLabel={t("chart.ta.atr")}
            onCommit={(period) => patch({ atr: { ...settings.atr, period } })} />
        </Row>
      </Group>

      <Group title={t("chart.ta.group.other")}>
        <Row label={t("chart.ta.volume")} checked={settings.volume.on}
          onToggle={(on) => patch({ volume: { on } })} />
        <Row label={t("chart.ta.maDeviation")} checked={settings.maDeviation.on}
          onToggle={(on) => patch({ maDeviation: { on } })} />
      </Group>
    </div>
  );
}
