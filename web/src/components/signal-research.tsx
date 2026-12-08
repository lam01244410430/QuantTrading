"use client";

import * as React from "react";
import { useRouter } from "next/navigation";
import { Clock, FlaskConical, RefreshCw } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { DateRangeFields, dateRangeForm, dateRangeRequest, type DateRangeForm } from "@/components/backtest-range";
import { Input } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { COIN_SYMBOLS } from "@/lib/contract";
import { formatUtcSeconds } from "@/lib/format";
import { validateStudyRequest } from "@/lib/study-contract";
import { useI18n } from "@/components/locale-provider";
import { tStatus, type MessageKey, type Translate } from "@/lib/i18n/translate";
import type { ContractIssue, Interval, StudyDetail, StudyFeatureName, StudyRequest, StudyRun } from "@/lib/types";

const COINS = [
  "BTCUSDT", "ETHUSDT", "BNBUSDT", "SOLUSDT", "XRPUSDT",
  "DOGEUSDT", "ADAUSDT", "TRXUSDT", "LINKUSDT", "AVAXUSDT",
].filter((symbol) => COIN_SYMBOLS.has(symbol));
const FEATURE_OPTIONS: { name: StudyFeatureName; period: number }[] = [
  { name: "momentum", period: 20 },
  { name: "vol_adj_momentum", period: 20 },
  { name: "volatility", period: 20 },
  { name: "ma_gap", period: 20 },
  { name: "rsi", period: 14 },
  { name: "range_position", period: 20 },
  { name: "volume_ratio", period: 20 },
  { name: "atr_share", period: 14 },
  { name: "taker_buy_ratio", period: 20 },
  { name: "funding_rate", period: 32 },
];
const FEATURE_DEFAULTS = FEATURE_OPTIONS.slice(0, 8);

function statusVariant(status: StudyRun["status"]): "default" | "positive" | "negative" | "warning" {
  if (status === "succeeded") return "positive";
  if (status === "failed") return "negative";
  return "warning";
}

function serverError(error: string | null | undefined, t: Translate): string {
  if (error === "Study queue unavailable") return t("signalResearch.errors.queue_unavailable");
  if (error && ["data_gap", "insufficient_data", "job_timeout", "job_expired", "queue_unavailable"].includes(error)) {
    return t(`signalResearch.errors.${error}` as MessageKey);
  }
  return t("signalResearch.errors.failed");
}

function issueFor(issues: ContractIssue[], field: string): string | null {
  return issues.find((issue) => issue.column === field)?.message ?? null;
}

function fieldText(key: string, t: Translate): string {
  return t(`signalResearch.validation.${key}` as MessageKey);
}

