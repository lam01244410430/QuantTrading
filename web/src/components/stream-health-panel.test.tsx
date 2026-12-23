import { describe, expect, it } from "vitest";
import { deadLetterLine, formatLag, streamState } from "@/components/stream-health-panel";
import { translator } from "@/lib/i18n/translate";
import type { StreamHealth } from "@/lib/types";

const lag = { p50: null, p95: null, p99: null, samples: 0 };
const base: StreamHealth = {
  stream: "qt:candles:binance:spot",
  collector: {
    connected: true, alive: true, heartbeat_age_seconds: 3, last_message_age_seconds: 1, reconnects: 0, bars_repaired: 0,
  },
  series: { live: 60, backfilling: 0, gap: 0, stale: 0, not_live: [] },
  lag_seconds: { close_to_persisted: lag, relay: lag, consumer: lag },
  outbox: { unpublished: 0, oldest_unpublished_age_seconds: null },
  redis: { entries: 0, over_max_entries: false, groups: [] },
  dead_letters: 0,
  recent_dead_letters: [],
};

const t = translator("en");

describe("stream health panel", () => {
  it("describes a dead-lettered event for remediation", () => {
    expect(deadLetterLine(t, {
      consumer_group: "paper-bots", message_id: "1766-0", event_id: null,
      error_code: "invalid_event_payload", deliveries: 3, recorded_at: "2026-12-23T02:03:04Z",
    })).toBe("paper-bots · invalid_event_payload · 3 deliveries · 1766-0 · 2026-12-23 02:03:04Z");
  });

  it("formats missing and measured lag", () => {
    expect(formatLag(null)).toBe("–");
    expect(formatLag(0.123)).toBe("0.12s");
    expect(formatLag(42.6)).toBe("43s");
  });

  it("derives the stream state, with gaps taking priority over backfilling", () => {
    expect(streamState(base)).toBe("live");
    expect(streamState({ ...base, series: { ...base.series, backfilling: 2 } })).toBe("backfilling");
    expect(streamState({ ...base, series: { ...base.series, backfilling: 2, gap: 1 } })).toBe("degraded");
    expect(streamState({ ...base, collector: { ...base.collector, connected: false } })).toBe("offline");
    expect(streamState({ ...base, series: { ...base.series, live: 50, stale: 10 } })).toBe("degraded");
    // Production on 2026-12-21: rows left by an earlier collector, nothing in this Redis.
    expect(streamState({
      ...base,
      collector: { ...base.collector, connected: false, alive: false, heartbeat_age_seconds: null, last_message_age_seconds: null },
      series: { ...base.series, live: 10, stale: 50 },
    })).toBe("offline");
    expect(streamState({
      ...base,
      collector: { ...base.collector, connected: false, alive: false, heartbeat_age_seconds: null, last_message_age_seconds: null },
      series: { ...base.series, live: 0, backfilling: 0, gap: 0 },
    })).toBe("not_running");
  });
});
