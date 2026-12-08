import { describe, expect, it } from "vitest";
import {
  logisticStrategyForm,
  logisticStrategyRequest,
  logisticWalkForwardForm,
} from "@/components/logistic";
import { validateBacktestRequest } from "@/lib/contract";
import type { LogisticStrategy } from "@/lib/types";

const base = { symbol: "BTCUSDT", interval: "1d" };
const strategy: LogisticStrategy = {
  features: [{ feature: "momentum", period: 10 }],
  horizon: 5,
  l2: "0.1",
  entry: "0.55",
  exit: "0.50",
};
const search = {
  train_bars: 50,
  test_bars: 10,
  grid: { zscore_bars: [10] },
};

describe("logistic backtest contract", () => {
  it("accepts and restores a valid walk-forward request", () => {
    const result = validateBacktestRequest({ ...base, logistic: strategy, walk_forward: search });
    expect(result.valid).toBe(true);
    expect(result.request?.logistic).toEqual(strategy);
    const form = logisticStrategyForm(result.request?.logistic);
    expect(logisticStrategyRequest(form)).toEqual(strategy);
    expect(logisticWalkForwardForm(result.request?.walk_forward)).toMatchObject({
      enabled: true,
      trainBars: "50",
      testBars: "10",
      grid: { zscore_bars: "10" },
    });
  });

  it("accepts the feature, horizon, z-score, L2, entry, and exit boundaries", () => {
    const boundary = {
      ...strategy,
      features: [{ feature: "rsi" as const, period: 2 }],
      horizon: 1,
      l2: "0.0001",
      entry: "0.50",
      exit: "0.01",
    };
    expect(validateBacktestRequest({ ...base, logistic: boundary, walk_forward: search }).valid).toBe(true);
    expect(validateBacktestRequest({
      ...base,
      logistic: {
        ...boundary,
        features: [{ feature: "rsi" as const, period: 100 }],
        horizon: 100,
        l2: "100",
        entry: "0.99",
        exit: "0.99",
      },
      walk_forward: {
        train_bars: 500,
        test_bars: 10,
        grid: { zscore_bars: [10] },
      },
      start_time: 0,
      end_time: 3_000 * 86_400,
    }).valid).toBe(true);
  });

  it("accepts non-price feature bounds and enforces the logistic warm-up", () => {
    for (const feature of ["taker_buy_ratio", "funding_rate"] as const) {
      const minimum = { ...strategy, features: [{ feature, period: 1 }] };
      expect(validateBacktestRequest({ ...base, logistic: minimum, walk_forward: search }).valid).toBe(true);

      const maximum = { ...strategy, features: [{ feature, period: 500 }] };
      expect(logisticStrategyRequest(logisticStrategyForm(maximum))).toEqual(maximum);
      const result = validateBacktestRequest({
        ...base,
        start_time: 0,
        end_time: 2_000 * 86_400,
        logistic: maximum,
        walk_forward: {
          train_bars: 900,
          test_bars: 10,
          grid: search.grid,
        },
      });
      expect(result.issues.map((entry) => entry.message)).toContain(
        "logistic: train bars must cover twice the longest feature and z-score warm-up plus the horizon purge and embargo",
      );
    }
  });

  it("rejects invalid feature, range, decimal, ordering, and extra-field values", () => {
    const invalidStrategies = [
      { ...strategy, features: [] },
      { ...strategy, features: Array.from({ length: 7 }, (_, index) => ({ feature: "momentum", period: index + 1 })) },
      { ...strategy, features: [{ feature: "rsi", period: 101 }] },
      { ...strategy, features: [{ feature: "unknown", period: 10 }] },
      { ...strategy, features: [strategy.features[0], strategy.features[0]] },
      { ...strategy, features: [{ ...strategy.features[0], extra: true }] },
      { ...strategy, extra: true },
      { ...strategy, horizon: 0 },
      { ...strategy, horizon: 101 },
      { ...strategy, zscore_bars: 10 },
      { ...strategy, l2: "0.00001" },
      { ...strategy, l2: "0" },
      { ...strategy, l2: "100.0001" },
      { ...strategy, entry: "0.499" },
      { ...strategy, entry: "1.00" },
      { ...strategy, entry: "-0.50" },
      { ...strategy, exit: "0.001" },
      { ...strategy, exit: "1.00" },
      { ...strategy, exit: "-0.01" },
      { ...strategy, entry: "0.50", exit: "0.51" },
    ];
    for (const value of invalidStrategies) {
      expect(validateBacktestRequest({ ...base, logistic: value, walk_forward: search }).valid).toBe(false);
    }
    expect(validateBacktestRequest({
      ...base,
      logistic: { ...strategy, features: [{ feature: "momentum", period: 501 }] },
      walk_forward: search,
    }).issues.map((entry) => entry.message)).toContain(
      "logistic: feature period is outside the feature range",
    );
    expect(validateBacktestRequest({
      ...base,
      logistic: { ...strategy, features: [strategy.features[0], strategy.features[0]] },
      walk_forward: search,
    }).issues.map((entry) => entry.message)).toContain(
      "logistic: feature and period pairs must be distinct",
    );
  });

  it("rejects missing walk-forward, forbidden combinations, SYNTH, and invalid grids", () => {
    expect(validateBacktestRequest({ ...base, logistic: strategy }).valid).toBe(false);
    for (const field of ["strategy", "params", "portfolio", "rotation", "risk_pct", "composite"]) {
      expect(validateBacktestRequest({
        ...base,
        logistic: strategy,
        walk_forward: search,
        [field]: {},
      }).valid).toBe(false);
    }
    expect(validateBacktestRequest({ symbol: "SYNTH", logistic: strategy, walk_forward: search }).valid).toBe(false);
    for (const walk_forward of [
      { ...search, grid: { period: [10] } },
      { ...search, grid: { zscore_bars: [501] } },
      { ...search, grid: { zscore_bars: [] } },
      { ...search, grid: { zscore_bars: [10], period: [10] } },
      { ...search, extra: true },
    ]) {
      expect(validateBacktestRequest({ ...base, logistic: strategy, walk_forward }).valid).toBe(false);
    }
  });

  it("enforces the train warm-up and 125,000-unit budget", () => {
    const longWarmup = {
      ...strategy,
      features: [{ feature: "momentum" as const, period: 500 }],
      horizon: 100,
    };
    expect(validateBacktestRequest({
      ...base,
      logistic: longWarmup,
      walk_forward: {
        train_bars: 2_199,
        test_bars: 10,
        grid: { zscore_bars: [500] },
      },
      start_time: 0,
      end_time: 3_000 * 86_400,
    }).valid).toBe(false);

    const ranged = { ...base, start_time: 0, end_time: 10_000 * 86_400 };
    expect(validateBacktestRequest({
      ...ranged,
      logistic: { ...strategy, features: [{ feature: "momentum", period: 1 }], horizon: 1 },
      walk_forward: {
        train_bars: 50,
        test_bars: 10,
        grid: { zscore_bars: [10, 11] },
      },
    }).valid).toBe(true);
    expect(validateBacktestRequest({
      ...ranged,
      logistic: { ...strategy, features: [{ feature: "momentum", period: 1 }], horizon: 1 },
      walk_forward: {
        train_bars: 50,
        test_bars: 10,
        grid: { zscore_bars: [10, 11, 12] },
      },
    }).valid).toBe(false);
  });

  it("rejects explicit null defaults", () => {
    for (const field of ["starting_capital", "fee_rate", "allocation_pct"]) {
      expect(validateBacktestRequest({
        ...base,
        logistic: strategy,
        walk_forward: search,
        [field]: null,
      }).valid).toBe(false);
    }
    for (const field of ["features", "horizon", "l2", "entry", "exit"]) {
      expect(validateBacktestRequest({
        ...base,
        logistic: { ...strategy, [field]: null },
        walk_forward: search,
      }).valid).toBe(false);
    }
    expect(validateBacktestRequest({
      ...base,
      logistic: strategy,
      walk_forward: null,
    }).valid).toBe(false);
  });
});
