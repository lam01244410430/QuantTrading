"use client";

import { useCallback, useEffect, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { useI18n } from "@/components/locale-provider";
import { tError, tStatus, type Translate } from "@/lib/i18n/translate";
import type { LagPercentiles, StreamDeadLetter, StreamHealth } from "@/lib/types";

const REFRESH_MS = 30_000;

export function formatLag(value: number | null) {
  return value === null ? "–" : `${value.toFixed(value < 10 ? 2 : 0)}s`;
}

export function streamState(health: StreamHealth) {
  if (!health.collector.connected) {
    // No heartbeat ever and no tracked series: the opt-in collector was never started.
    const { live, backfilling, gap, stale } = health.series;
    return health.collector.heartbeat_age_seconds === null && health.collector.last_message_age_seconds === null
      && live + backfilling + gap + stale === 0 ? "not_running" : "offline";
  }
  const { gap, stale } = health.series;
  if (gap + stale > 0 || health.dead_letters > 0 || health.redis.over_max_entries) return "degraded";
  return health.series.backfilling > 0 ? "backfilling" : "live";
}

export function deadLetterLine(t: Translate, item: StreamDeadLetter) {
  return t("stream.deadLetterDetail", {
    group: item.consumer_group, error: item.error_code, deliveries: item.deliveries,
    message: item.message_id, time: item.recorded_at.slice(0, 19).replace("T", " ") + "Z",
  });
}

function LagRow({ label, lag }: { label: string; lag: LagPercentiles }) {
  return (
    <tr className="border-t border-[var(--border)]">
      <th scope="row" className="py-1.5 pr-4 text-left font-normal text-[var(--text-muted)]">{label}</th>
      {[lag.p50, lag.p95, lag.p99].map((value, index) => (
        <td key={index} className="py-1.5 pr-4 text-right font-mono">{formatLag(value)}</td>
      ))}
      <td className="py-1.5 text-right font-mono text-[var(--text-muted)]">{lag.samples}</td>
    </tr>
  );
}

export function StreamHealthPanel() {
  const { t } = useI18n();
  const [health, setHealth] = useState<StreamHealth | null>(null);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      const response = await fetch("/api/ops/stream-health", { cache: "no-store" });
      const body = await response.json();
      if (!response.ok || !body.ok) throw new Error(body.error ?? "Stream health unavailable");
      setHealth(body.health as StreamHealth);
      setError(null);
    } catch (caught) {
      setError(tError(t, caught instanceof Error ? caught.message : "Stream health unavailable"));
    }
  }, []);

  useEffect(() => {
    void refresh();
    const timer = window.setInterval(() => void refresh(), REFRESH_MS);
    return () => window.clearInterval(timer);
  }, [refresh]);

  const pending = health?.redis.groups.reduce((total, group) => total + group.pending, 0) ?? 0;
  return (
    <Card>
      <CardHeader className="flex flex-row items-center justify-between gap-3">
        <CardTitle>{t("stream.title")}</CardTitle>
        {health ? <Badge>{tStatus(t, streamState(health)).toUpperCase()}</Badge> : null}
      </CardHeader>
      <CardContent className="space-y-3 text-sm">
        {error ? <p role="alert" className="text-negative">{error}</p> : null}
        {!health && !error ? <p className="text-[var(--text-muted)]">{t("stream.loading")}</p> : null}
        {health ? <>
          {streamState(health) === "not_running"
            ? <p className="text-[var(--text-muted)]">{t("stream.notRunning")}</p> : null}
          <p className="font-mono text-meta text-[var(--text-muted)]">
            {t("stream.summary", { stream: health.stream, live: health.series.live, backfilling: health.series.backfilling, gap: health.series.gap, stale: health.series.stale, reconnects: health.collector.reconnects, repaired: health.collector.bars_repaired, unpublished: health.outbox.unpublished, pending, dead: health.dead_letters })}
          </p>
          <table className="w-full max-w-xl text-meta">
            <thead>
              <tr className="text-[var(--text-muted)]">
                <th scope="col" className="pb-1 text-left font-medium">{t("stream.lag")}</th>
                <th scope="col" className="pb-1 pr-4 text-right font-medium">p50</th>
                <th scope="col" className="pb-1 pr-4 text-right font-medium">p95</th>
                <th scope="col" className="pb-1 pr-4 text-right font-medium">p99</th>
                <th scope="col" className="pb-1 text-right font-medium">{t("stream.events")}</th>
              </tr>
            </thead>
            <tbody>
              <LagRow label={t("stream.closeToPersisted")} lag={health.lag_seconds.close_to_persisted} />
              <LagRow label={t("stream.relay")} lag={health.lag_seconds.relay} />
              <LagRow label={t("stream.consumer")} lag={health.lag_seconds.consumer} />
            </tbody>
          </table>
          {health.recent_dead_letters.length ? (
            <div>
              <p className="font-medium text-negative">{t("stream.recentDeadLetters")}</p>
              <ul className="font-mono text-meta">
                {health.recent_dead_letters.map((item) => (
                  <li key={`${item.consumer_group}:${item.message_id}`}>{deadLetterLine(t, item)}</li>
                ))}
              </ul>
            </div>
          ) : null}
          {health.series.not_live.length ? (
            <p className="font-mono text-meta">
              {t("stream.notLive")} {health.series.not_live.map((item) => `${item.symbol} ${item.timeframe} (${item.status})`).join(", ")}
            </p>
          ) : null}
        </> : null}
      </CardContent>
    </Card>
  );
}