export function SignalResearch() {
  const router = useRouter();
  const { t } = useI18n();
  const [symbols, setSymbols] = React.useState<string[]>(COINS);
  const [interval, setInterval] = React.useState<Interval>("1d");
  const [dateRange, setDateRange] = React.useState<DateRangeForm>(dateRangeForm());
  const [enabledFeatures, setEnabledFeatures] = React.useState<StudyFeatureName[]>(
    FEATURE_DEFAULTS.map((feature) => feature.name)
  );
  const [periods, setPeriods] = React.useState<Record<StudyFeatureName, string>>(
    Object.fromEntries(FEATURE_OPTIONS.map((feature) => [feature.name, String(feature.period)])) as Record<StudyFeatureName, string>
  );
  const [horizons, setHorizons] = React.useState("1, 5, 20");
  const [splitPct, setSplitPct] = React.useState("70");
  const [studies, setStudies] = React.useState<StudyRun[]>([]);
  const [selectedId, setSelectedId] = React.useState<string | null>(null);
  const [selected, setSelected] = React.useState<StudyDetail | null>(null);
  const [issues, setIssues] = React.useState<ContractIssue[]>([]);
  const [errorMessage, setErrorMessage] = React.useState<string | null>(null);
  const [loading, setLoading] = React.useState(false);
  const selectedIdRef = React.useRef<string | null>(null);

  React.useEffect(() => {
    selectedIdRef.current = selectedId;
  }, [selectedId]);

  const refreshStudies = React.useCallback(async () => {
    const response = await fetch("/api/studies?limit=20", { cache: "no-store" });
    if (response.status === 401) {
      router.refresh();
      return;
    }
    if (!response.ok) return;
    const payload = (await response.json().catch(() => ({}))) as { ok?: boolean; studies?: StudyRun[] };
    if (!payload.ok || !Array.isArray(payload.studies)) return;
    setStudies(payload.studies);
    const currentId = selectedIdRef.current ?? payload.studies[0]?.id ?? null;
    if (!selectedIdRef.current && currentId) setSelectedId(currentId);
    if (currentId && payload.studies.some((study) => study.id === currentId)) {
      const detailResponse = await fetch(`/api/studies/${encodeURIComponent(currentId)}`, { cache: "no-store" });
      if (detailResponse.status === 401) {
        router.refresh();
        return;
      }
      const detailPayload = (await detailResponse.json().catch(() => ({}))) as { ok?: boolean; study?: StudyDetail };
      if (detailResponse.ok && detailPayload.ok && detailPayload.study) setSelected(detailPayload.study);
    }
  }, [router]);

  React.useEffect(() => {
    void refreshStudies();
  }, [refreshStudies]);

  React.useEffect(() => {
    if (!studies.some((study) => study.status === "queued" || study.status === "running")) return;
    const timer = window.setInterval(() => void refreshStudies(), 1800);
    return () => window.clearInterval(timer);
  }, [refreshStudies, studies]);

  async function selectStudy(study: StudyRun) {
    setSelectedId(study.id);
    setSelected({ ...study, result: null, error: null });
    const response = await fetch(`/api/studies/${encodeURIComponent(study.id)}`, { cache: "no-store" });
    if (response.status === 401) {
      router.refresh();
      return;
    }
    const payload = (await response.json().catch(() => ({}))) as { ok?: boolean; study?: StudyDetail };
    if (response.ok && payload.ok && payload.study) setSelected(payload.study);
  }

  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setErrorMessage(null);
    setIssues([]);
    const selectedFeatures = FEATURE_OPTIONS
      .filter((feature) => enabledFeatures.includes(feature.name))
      .map((feature) => ({ name: feature.name, period: Number(periods[feature.name]) }));
    const horizonTokens = horizons.split(",").map((value) => value.trim());
    const parsedHorizons = horizonTokens.every(Boolean) ? horizonTokens.map(Number) : [];
    let range: { start_time: number; end_time: number } | Record<string, never> = {};
    if (dateRange.enabled) {
      range = dateRangeRequest(dateRange);
    }
    const candidate = {
      symbols,
      interval,
      ...range,
      features: selectedFeatures,
      horizons: parsedHorizons,
      split_pct: Number(splitPct),
    };
    const validation = validateStudyRequest(candidate);
    if (!validation.valid || !validation.request) {
      setIssues(validation.issues);
      return;
    }

    setLoading(true);
    try {
      const response = await fetch("/api/studies", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(validation.request satisfies StudyRequest),
      });
      if (response.status === 401) {
        router.refresh();
        return;
      }
      const payload = (await response.json().catch(() => ({}))) as {
        ok?: boolean;
        study?: StudyRun;
        error?: string;
        errors?: ContractIssue[];
      };
      if (!response.ok || !payload.ok || !payload.study) {
        if (Array.isArray(payload.errors)) setIssues(payload.errors);
        setErrorMessage(serverError(payload.error, t));
        return;
      }
      setStudies((current) => [payload.study!, ...current.filter((item) => item.id !== payload.study!.id)]);
      setSelectedId(payload.study.id);
      setSelected({ ...payload.study, result: null, error: null });
      void refreshStudies();
    } catch {
      setErrorMessage(t("signalResearch.errors.network"));
    } finally {
      setLoading(false);
    }
  }

  const selectedStatus = selected?.status;
  const active = selectedStatus === "queued" || selectedStatus === "running";
  const result = selected?.result;

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-title font-semibold text-[var(--text)]">{t("signalResearch.title")}</h1>
        <p className="mt-1 text-meta text-[var(--text-muted)]">{t("signalResearch.description")}</p>
      </div>
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
        <aside className="xl:col-span-4">
          <Card>
            <CardHeader className="pb-3">
              <CardTitle className="inline-flex items-center gap-2">
                <FlaskConical className="h-4 w-4" />
                {t("signalResearch.newStudy")}
              </CardTitle>
              <CardDescription>{t("signalResearch.studyDescription")}</CardDescription>
            </CardHeader>
            <CardContent>
              <form className="space-y-4" onSubmit={submit}>
                <fieldset className="space-y-2">
                  <legend className="mb-2 text-meta font-medium uppercase tracking-wider text-[var(--text-muted)]">
                    {t("signalResearch.coins")}
                  </legend>
                  <div className="flex flex-wrap gap-1.5">
                    {COINS.map((coin) => {
                      const checked = symbols.includes(coin);
                      return (
                        <button
                          key={coin}
                          type="button"
                          aria-pressed={checked}
                          onClick={() => setSymbols((current) => checked
                            ? current.filter((item) => item !== coin)
                            : [...current, coin])}
                          className={`rounded border px-2 py-1 font-mono text-xs transition-colors ${
                            checked
                              ? "border-accent bg-accent/10 text-accent"
                              : "border-border-strong bg-surface text-text-muted hover:bg-surface-subtle"
                          }`}
                        >
                          {coin.replace("USDT", "")}
                        </button>
                      );
                    })}
                  </div>
                  {issueFor(issues, "symbols") ? (
                    <p className="text-meta text-negative">{fieldText("symbols", t)}</p>
                  ) : null}
                </fieldset>

                <label className="block space-y-1.5 text-meta font-medium uppercase tracking-wider text-[var(--text-muted)]">
                  {t("signalResearch.interval")}
                  <select
                    className="flex h-9 w-full rounded border border-border-strong bg-surface px-3 py-1.5 text-sm normal-case text-text focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent"
                    value={interval}
                    onChange={(event) => setInterval(event.target.value as Interval)}
                  >
                    {(["15m", "1h", "4h", "1d"] as const).map((value) => <option key={value}>{value}</option>)}
                  </select>
                </label>
                <DateRangeFields
                  form={dateRange}
                  onChange={setDateRange}
                  symbol={symbols[0] ?? COINS[0]}
                  interval={interval}
                />
                {issueFor(issues, "date_range") ? (
                  <p className="text-meta text-negative">{fieldText("dateRange", t)}</p>
                ) : null}

                <fieldset className="space-y-2">
                  <legend className="mb-2 text-meta font-medium uppercase tracking-wider text-[var(--text-muted)]">
                    {t("signalResearch.features")}
                  </legend>
                  <div className="space-y-2">
                    {FEATURE_OPTIONS.map(({ name }) => (
                      <div key={name} className="grid grid-cols-[minmax(0,1fr)_6.5rem] items-center gap-3">
                        <label className="flex min-w-0 items-center gap-2 text-meta text-[var(--text)]">
                          <input
                            type="checkbox"
                            checked={enabledFeatures.includes(name)}
                            onChange={(event) => setEnabledFeatures((current) => event.target.checked
                              ? [...current, name]
                              : current.filter((item) => item !== name))}
                          />
                          <span className="truncate">{t(`signalResearch.feature.${name}` as MessageKey)}</span>
                        </label>
                        <Input
                          aria-label={t("signalResearch.period")}
                          aria-invalid={Boolean(issueFor(issues, `features.${name}.period`))}
                          inputMode="numeric"
                          value={periods[name]}
                          onChange={(event) => setPeriods((current) => ({ ...current, [name]: event.target.value }))}
                        />
                        {issueFor(issues, `features.${name}.period`) ? (
                          <p className="col-span-2 text-meta text-negative">{fieldText("period", t)}</p>
                        ) : null}
                      </div>
                    ))}
                  </div>
                  {issueFor(issues, "features") || issues.some((issue) => issue.column.startsWith("features.")) ? (
                    <p className="text-meta text-negative">{fieldText("features", t)}</p>
                  ) : null}
                </fieldset>

                <div className="grid grid-cols-2 gap-3">
                  <label className="space-y-1.5 text-meta font-medium uppercase tracking-wider text-[var(--text-muted)]">
                    {t("signalResearch.horizons")}
                    <Input value={horizons} onChange={(event) => setHorizons(event.target.value)} />
                    {issueFor(issues, "horizons") ? (
                      <span className="block normal-case tracking-normal text-negative">{fieldText("horizons", t)}</span>
                    ) : null}
                  </label>
                  <label className="space-y-1.5 text-meta font-medium uppercase tracking-wider text-[var(--text-muted)]">
                    {t("signalResearch.split")}
                    <Input
                      inputMode="numeric"
                      value={splitPct}
                      onChange={(event) => setSplitPct(event.target.value)}
                    />
                    {issueFor(issues, "split_pct") ? (
                      <span className="block normal-case tracking-normal text-negative">{fieldText("split", t)}</span>
                    ) : null}
                  </label>
                </div>
                {issueFor(issues, "request") ? (
                  <p className="text-meta text-negative">{fieldText("budget", t)}</p>
                ) : null}
                {errorMessage ? (
                  <p role="alert" className="rounded border border-negative bg-negative-bg px-3 py-2 text-meta text-negative">
                    {errorMessage}
                  </p>
                ) : null}
                <Button className="w-full" type="submit" disabled={loading}>
                  {loading ? t("common.submitting") : t("signalResearch.create")}
                </Button>
              </form>
            </CardContent>
          </Card>
        </aside>

        <section className="space-y-4 xl:col-span-8">
          <Card>
            <CardHeader className="pb-3">
              <div className="flex items-center justify-between gap-2">
                <CardTitle>{t("signalResearch.recentStudies")}</CardTitle>
                <span className="font-mono text-meta text-[var(--text-muted)]">{studies.length}</span>
              </div>
              <CardDescription>{t("signalResearch.newestFirst")}</CardDescription>
            </CardHeader>
            <CardContent className="p-0">
              {studies.length === 0 ? (
                <div className="px-5 py-6 text-center text-meta text-[var(--text-muted)]">
                  {t("signalResearch.noStudies")}
                </div>
              ) : (
                <ul className="divide-y divide-[var(--border)]">
                  {studies.map((study) => (
                    <li key={study.id}>
                      <button
                        type="button"
                        onClick={() => void selectStudy(study)}
                        className={`w-full px-5 py-3 text-left transition-colors hover:bg-surface-subtle ${
                          selectedId === study.id ? "bg-surface-subtle" : ""
                        }`}
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-mono text-meta font-medium text-[var(--text)]">
                            {study.request.symbols.length} · {study.request.interval} · {study.request.features.length} {t("signalResearch.featuresShort")}
                          </span>
                          <Badge variant={statusVariant(study.status)}>{tStatus(t, study.status)}</Badge>
                        </div>
                        <div className="mt-1 flex items-center justify-end text-meta text-[var(--text-muted)]">
                          <span className="inline-flex items-center gap-1 font-mono">
                            <Clock className="h-3 w-3" />
                            {study.created_at.slice(0, 19).replace("T", " ")}
                          </span>
                        </div>
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </CardContent>
          </Card>
          {active && selected ? (
            <div className="flex items-center justify-between rounded border border-[var(--warning)] bg-[var(--warning-bg)] px-4 py-3 text-meta text-[var(--warning)]">
              <span className="inline-flex items-center gap-2 font-medium">
                <RefreshCw className="h-3.5 w-3.5 animate-spin" />
                {t("signalResearch.progress", { id: selected.id.slice(0, 8), status: tStatus(t, selected.status) })}
              </span>
              <Button variant="outline" size="sm" onClick={() => void refreshStudies()}>
                {t("signalResearch.refresh")}
              </Button>
            </div>
          ) : null}
        </section>
      </div>
      <section>
        <div className="space-y-4">
          {result ? (
            <>
              <Card>
                <CardHeader>
                  <CardTitle>{t("signalResearch.reportTitle")}</CardTitle>
                  <CardDescription>
                    {t("signalResearch.reportSummary", {
                      bars: result.bars,
                      split: formatUtcSeconds(result.split_time, selected?.request.interval ?? interval),
                      tests: result.tests,
                      symbols: result.symbols,
                    })}
                  </CardDescription>
                  <p className="text-meta text-[var(--text-muted)]">{t("signalResearch.icExplanation")}</p>
                </CardHeader>
              </Card>
              <Card>
                <CardContent className="p-0">
                  <Table className="min-w-[1050px]">
                    <TableHeader>
                      <TableRow>
                        <TableHead>{t("signalResearch.column.feature")}</TableHead>
                        <TableHead>{t("signalResearch.column.horizon")}</TableHead>
                        <TableHead>{t("signalResearch.column.mode")}</TableHead>
                        <TableHead>{t("signalResearch.column.isIc")}</TableHead>
                        <TableHead>{t("signalResearch.column.isT")}</TableHead>
                        <TableHead>{t("signalResearch.column.q")}</TableHead>
                        <TableHead>{t("signalResearch.column.oosIc")}</TableHead>
                        <TableHead>{t("signalResearch.column.oosT")}</TableHead>
                        <TableHead>{t("signalResearch.column.oosSpread")}</TableHead>
                        <TableHead>{t("signalResearch.column.verdict")}</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {result.rows.map((row, index) => (
                        <TableRow key={`${row.feature}-${row.period}-${row.horizon}-${row.mode}-${index}`}>
                          <TableCell className="whitespace-nowrap font-medium">
                            {t(`signalResearch.feature.${row.feature}` as MessageKey)} ({row.period})
                          </TableCell>
                          <TableCell className="font-mono">{row.horizon}</TableCell>
                          <TableCell className="whitespace-nowrap">{t(`signalResearch.mode.${row.mode}` as MessageKey)}</TableCell>
                          <TableCell className="font-mono">{row.in_sample.ic ?? "—"}</TableCell>
                          <TableCell className="font-mono">{row.in_sample.t_stat ?? "—"}</TableCell>
                          <TableCell className="font-mono">{row.q_value ?? "—"}</TableCell>
                          <TableCell className="font-mono">{row.out_of_sample.ic ?? "—"}</TableCell>
                          <TableCell className="font-mono">{row.out_of_sample.t_stat ?? "—"}</TableCell>
                          <TableCell className="font-mono">{row.out_of_sample.spread_pct ?? "—"}</TableCell>
                          <TableCell>
                            <Badge variant={row.verdict === "confirmed" ? "positive" : row.verdict === "in_sample_only" ? "warning" : "default"}>
                              {t(`signalResearch.verdict.${row.verdict}` as MessageKey)}
                            </Badge>
                          </TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </CardContent>
              </Card>
            </>
          ) : selected?.status === "failed" ? (
            <Card>
              <CardContent className="pt-5">
                <p className="text-meta text-negative">{serverError(selected.error, t)}</p>
              </CardContent>
            </Card>
          ) : selected ? (
            <Card>
              <CardContent className="pt-5 text-meta text-[var(--text-muted)]">
                {t("signalResearch.awaitingReport")}
              </CardContent>
            </Card>
          ) : (
            <Card>
              <CardContent className="pt-8 text-center text-meta text-[var(--text-muted)]">
                {t("signalResearch.selectStudy")}
              </CardContent>
            </Card>
          )}
        </div>
      </section>
    </div>
  );
}
