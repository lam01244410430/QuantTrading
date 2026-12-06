"use client";

import * as React from "react";
import { Input } from "@/components/ui/input";
import { useI18n } from "@/components/locale-provider";
import type { Translate } from "@/lib/i18n/translate";
import type { BacktestRequest, HistoryCoverage, Interval } from "@/lib/types";

export type DateRangeForm = { enabled: boolean; start: string; end: string };

const day = (seconds: number) => new Date(seconds * 1000).toISOString().slice(0, 10);

/** Whole UTC days: the range starts at 00:00 of `start` and ends after the last bar of `end`. */
export function dateRangeForm(request?: Pick<BacktestRequest, "start_time" | "end_time"> | null): DateRangeForm {
  const start = request?.start_time ?? null;
  const end = request?.end_time ?? null;
  if (start === null || end === null) return { enabled: false, start: "", end: "" };
  return { enabled: true, start: day(start), end: day(end - 1) };
}

export function dateRangeRequest(form: DateRangeForm): { start_time: number; end_time: number } {
  const seconds = (value: string) => Date.parse(`${value}T00:00:00Z`) / 1000;
  return { start_time: seconds(form.start), end_time: seconds(form.end) + 86400 };
}

export function coverageText(coverage: HistoryCoverage, t: Translate): string {
  const text = t("range.coverage", {
    first: day(coverage.first_time), last: day(coverage.last_time), bars: coverage.bars.toLocaleString("en-US"),
  });
  return coverage.missing_bars > 0 ? `${text} ${t("range.missing", { count: coverage.missing_bars })}` : text;
}

export function DateRangeFields({
  form,
  onChange,
  symbol,
  interval,
}: {
  form: DateRangeForm;
  onChange: (form: DateRangeForm) => void;
  symbol: string;
  interval: Interval;
}) {
  const { t } = useI18n();
  const [stored, setStored] = React.useState<{ key: string; coverage: HistoryCoverage | null } | null>(null);
  const key = `${symbol}:${interval}`;
  React.useEffect(() => {
    if (!form.enabled) return;
    const controller = new AbortController();
    fetch(`/api/candles/coverage?symbol=${symbol}&interval=${interval}`, { cache: "no-store", signal: controller.signal })
      .then((response) => response.json())
      .then((payload: { ok?: boolean; coverage?: HistoryCoverage }) => {
        setStored({ key: `${symbol}:${interval}`, coverage: payload.ok && payload.coverage ? payload.coverage : null });
      })
      .catch(() => undefined);
    return () => controller.abort();
  }, [form.enabled, symbol, interval]);
  const coverage = stored?.key === key ? stored.coverage : undefined;

  return (
    <div className="space-y-2 rounded border border-[var(--border)] p-2">
      <label className="flex items-center gap-2 text-meta font-medium text-[var(--text-muted)]">
        <input
          type="checkbox"
          checked={form.enabled}
          onChange={(event) => onChange({ ...form, enabled: event.target.checked })}
        />
        {t("range.enable")}
      </label>
      {form.enabled ? (
        <>
          <div className="grid grid-cols-2 gap-2">
            <label className="space-y-1 text-meta text-[var(--text-muted)]">
              {t("range.start")}
              <Input type="date" value={form.start} onChange={(event) => onChange({ ...form, start: event.target.value })} />
            </label>
            <label className="space-y-1 text-meta text-[var(--text-muted)]">
              {t("range.end")}
              <Input type="date" value={form.end} onChange={(event) => onChange({ ...form, end: event.target.value })} />
            </label>
          </div>
          <p className="text-meta text-[var(--text-muted)]" data-testid="history-coverage">
            {coverage ? coverageText(coverage, t) : coverage === null ? t("range.none") : t("range.loading")}
          </p>
        </>
      ) : (
        <p className="text-meta text-[var(--text-muted)]">{t("range.default")}</p>
      )}
    </div>
  );
}
