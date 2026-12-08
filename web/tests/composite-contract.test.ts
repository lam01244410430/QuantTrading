import { describe, expect, it } from "vitest";
import {
  compositeScoreForm,
  compositeScoreRequest,
  compositeStrategyForm,
  compositeStrategyRequest,
  compositeWalkForwardForm,
} from "@/components/composite";
import { rotationForm, rotationRequest, rotationWalkForwardForm } from "@/components/rotation";
import { validateBacktestRequest } from "@/lib/contract";
import { tError, translator } from "@/lib/i18n/translate";
import type { CompositeScore, CompositeStrategy } from "@/lib/types";

const score: CompositeScore = {
  components: [{ feature: "momentum", period: 10, direction: "high" }],
  weighting: "equal",
  ic_horizon: 5,
};
const composite: CompositeStrategy = {
  score,
  zscore_bars: 10,
  entry: "0.5",
  exit: "0",
};
const base = { symbol: "BTCUSDT", interval: "1d" };
const rotation = {
  symbols: ["BTCUSDT", "ETHUSDT", "BNBUSDT"],
  feature: "composite",
  period: null,
  direction: "high",
  top_k: 2,
  rebalance_bars: 7,
  weighting: "equal",
  absolute_filter: false,
  composite: score,
};

describe("composite backtest contract", () => {
  it("accepts, restores, and rebuilds a single-coin composite", () => {
    const result = validateBacktestRequest({ ...base, composite });
    expect(result.valid).toBe(true);
    expect(result.request?.composite).toEqual(composite);
    const form = compositeStrategyForm(result.request?.composite);
    expect(compositeStrategyRequest(form)).toEqual(composite);
    expect(compositeScoreRequest(compositeScoreForm(score))).toEqual(score);
    expect(compositeWalkForwardForm().grid).toEqual({ zscore_bars: "10, 25, 50, 100" });
  });

  it("accepts taker-buy and funding components at both period bounds", () => {
    for (const feature of ["taker_buy_ratio", "funding_rate"] as const) {
      for (const period of [1, 500]) {
        expect(validateBacktestRequest({
          ...base,
          composite: {
            ...composite,
            score: { ...score, components: [{ feature, period }] },
          },
        }).valid).toBe(true);
      }
    }
  });

  it("rejects explicit null defaults for capital, fee, and allocation", () => {
    for (const field of ["starting_capital", "fee_rate", "allocation_pct"]) {
      expect(validateBacktestRequest({ ...base, composite, [field]: null }).valid).toBe(false);
    }
  });

  it("rejects invalid components, thresholds, unknown keys, and forbidden combinations", () => {
    const invalidRequests = [
      { ...composite, score: { ...score, components: [] } },
      { ...composite, score: { ...score, components: [{ feature: "unknown", period: 10 }] } },
      { ...composite, score: { ...score, components: [{ feature: "rsi", period: 101 }] } },
      { ...composite, score: { ...score, components: Array.from({ length: 7 }, (_, index) => ({ feature: "momentum", period: index + 1 })) } },
      { ...composite, score: { ...score, components: [score.components[0], score.components[0]] } },
      { ...composite, score: { ...score, extra: true } },
      { ...composite, score: { ...score, components: [{ ...score.components[0], extra: true }] } },
      { ...composite, score: { ...score, components: [{ ...score.components[0], direction: "middle" }] } },
      { ...composite, score: { ...score, weighting: "other" } },
      { ...composite, score: { ...score, ic_horizon: 101 } },
      { ...composite, zscore_bars: 9 },
      { ...composite, entry: "0.123" },
      { ...composite, entry: "3.01" },
      { ...composite, entry: "0", exit: "0.1" },
      { ...composite, extra: true },
    ];
    for (const value of invalidRequests) {
      expect(validateBacktestRequest({ ...base, composite: value }).valid).toBe(false);
    }
    for (const field of ["strategy", "params", "portfolio", "risk_pct", "rotation"]) {
      expect(validateBacktestRequest({ ...base, composite, [field]: {} }).valid).toBe(false);
    }
    expect(validateBacktestRequest({ symbol: "SYNTH", composite }).valid).toBe(false);
    expect(validateBacktestRequest({ ...base, extra: true, composite }).valid).toBe(false);
  });

  it("requires walk-forward for IC weighting and enforces its grid, warm-up, and budget", () => {
    const icComposite = { ...composite, score: { ...score, weighting: "ic" as const } };
    expect(validateBacktestRequest({ ...base, composite: icComposite }).valid).toBe(false);
    const valid = validateBacktestRequest({
      ...base,
      composite: icComposite,
      walk_forward: {
        train_bars: 70,
        test_bars: 10,
        grid: { zscore_bars: [10, 20] },
      },
    });
    expect(valid.valid).toBe(true);
    for (const walk_forward of [
      { grid: { period: [10] } },
      { grid: { zscore_bars: [501] } },
      { grid: { zscore_bars: [10] }, extra: true },
      { train_bars: 50, test_bars: 10, grid: { zscore_bars: [100] } },
      {
        train_bars: 500,
        test_bars: 10,
        grid: { zscore_bars: Array.from({ length: 20 }, (_, index) => index + 10) },
      },
    ]) {
      expect(validateBacktestRequest({ ...base, composite, walk_forward }).valid).toBe(false);
    }
    expect(validateBacktestRequest({
      ...base,
      composite: { ...icComposite, score: { ...score, weighting: "ic", ic_horizon: 100 } },
      walk_forward: { train_bars: 50, test_bars: 10, grid: { zscore_bars: [10] } },
    }).valid).toBe(false);
    expect(validateBacktestRequest({
      ...base,
      start_time: 0,
      end_time: 864_000_000,
      composite,
      walk_forward: {
        train_bars: 50,
        test_bars: 10,
        grid: { zscore_bars: [10, 11, 12] },
      },
    }).valid).toBe(false);
  });

  it("accepts and restores a composite rotation, with only top-k and rebalance grid controls", () => {
    const result = validateBacktestRequest({ ...base, rotation });
    expect(result.valid).toBe(true);
    expect(result.request?.rotation).toMatchObject(rotation);
    const form = rotationForm(result.request, "BTCUSDT");
    expect(form.feature).toBe("composite");
    expect(rotationRequest(form, "BTCUSDT")).toMatchObject({
      feature: "composite",
      direction: "high",
      absolute_filter: false,
      composite: score,
    });
    expect(rotationWalkForwardForm(undefined, "composite").grid).toEqual({
      top_k: "1, 2",
      rebalance_bars: "3, 7, 14",
    });
  });

  it("validates composite rotation requirements, IC requirements, and walk-forward budgets", () => {
    for (const invalidRotation of [
      { ...rotation, period: 20 },
      { ...rotation, composite: null },
      { ...rotation, direction: "low" },
      { ...rotation, absolute_filter: true },
      { ...rotation, feature: "momentum", period: 20 },
      { ...rotation, composite: { ...score, extra: true } },
    ]) {
      expect(validateBacktestRequest({ ...base, rotation: invalidRotation }).valid).toBe(false);
    }
    const ic = { ...rotation, composite: { ...score, weighting: "ic" } };
    expect(validateBacktestRequest({ ...base, rotation: ic }).valid).toBe(false);
    expect(validateBacktestRequest({
      ...base,
      rotation: ic,
      walk_forward: { train_bars: 50, test_bars: 10, grid: { top_k: [1] } },
    }).valid).toBe(true);
    expect(validateBacktestRequest({
      ...base,
      rotation: { ...ic, symbols: ["BTCUSDT", "ETHUSDT"] },
      walk_forward: { train_bars: 50, test_bars: 10, grid: { top_k: [1] } },
    }).valid).toBe(false);
    expect(validateBacktestRequest({
      ...base,
      rotation: { ...rotation, composite: { ...score, components: [{ feature: "momentum", period: 100 }] } },
      walk_forward: { train_bars: 50, test_bars: 10, grid: { top_k: [1] } },
    }).valid).toBe(false);
    expect(validateBacktestRequest({
      ...base,
      rotation,
      walk_forward: { train_bars: 300, test_bars: 10, grid: { period: [10] } },
    }).valid).toBe(false);
    expect(validateBacktestRequest({
      ...base,
      rotation: {
        ...rotation,
        composite: {
          ...score,
          weighting: "ic",
          components: [{ feature: "momentum", period: 100 }],
        },
      },
      walk_forward: { train_bars: 200, test_bars: 10, grid: { top_k: [1] } },
    }).valid).toBe(false);
    expect(validateBacktestRequest({
      ...base,
      rotation: {
        ...rotation,
        symbols: ["BTCUSDT", "ETHUSDT", "BNBUSDT", "SOLUSDT", "XRPUSDT", "DOGEUSDT", "ADAUSDT", "TRXUSDT", "LINKUSDT", "AVAXUSDT"],
      },
      walk_forward: {
        train_bars: 50,
        test_bars: 10,
        grid: { top_k: [1, 2, 3, 4], rebalance_bars: [1, 2, 3, 4, 5, 6] },
      },
    }).valid).toBe(false);
  });

  it("translates composite rotation combination failures in Vietnamese and Chinese", () => {
    const coins = ["BTCUSDT", "ETHUSDT", "BNBUSDT", "SOLUSDT", "XRPUSDT"];
    const result = validateBacktestRequest({
      ...base,
      rotation: { ...rotation, symbols: coins },
      walk_forward: {
        train_bars: 300,
        test_bars: 100,
        grid: { top_k: [1, 2, 3, 4, 5], rebalance_bars: [1, 2, 3, 4, 5] },
      },
    });
    const message = result.issues.find((entry) =>
      entry.message === "Rotation walk-forward allows at most 24 combinations.",
    )?.message;
    expect(message).toBeDefined();
    expect(tError(translator("vi"), message!)).toBe("Tìm kiếm luân phiên chỉ cho phép tối đa 24 tổ hợp.");
    expect(tError(translator("zh"), message!)).toBe("轮动滚动前推搜索最多允许 24 种组合。");
  });
});
