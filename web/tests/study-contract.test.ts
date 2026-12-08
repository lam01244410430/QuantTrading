import { describe, expect, it } from "vitest";
import { validateStudyRequest } from "@/lib/study-contract";

const DEFAULT_REQUEST = {
  symbols: ["BTCUSDT"],
  interval: "1d",
  features: [{ name: "momentum", period: 20 }],
  horizons: [1, 5, 20],
  split_pct: 70,
};

describe("signal research request contract", () => {
  it("accepts a valid request and applies the split default", () => {
    const result = validateStudyRequest({
      symbols: DEFAULT_REQUEST.symbols,
      interval: DEFAULT_REQUEST.interval,
      features: DEFAULT_REQUEST.features,
      horizons: DEFAULT_REQUEST.horizons,
    });
    expect(result.valid).toBe(true);
    expect(result.request).toEqual({ ...DEFAULT_REQUEST, split_pct: 70 });
    expect(result.issues).toEqual([]);
  });

  it("accepts the inclusive worst-case calculation budget", () => {
    const symbols = [
      "BTCUSDT", "ETHUSDT", "BNBUSDT", "SOLUSDT", "XRPUSDT",
      "DOGEUSDT", "ADAUSDT", "TRXUSDT", "LINKUSDT", "AVAXUSDT",
    ];
    const features = [
      ["momentum", 20], ["volatility", 20], ["vol_adj_momentum", 20], ["ma_gap", 20],
      ["rsi", 14], ["range_position", 20], ["volume_ratio", 20], ["atr_share", 14],
    ].map(([name, period]) => ({ name, period }));
    const result = validateStudyRequest({
      symbols,
      interval: "1d",
      start_time: 0,
      end_time: 10_000 * 86_400,
      features,
      horizons: [1, 5, 20, 100],
      split_pct: 90,
    });
    expect(result.valid).toBe(true);
  });

  it("accepts non-price research features at their period bounds", () => {
    for (const name of ["taker_buy_ratio", "funding_rate"]) {
      for (const period of [1, 500]) {
        expect(validateStudyRequest({
          ...DEFAULT_REQUEST,
          features: [{ name, period }],
        }).valid).toBe(true);
      }
    }
  });

  it("rejects duplicate values, unsupported periods, extras, and limits", () => {
    expect(validateStudyRequest({ ...DEFAULT_REQUEST, unknown: true }).valid).toBe(false);
    expect(validateStudyRequest({ ...DEFAULT_REQUEST, symbols: ["BTCUSDT", "BTCUSDT"] }).valid).toBe(false);
    expect(validateStudyRequest({ ...DEFAULT_REQUEST, horizons: [1, 1] }).valid).toBe(false);
    expect(validateStudyRequest({ ...DEFAULT_REQUEST, features: [{ ...DEFAULT_REQUEST.features[0], extra: 1 }] }).valid).toBe(false);
    expect(validateStudyRequest({ ...DEFAULT_REQUEST, features: [{ name: "rsi", period: 101 }] }).valid).toBe(false);
    expect(validateStudyRequest({ ...DEFAULT_REQUEST, symbols: [] }).valid).toBe(false);
    expect(validateStudyRequest({ ...DEFAULT_REQUEST, horizons: [0] }).valid).toBe(false);
  });

  it("rejects incomplete or oversized date ranges and accepts the exact budget limit", () => {
    expect(validateStudyRequest({ ...DEFAULT_REQUEST, start_time: 0 }).valid).toBe(false);
    expect(validateStudyRequest({
      ...DEFAULT_REQUEST,
      start_time: 0,
      end_time: 10_001 * 86_400,
    }).valid).toBe(false);
    const result = validateStudyRequest({
      ...DEFAULT_REQUEST,
      symbols: [
        "BTCUSDT", "ETHUSDT", "BNBUSDT", "SOLUSDT", "XRPUSDT",
        "DOGEUSDT", "ADAUSDT", "TRXUSDT", "LINKUSDT", "AVAXUSDT",
      ],
      start_time: 0,
      end_time: 10_000 * 86_400,
      features: Array.from({ length: 8 }, (_, index) => ({
        name: ["momentum", "volatility", "vol_adj_momentum", "ma_gap", "rsi", "range_position", "volume_ratio", "atr_share"][index],
        period: index === 4 || index === 7 ? 14 : 20,
      })),
      horizons: [1, 2, 3, 4],
    });
    expect(result.valid).toBe(true);
  });
});
