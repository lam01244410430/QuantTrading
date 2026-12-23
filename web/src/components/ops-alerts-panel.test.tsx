import { describe as suite, expect, it } from "vitest";
import { describe, formatAge, unrecorded } from "@/components/ops-alerts-panel";
import { translator } from "@/lib/i18n/translate";
import type { OpsAlert, OpsCheck } from "@/lib/types";

const t = translator("en");
const collector: OpsCheck = {
  key: "collector.heartbeat", kind: "telemetry", severity: "warning",
  detail: { heartbeat_age_seconds: null, candles_fresh: true, limit_seconds: 180 },
};
const worker: OpsCheck = {
  key: "worker.heartbeat", kind: "process", severity: "critical", detail: { heartbeat_age_seconds: 600, limit_seconds: 180 },
};
const recorded: OpsAlert = {
  ...collector, status: "open", opened_at: "2026-12-21T07:00:00Z", last_seen_at: "2026-12-21T08:00:00Z",
  resolved_at: null, reopen_count: 0,
};

suite("ops alerts panel", () => {
  it("says whether a lost collector heartbeat is telemetry or data loss", () => {
    expect(describe(t, collector)).toContain("no data is missing");
    expect(describe(t, { ...collector, kind: "data", severity: "critical" })).toContain("real data loss");
    expect(describe(t, worker)).toBe("Worker cron has not run for 10m: no market sync, order matching or bot decisions.");
    expect(describe(t, {
      ...worker, severity: "warning", detail: { heartbeat_age_seconds: null, heartbeat_missing: true, limit_seconds: 180 },
    })).toBe("Worker cron has never written a heartbeat on this Redis: cron liveness is unproven.");
    expect(describe(t, {
      key: "backup.heartbeat", kind: "process", severity: "critical",
      detail: { heartbeat_age_seconds: 129_600, heartbeat_missing: false, limit_seconds: 129_600 },
    })).toBe("No successful backup heartbeat for 36h: disaster recovery is unprotected.");
    expect(describe(t, {
      key: "backup.heartbeat", kind: "process", severity: "warning",
      detail: { heartbeat_age_seconds: null, heartbeat_missing: true, limit_seconds: 129_600 },
    })).toBe("Backup is configured but has never written a success heartbeat on this Redis: recovery is unproven.");
    expect(describe(t, {
      key: "candles.stale.4h", kind: "data", severity: "critical",
      detail: { timeframe: "4h", symbols: ["BTCUSDT", "ETHUSDT"], grace_seconds: 600 },
    })).toBe("4h candles stale beyond 10m: BTCUSDT, ETHUSDT.");
    expect(describe(t, {
      key: "bot.decision_overdue.x", kind: "decisions", severity: "critical",
      detail: { bot: "J1 4h", symbol: "BTCUSDT", interval: "4h", newest_open: "2026-12-21T04:00:00+00:00" },
    })).toBe("Bot J1 4h (BTCUSDT 4h) has not decided on the 2026-12-21 04:00Z candle.");
    expect(describe(t, {
      key: "stream.consumer_lag", kind: "telemetry", severity: "warning",
      detail: { consumer_group: "paper-bots", consumer_lag: 501, consumer_pending: 12, entries: 30000 },
    })).toBe("Stream consumer group paper-bots lag is 501 entries with 12 pending; Redis holds 30000 entries.");
    expect(describe(t, {
      key: "stream.outbox_backlog", kind: "telemetry", severity: "warning",
      detail: { outbox_unpublished: 101, oldest_unpublished_age_seconds: 400 },
    })).toBe("Candle outbox has 101 unpublished rows; oldest is 7m old.");
    expect(describe(t, {
      key: "stream.dead_letters.paper-bots", kind: "process", severity: "critical",
      detail: { dead_letter_group: "paper-bots", dead_letter_count: 2 },
    })).toBe("Stream consumer paper-bots has 2 dead-lettered events that were permanently skipped.");
    expect(describe(t, { key: "future.check", kind: "process", severity: "critical", detail: {} }))
      .toBe("Operations check future.check is failing.");
  });

  it("formats heartbeat ages and flags checks no sweep recorded", () => {
    expect(formatAge(t, null)).toBe("never seen");
    expect(formatAge(t, 90)).toBe("90s");
    expect(formatAge(t, 7200)).toBe("2h");
    expect(unrecorded({ checked_at: "", checks: [collector, worker], alerts: [recorded] })).toEqual([worker]);
    expect(unrecorded({ checked_at: "", checks: [collector], alerts: [{ ...recorded, status: "resolved", resolved_at: "x" }] }))
      .toEqual([collector]);
  });
});
