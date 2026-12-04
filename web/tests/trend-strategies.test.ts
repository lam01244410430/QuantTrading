import { describe, expect, it } from "vitest";
import { validateBacktestRequest } from "../src/lib/contract";
import { validatePaperBot } from "../src/lib/paper-bot-contract";

const bot = { name: "Trend", symbol: "BTCUSDT", interval: "1h", order_notional_usdt: "20" };
const backtest = { symbol: "BTCUSDT", interval: "1h" };

describe("breakout and momentum", () => {
  it("fills defaults for bots and backtests", () => {
    expect(validatePaperBot({ ...bot, strategy: "breakout" })).toMatchObject({ valid: true, request: { params: { period: 20, exit_period: 10 } } });
    expect(validatePaperBot({ ...bot, strategy: "momentum", params: { entry_pct: 8 } }))
      .toMatchObject({ valid: true, request: { params: { period: 20, entry_pct: 8, exit_pct: 0 } } });
    expect(validateBacktestRequest({ ...backtest, strategy: "breakout" }).request?.params).toEqual({ period: 20, exit_period: 10 });
    expect(validateBacktestRequest({ ...backtest, strategy: "momentum" }).request?.params).toEqual({ period: 20, entry_pct: 5, exit_pct: 0 });
  });

  it("rejects what the backend rejects", () => {
    for (const [strategy, params] of [
      ["breakout", { exit_period: 21 }], ["breakout", { period: 1 }], ["breakout", { entry_pct: 5 }],
      ["momentum", { entry_pct: 0 }], ["momentum", { exit_pct: 51 }], ["momentum", { exit_period: 5 }], ["momentum", { period: 2.5 }],
    ] as const) {
      expect(validatePaperBot({ ...bot, strategy, params }).valid).toBe(false);
      expect(validateBacktestRequest({ ...backtest, strategy, params }).valid).toBe(false);
    }
  });

  it("accepts a walk-forward grid", () => {
    const search = { train_bars: 300, test_bars: 100, grid: { period: [10, 20], exit_period: [5, 30] } };
    expect(validateBacktestRequest({ ...backtest, strategy: "breakout", walk_forward: search }).valid).toBe(true);
    expect(validateBacktestRequest({ ...backtest, strategy: "breakout", walk_forward: { ...search, grid: { exit_period: [30] } } }).valid).toBe(false);
    // The backend needs period + 1 closes, twice over, inside the training window.
    for (const [strategy, period, valid] of [["breakout", 149, true], ["breakout", 150, false], ["momentum", 149, true], ["momentum", 150, false]] as const) {
      expect(validateBacktestRequest({ ...backtest, strategy, walk_forward: { ...search, grid: { period: [period] } } }).valid).toBe(valid);
    }
  });
});
