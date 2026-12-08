import { describe, expect, it } from "vitest";
import { validateBacktestRequest } from "@/lib/contract";
import { rotationForm, rotationForSymbol, rotationRequest, rotationWalkForwardForm } from "@/components/rotation";
import { tError, translator } from "@/lib/i18n/translate";

const base = {
  symbol: "BTCUSDT",
  interval: "1d",
  rotation: {
    symbols: ["BTCUSDT", "ETHUSDT", "BNBUSDT"],
    feature: "momentum",
    period: 20,
  },
};

describe("rotation backtest contract", () => {
  it("builds the requested default rotation and keeps the run symbol first", () => {
    const form = rotationForm(null, "BTCUSDT");
    expect(form.symbols).toEqual(["BTCUSDT", "ETHUSDT", "BNBUSDT", "SOLUSDT", "XRPUSDT"]);
    expect(rotationRequest(form, "BTCUSDT")).toMatchObject({
      feature: "momentum",
      period: 20,
      direction: "high",
      top_k: 2,
      rebalance_bars: 7,
      weighting: "equal",
      absolute_filter: false,
    });
    expect(rotationForSymbol(form, "ETHUSDT").symbols[0]).toBe("ETHUSDT");
    expect(rotationWalkForwardForm().grid).toEqual({
      period: "10, 20, 50",
      top_k: "1, 2",
      rebalance_bars: "3, 7, 14",
    });
  });

  it("applies the rotation defaults without adding forbidden strategy fields", () => {
    const result = validateBacktestRequest(base);
    expect(result.valid).toBe(true);
    expect(result.request).toMatchObject({
      symbol: "BTCUSDT",
      interval: "1d",
      rotation: {
        symbols: ["BTCUSDT", "ETHUSDT", "BNBUSDT"],
        feature: "momentum",
        period: 20,
        direction: "high",
        top_k: 2,
        rebalance_bars: 7,
        weighting: "equal",
        absolute_filter: false,
        regime_sma: null,
      },
    });
    expect(result.request).not.toHaveProperty("strategy");
    expect(result.request).not.toHaveProperty("params");
    expect(result.request).not.toHaveProperty("portfolio");
    expect(result.request).not.toHaveProperty("risk_pct");
  });

  it("validates rotation symbol, feature, period, ranking, weights and filters", () => {
    for (const rotation of [
      { ...base.rotation, symbols: ["ETHUSDT", "BTCUSDT"] },
      { ...base.rotation, symbols: ["BTCUSDT"] },
      { ...base.rotation, symbols: ["BTCUSDT", "BTCUSDT"] },
      { ...base.rotation, symbols: ["BTCUSDT", "SYNTH"] },
      { ...base.rotation, feature: "unknown" },
      { ...base.rotation, period: 0 },
      { ...base.rotation, feature: "rsi", period: 101 },
      { ...base.rotation, direction: "middle" },
      { ...base.rotation, top_k: 4 },
      { ...base.rotation, rebalance_bars: 501 },
      { ...base.rotation, weighting: "risk_parity" },
      { ...base.rotation, feature: "volatility", absolute_filter: true },
      { ...base.rotation, regime_sma: 1 },
      { ...base.rotation, regime_sma: 10, symbols: ["ETHUSDT", "BNBUSDT"] },
      { ...base.rotation, extra: true },
    ]) {
      expect(validateBacktestRequest({ ...base, rotation }).valid).toBe(false);
    }
    expect(validateBacktestRequest({ ...base, symbol: "ETHUSDT" }).valid).toBe(false);
    expect(validateBacktestRequest({ ...base, symbol: "SYNTH" }).valid).toBe(false);
  });

  it("accepts non-price features at both period bounds", () => {
    for (const feature of ["taker_buy_ratio", "funding_rate"]) {
      for (const period of [1, 500]) {
        expect(validateBacktestRequest({
          ...base,
          rotation: { ...base.rotation, feature, period },
        }).valid).toBe(true);
      }
    }
  });

  it("rejects explicitly combined fields and unknown request keys", () => {
    for (const field of ["strategy", "params", "portfolio", "risk_pct"]) {
      expect(validateBacktestRequest({ ...base, [field]: {} }).valid).toBe(false);
    }
    expect(validateBacktestRequest({ ...base, extra: true }).valid).toBe(false);
  });

  it("allows explicit null strategy fields", () => {
    expect(validateBacktestRequest({
      ...base,
      strategy: null,
      params: null,
      portfolio: null,
      risk_pct: null,
    }).valid).toBe(true);
  });

  it("validates rotation walk-forward keys, values, combinations, history and budget", () => {
    const fiveCoins = ["BTCUSDT", "ETHUSDT", "BNBUSDT", "SOLUSDT", "XRPUSDT"];
    const valid = validateBacktestRequest({
      ...base,
      rotation: { ...base.rotation, symbols: fiveCoins },
      walk_forward: {
        train_bars: 300,
        test_bars: 100,
        grid: { rebalance_bars: [3, 7], period: [10, 20] },
      },
    });
    expect(valid.valid).toBe(true);

    const invalidWalks = [
      { grid: { fast: [5] } },
      { grid: { period: [501] } },
      { grid: { top_k: [6] } },
      { grid: { rebalance_bars: [0] } },
      {
        train_bars: 50,
        test_bars: 10,
        grid: { period: [1, 2, 3, 4], top_k: [1, 2, 3, 4, 5, 6] },
      },
      { train_bars: 50, test_bars: 10, grid: { period: [26] } },
      { train_bars: 900, test_bars: 101, grid: { period: [20] } },
      { grid: { period: [20] }, extra: true },
    ];
    for (const walk_forward of invalidWalks) {
      expect(validateBacktestRequest({ ...base, walk_forward }).valid).toBe(false);
    }
    expect(validateBacktestRequest({
      ...base,
      rotation: { ...base.rotation, symbols: fiveCoins },
      walk_forward: { grid: { period: [1, 2, 3, 4, 5], top_k: [1, 2, 3, 4, 5] } },
    }).valid).toBe(false);
    expect(validateBacktestRequest({
      ...base,
      rotation: { ...base.rotation, symbols: ["BTCUSDT", "ETHUSDT", "BNBUSDT", "SOLUSDT", "XRPUSDT", "DOGEUSDT", "ADAUSDT", "TRXUSDT", "LINKUSDT", "AVAXUSDT"] },
      walk_forward: {
        train_bars: 50,
        test_bars: 10,
        grid: { period: [1, 2, 3, 4], top_k: [1, 2, 3, 4, 5, 6] },
      },
    }).valid).toBe(false);
  });

  it("uses grid periods instead of the base period for walk-forward warm-up", () => {
    const result = validateBacktestRequest({
      ...base,
      rotation: {
        ...base.rotation,
        period: 100,
        regime_sma: null,
        weighting: "equal",
      },
      walk_forward: {
        train_bars: 50,
        test_bars: 10,
        grid: { period: [10, 20] },
      },
    });

    expect(result.valid).toBe(true);
  });

  it("translates rotation walk-forward combination errors in Vietnamese and Chinese", () => {
    const coins = ["BTCUSDT", "ETHUSDT", "BNBUSDT", "SOLUSDT", "XRPUSDT"];
    const result = validateBacktestRequest({
      ...base,
      rotation: { ...base.rotation, symbols: coins },
      walk_forward: {
        train_bars: 300,
        test_bars: 100,
        grid: { period: [10, 20, 30, 40, 50], top_k: [1, 2, 3, 4, 5] },
      },
    });
    const issue = result.issues.find((entry) =>
      entry.message === "Rotation walk-forward allows at most 24 combinations.",
    );
    expect(result.valid).toBe(false);
    expect(issue).toBeDefined();
    expect(tError(translator("vi"), issue!.message)).toBe("Tìm kiếm luân phiên chỉ cho phép tối đa 24 tổ hợp.");
    expect(tError(translator("zh"), issue!.message)).toBe("轮动滚动前推搜索最多允许 24 种组合。");
  });

  it("prefixes rotation run labels with the translated strategy name", () => {
    const t = translator("en");
    expect(t("rotation.runLabel", {
      rotation: t("rotation.option"),
      feature: "Momentum",
      period: 20,
      topK: 2,
      rebalanceBars: 7,
    })).toBe("Rotation · Momentum 20 · top 2 / 7");
  });

  it("allows the BTC regime when BTC is among the selected coins", () => {
    const result = validateBacktestRequest({
      ...base,
      rotation: { ...base.rotation, regime_sma: 50 },
    });
    expect(result.valid).toBe(true);
    expect(result.request?.rotation?.regime_sma).toBe(50);
  });
});
