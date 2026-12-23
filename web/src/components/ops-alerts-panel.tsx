"use client";

import { useCallback, useEffect, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { useI18n } from "@/components/locale-provider";
import { useAccountEvents } from "@/lib/account-events";
import { tError, type Translate } from "@/lib/i18n/translate";
import type { OpsAlert, OpsAlertReport, OpsCheck } from "@/lib/types";

const REFRESH_MS = 30_000;

export function formatAge(t: Translate, seconds: unknown) {
  if (typeof seconds !== "number") return t("ops.never");
  if (seconds < 120) return `${Math.round(seconds)}s`;
  if (seconds < 7200) return `${Math.round(seconds / 60)}m`;
  return `${Math.round(seconds / 3600)}h`;
}

function minutes(seconds: unknown) {
  return typeof seconds === "number" ? `${Math.round(seconds / 60)}m` : "–";
}

function shortTime(value: unknown) {
  return typeof value === "string" ? value.slice(0, 16).replace("T", " ") + "Z" : "–";
}

/** One sentence per check; the kind says whether data is actually missing. */
export function describe(t: Translate, check: OpsCheck) {
  const d = check.detail;
  if (check.key === "collector.heartbeat") {
    return t(check.kind === "telemetry" ? "ops.collectorTelemetry" : "ops.collectorData", { age: formatAge(t, d.heartbeat_age_seconds) });
  }
  if (check.key === "worker.heartbeat") {
    return d.heartbeat_missing
      ? t("ops.workerMissing")
      : t("ops.worker", { age: formatAge(t, d.heartbeat_age_seconds) });
  }
  if (check.key === "backup.heartbeat") {
    return d.heartbeat_missing
      ? t("ops.backupMissing")
      : t("ops.backup", { age: formatAge(t, d.heartbeat_age_seconds) });
  }
  if (check.key.startsWith("candles.stale.")) {
    return t("ops.candles", {
      timeframe: String(d.timeframe), grace: minutes(d.grace_seconds),
      symbols: Array.isArray(d.symbols) ? d.symbols.join(", ") : "",
    });
  }
  if (check.key === "stream.consumer_lag") {
    return t("ops.streamConsumerLag", {
      group: String(d.consumer_group ?? "candle-monitor"),
      lag: Number(d.consumer_lag ?? 0), pending: Number(d.consumer_pending ?? 0), entries: Number(d.entries ?? 0),
    });
  }
  if (check.key === "stream.outbox_backlog") {
    return t("ops.streamOutboxBacklog", {
      count: Number(d.outbox_unpublished ?? 0), age: formatAge(t, d.oldest_unpublished_age_seconds),
    });
  }
  if (check.key.startsWith("stream.dead_letters.")) {
    return t("ops.streamDeadLetters", {
      group: String(d.dead_letter_group ?? "unknown"), count: Number(d.dead_letter_count ?? 0),
    });
  }
  if (check.key.startsWith("bot.decision_overdue.")) {
    const bot = { bot: String(d.bot), symbol: String(d.symbol), interval: String(d.interval) };
    return d.series_gap ? t("ops.decisionsGap", bot) : t("ops.decisions", { ...bot, newest: shortTime(d.newest_open) });
  }
  return t("ops.unknown", { key: check.key });
}

/** Live checks that no sweep has recorded yet mean nothing is left running to record them. */
export function unrecorded(report: OpsAlertReport) {
  const open = new Set(report.alerts.filter((alert) => alert.status === "open").map((alert) => alert.key));
  return report.checks.filter((check) => !open.has(check.key));
}

function AlertRow({ t, alert }: { t: Translate; alert: OpsAlert | OpsCheck }) {
  const recorded = "status" in alert;
  const resolved = recorded && alert.status === "resolved";
  return (
    <li className="flex flex-wrap items-start gap-2 border-t border-[var(--border)] py-2">
      <Badge variant={resolved ? "positive" : alert.severity === "critical" ? "negative" : "warning"}>
        {t(`ops.kind.${alert.kind}`)}
      </Badge>
      <span className="min-w-0 flex-1">{describe(t, alert)}</span>
      {recorded ? (
        <span className="font-mono text-meta text-[var(--text-muted)]">
          {resolved ? t("ops.recoveredAt", { time: shortTime(alert.resolved_at) }) : t("ops.since", { time: shortTime(alert.opened_at) })}
          {alert.reopen_count ? ` · ${t("ops.reopened", { count: alert.reopen_count })}` : ""}
        </span>
      ) : null}
    </li>
  );
}

export function OpsAlertsPanel() {
  const { t } = useI18n();
  const [report, setReport] = useState<OpsAlertReport | null>(null);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      const response = await fetch("/api/ops/alerts", { cache: "no-store" });
      const body = await response.json();
      if (!response.ok || !body.ok) throw new Error(body.error ?? "Ops alerts unavailable");
      setReport(body.report as OpsAlertReport);
      setError(null);
    } catch (caught) {
      setError(tError(t, caught instanceof Error ? caught.message : "Ops alerts unavailable"));
    }
  }, []);

  useEffect(() => {
    void refresh();
    const timer = window.setInterval(() => void refresh(), REFRESH_MS);
    return () => window.clearInterval(timer);
  }, [refresh]);
  const onEvent = useCallback((type: string) => { if (type === "ops.alert" || type === "ready") void refresh(); }, [refresh]);
  useAccountEvents(onEvent);

  const open = report?.alerts.filter((alert) => alert.status === "open") ?? [];
  const resolved = report?.alerts.filter((alert) => alert.status === "resolved") ?? [];
  const pending = report ? unrecorded(report) : [];
  const critical = [...open, ...pending].some((alert) => alert.severity === "critical");
  return (
    <Card>
      <CardHeader className="flex flex-row items-center justify-between gap-3">
        <CardTitle>{t("ops.title")}</CardTitle>
        {report ? (
          <Badge variant={critical ? "negative" : open.length + pending.length ? "warning" : "positive"}>
            {open.length + pending.length ? `${open.length + pending.length} ${t("ops.open")}` : "OK"}
          </Badge>
        ) : null}
      </CardHeader>
      <CardContent className="space-y-2 text-sm">
        {error ? <p role="alert" className="text-negative">{error}</p> : null}
        {!report && !error ? <p className="text-[var(--text-muted)]">{t("ops.loading")}</p> : null}
        {report && !open.length && !pending.length ? <p className="text-[var(--text-muted)]">{t("ops.allClear")}</p> : null}
        {open.length ? <ul>{open.map((alert) => <AlertRow key={alert.key} t={t} alert={alert} />)}</ul> : null}
        {pending.length ? <>
          <p role="alert" className="text-meta text-negative">{t("ops.unrecorded")}</p>
          <ul>{pending.map((check) => <AlertRow key={check.key} t={t} alert={check} />)}</ul>
        </> : null}
        {resolved.length ? <>
          <p className="text-meta text-[var(--text-muted)]">{t("ops.resolved")}</p>
          <ul>{resolved.map((alert) => <AlertRow key={alert.key} t={t} alert={alert} />)}</ul>
        </> : null}
      </CardContent>
    </Card>
  );
}
