import { describe, expect, it } from "vitest";
import { analyzeMaDeviation, validMaDeviation } from "@/lib/ma-deviation";
import { validatePaperBot } from "@/lib/paper-bot-contract";
import { validateBacktestRequest } from "@/lib/contract";

const params = { period: 4, entry_pct: 5, exit_pct: 0, stop_pct: 10 };
const bars = (...closes: number[]) => closes.map((close, index) => ({ time: index * 60, close }));

describe("ma_deviation", () => {
  // Same series as backend/tests/test_strategies.py, so the chart and the bots agree.
  it("marks an entry below the average and an exit back at it", () => {
    const { signals, last, bands } = analyzeMaDeviation(bars(100, 100, 100, 92, 94, 96, 96), params);
    expect(signals.map(({ time, side, reason }) => [time, side, reason])).toEqual([
      [180, "BUY", "entry"], [300, "SELL", "target"],
    ]);
    expect(bands[0]).toEqual({ time: 180, average: 98, entry: 93.1, stop: 88.2 });
    expect(last).toMatchObject({ holding: false, target: 94.5 });
    // The newest bar may still be open: it moves the bands but gives no signal and does not change the position.
    const open = analyzeMaDeviation(bars(100, 100, 100, 92), params);
    expect(open.signals).toEqual([]);
    expect(open.last).toMatchObject({ holding: false, entry: 93.1 });
  });

  it("leaves at the stop and does not enter at or below it", () => {
    expect(analyzeMaDeviation(bars(100, 100, 100, 92, 70, 70), params).signals.at(-1))
      .toMatchObject({ side: "SELL", reason: "stop" });
    expect(analyzeMaDeviation(bars(100, 100, 100, 80, 80), params).signals).toEqual([]);
  });

  it("reports the trend of the average and nothing before the period is full", () => {
    expect(analyzeMaDeviation(bars(1, 2, 3), params)).toEqual({ bands: [], signals: [], last: null });
    const rising = analyzeMaDeviation(bars(...Array.from({ length: 12 }, (_, index) => 100 + index)), params);
    expect(rising.last?.trend).toBe("up");
    expect(analyzeMaDeviation(bars(...Array(12).fill(100)), params).last?.trend).toBe("flat");
  });

  it("validates parameters the way the backend does", () => {
    const valid = { ...params, period: 25 };
    expect(validMaDeviation(valid)).toBe(true);
    expect(validMaDeviation(params)).toBe(false);
    expect(validMaDeviation({ ...valid, exit_pct: 5 })).toBe(false);
    expect(validMaDeviation({ ...valid, stop_pct: 5 })).toBe(false);
    expect(validMaDeviation({ ...valid, period: 25.5 })).toBe(false);
    const bot = { name: "Dip", symbol: "BTCUSDT", interval: "1h", strategy: "ma_deviation", order_notional_usdt: "20" };
    expect(validatePaperBot(bot)).toMatchObject({ valid: true, request: { params: { period: 25, entry_pct: 5, exit_pct: 0, stop_pct: 10 } } });
    expect(validatePaperBot({ ...bot, params: { fast: 3 } }).valid).toBe(false);
    expect(validatePaperBot({ ...bot, params: { entry_pct: 12 } }).valid).toBe(false);
    const backtest = { symbol: "BTCUSDT", interval: "1h", strategy: "ma_deviation" };
    expect(validateBacktestRequest(backtest).request?.params).toEqual({ period: 25, entry_pct: 5, exit_pct: 0, stop_pct: 10 });
    expect(validateBacktestRequest({ ...backtest, params: { stop_pct: 3 } }).valid).toBe(false);
  });
});
