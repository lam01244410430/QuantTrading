import { describe, expect, it } from "vitest";
import { selectSandboxRows } from "@/components/trade/sandbox-activity";

describe("sandbox trading tabs", () => {
  it("counts and displays only activity for the chart symbol", () => {
    const snapshot = {
      activity: {
        orders: [{ symbol: "BTCUSDT", status: "partially_filled" }, { symbol: "ETHUSDT", status: "new" },
          { symbol: "ETHUSDT", status: "filled" }],
        fills: [{ symbol: "ETHUSDT" }],
      },
      training: {
        pending_orders: [{ symbol: "ETHUSDT" }], order_history: [{ symbol: "BTCUSDT" }],
        recent_fills: [{ symbol: "ETHUSDT" }], positions: [{ symbol: "ETHUSDT" }],
      },
    } as Parameters<typeof selectSandboxRows>[0];
    const btc = selectSandboxRows(snapshot, "BTCUSDT");
    expect(btc.open).toHaveLength(1);
    expect(btc.trainingHistory).toHaveLength(1);
    expect(btc.trainingOpen.length + btc.trainingFills.length).toBe(0);
    expect(btc.positions).toHaveLength(0);
    const eth = selectSandboxRows(snapshot, "ETHUSDT");
    expect(eth.history).toHaveLength(1);
    expect(eth.open.length + eth.trainingOpen.length).toBe(2);
    expect(eth.fills.length + eth.trainingFills.length).toBe(2);
    expect(eth.positions).toHaveLength(1);
  });
});
