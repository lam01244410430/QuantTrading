import { describe, expect, it } from "vitest";
import { formatLag, streamState } from "@/components/stream-health-panel";
import type { StreamHealth } from "@/lib/types";

const lag = { p50: null, p95: null, p99: null, samples: 0 };
const base: StreamHealth = {
  stream: "qt:candles:binance:spot",
  collector: { connected: true, last_message_age_seconds: 1, reconnects: 0, bars_repaired: 0 },
  series: { live: 60, backfilling: 0, gap: 0, not_live: [] },
  lag_seconds: { close_to_persisted: lag, relay: lag, consumer: lag },
  outbox: { unpublished: 0, oldest_unpublished_age_seconds: null },
  redis: { entries: 0, over_max_entries: false, groups: [] },
  dead_letters: 0,
};

describe("stream health panel", () => {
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
    expect(streamState({
      ...base,
      collector: { ...base.collector, connected: false, last_message_age_seconds: null },
      series: { ...base.series, live: 0, backfilling: 0, gap: 0 },
    })).toBe("not_running");
  });
});
