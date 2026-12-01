"use client";

import { useCallback, useEffect, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import type { LagPercentiles, StreamHealth } from "@/lib/types";

const REFRESH_MS = 30_000;

export function formatLag(value: number | null) {
  return value === null ? "–" : `${value.toFixed(value < 10 ? 2 : 0)}s`;
}

export function streamState(health: StreamHealth) {
  if (!health.collector.connected) return "offline";
  if (health.series.gap > 0 || health.dead_letters > 0 || health.redis.over_max_entries) return "degraded";
  return health.series.backfilling > 0 ? "backfilling" : "live";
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
      setError(caught instanceof Error ? caught.message : "Stream health unavailable");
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
        <CardTitle>Market stream health</CardTitle>
        {health ? <Badge>{streamState(health).toUpperCase()}</Badge> : null}
      </CardHeader>
      <CardContent className="space-y-3 text-sm">
        {error ? <p role="alert" className="text-negative">{error}</p> : null}
        {!health && !error ? <p className="text-[var(--text-muted)]">Loading stream health…</p> : null}
        {health ? <>
          <p className="font-mono text-meta text-[var(--text-muted)]">
            {health.stream} · series {health.series.live} live / {health.series.backfilling} backfilling / {health.series.gap} gap
            {" "}· reconnects {health.collector.reconnects} · repaired bars {health.collector.bars_repaired}
            {" "}· unpublished {health.outbox.unpublished} · pending {pending} · dead letters {health.dead_letters}
          </p>
          <table className="w-full max-w-xl text-meta">
            <thead>
              <tr className="text-[var(--text-muted)]">
                <th scope="col" className="pb-1 text-left font-medium">Lag (24h)</th>
                <th scope="col" className="pb-1 pr-4 text-right font-medium">p50</th>
                <th scope="col" className="pb-1 pr-4 text-right font-medium">p95</th>
                <th scope="col" className="pb-1 pr-4 text-right font-medium">p99</th>
                <th scope="col" className="pb-1 text-right font-medium">Events</th>
              </tr>
            </thead>
            <tbody>
              <LagRow label="Close → persisted" lag={health.lag_seconds.close_to_persisted} />
              <LagRow label="Relay" lag={health.lag_seconds.relay} />
              <LagRow label="Consumer" lag={health.lag_seconds.consumer} />
            </tbody>
          </table>
          {health.series.not_live.length ? (
            <p className="font-mono text-meta">
              Not live: {health.series.not_live.map((item) => `${item.symbol} ${item.timeframe} (${item.status})`).join(", ")}
            </p>
          ) : null}
        </> : null}
      </CardContent>
    </Card>
  );
}
