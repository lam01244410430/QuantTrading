import { describe, expect, it } from "vitest";
import {
  DEFAULT_BACKTEST_REQUEST,
  formatDrawdownPercent,
  validateBacktestRequest,
} from "@/lib/contract";

describe("ohlc-signal/v2.1.1 parameter validation", () => {
  it("accepts contract default parameters and preserves decimal strings", () => {
    const res = validateBacktestRequest(DEFAULT_BACKTEST_REQUEST);
    expect(res.valid).toBe(true);
    expect(res.issues).toEqual([]);
    expect(res.request).toEqual({
      symbol: "SYNTH",
      interval: "1d",
      starting_capital: "10000.00",
      position_size: "50",
      fee_rate: "0.001",
      strategy: null,
      params: null,
      allocation_pct: "100",
    });
  });

  it("accepts 15m synthetic interval and boundary values", () => {
    const res = validateBacktestRequest({
      symbol: "SYNTH",
      interval: "15m",
      starting_capital: "1000000000.00",
      position_size: "1000000",
      fee_rate: "0.01",
    });
    expect(res.valid).toBe(true);
    expect(res.request?.interval).toBe("15m");

    const minRes = validateBacktestRequest({
      symbol: "SYNTH",
      interval: "1d",
      starting_capital: "0.01",
      position_size: "1",
      fee_rate: "0",
    });
    expect(minRes.valid).toBe(true);
  });

  it("applies ohlc-signal/v2.1.1 defaults for omitted fields while rejecting invalid or extra fields", () => {
    const emptyRes = validateBacktestRequest({});
    expect(emptyRes.valid).toBe(true);
    expect(emptyRes.request).toEqual(DEFAULT_BACKTEST_REQUEST);

    const partialRes = validateBacktestRequest({ interval: "15m", position_size: "25" });
    expect(partialRes.valid).toBe(true);
    expect(partialRes.request).toEqual({
      ...DEFAULT_BACKTEST_REQUEST,
      interval: "15m",
      position_size: "25",
    });

    expect(validateBacktestRequest({ starting_capital: null }).valid).toBe(false);
    expect(validateBacktestRequest({ starting_capital: "" }).valid).toBe(false);
    expect(validateBacktestRequest({ symbol: 123 }).valid).toBe(false);
    expect(validateBacktestRequest({ interval: null }).valid).toBe(false);
    expect(validateBacktestRequest({ unknown_field: "x" }).valid).toBe(false);

    const longUnknownKey = `secret_${"x".repeat(4096)}`;
    const unknownRes = validateBacktestRequest({ [longUnknownKey]: "1" });
    expect(unknownRes.valid).toBe(false);
    expect(JSON.stringify(unknownRes.issues)).not.toContain(longUnknownKey);
    expect(unknownRes.issues).toEqual([
      {
        code: "E102_BAD_PARAMETER",
        row: 0,
        column: "request",
        message: "Unexpected parameter.",
      },
    ]);
  });

  it("validates coin strategy defaults and rejects null or non-integer parameters", () => {
    const valid = validateBacktestRequest({ symbol: "BTCUSDT", interval: "1h", strategy: "sma_cross" });
    expect(valid.valid).toBe(true);
    expect(valid.request?.params).toEqual({ fast: 7, slow: 25 });
    for (const params of [null, { fast: null, slow: 25 }, { fast: 7.5, slow: 25 }]) {
      expect(validateBacktestRequest({
        symbol: "BTCUSDT", interval: "1h", strategy: "sma_cross", params,
      }).valid).toBe(false);
    }
    expect(validateBacktestRequest({ symbol: "BTCUSDT" }).valid).toBe(false);
    expect(validateBacktestRequest({ symbol: "SYNTH", strategy: "sma_cross" }).valid).toBe(false);
  });

  it("accepts bounded slippage for Binance pairs only", () => {
    const coin = { symbol: "BTCUSDT", interval: "1h", strategy: "sma_cross" };
    expect(validateBacktestRequest({ ...coin, slippage_bps: "5.25" }).request?.slippage_bps).toBe("5.25");
    expect(validateBacktestRequest(coin).request?.slippage_bps).toBe("0");
    for (const slippage_bps of ["1000.01", "10000", "1.234", "-1"]) {
      expect(validateBacktestRequest({ ...coin, slippage_bps }).valid).toBe(false);
    }
    expect(validateBacktestRequest({ symbol: "SYNTH", slippage_bps: "0" }).valid).toBe(false);
  });

  it("rejects out-of-bounds capital, position size, fee rate, symbol, and interval", () => {
    expect(
      validateBacktestRequest({
        ...DEFAULT_BACKTEST_REQUEST,
        starting_capital: "0",
      }).valid
    ).toBe(false);

    expect(
      validateBacktestRequest({
        ...DEFAULT_BACKTEST_REQUEST,
        starting_capital: "1000000000.01",
      }).valid
    ).toBe(false);

    expect(
      validateBacktestRequest({
        ...DEFAULT_BACKTEST_REQUEST,
        starting_capital: "100.123",
      }).valid
    ).toBe(false);

    expect(
      validateBacktestRequest({
        ...DEFAULT_BACKTEST_REQUEST,
        position_size: "0",
      }).valid
    ).toBe(false);

    expect(
      validateBacktestRequest({
        ...DEFAULT_BACKTEST_REQUEST,
        position_size: "050",
      }).valid
    ).toBe(false);

    expect(
      validateBacktestRequest({
        ...DEFAULT_BACKTEST_REQUEST,
        position_size: "1000001",
      }).valid
    ).toBe(false);

    expect(
      validateBacktestRequest({
        ...DEFAULT_BACKTEST_REQUEST,
        fee_rate: "0.01000001",
      }).valid
    ).toBe(false);

    expect(
      validateBacktestRequest({
        ...DEFAULT_BACKTEST_REQUEST,
        fee_rate: "-0.001",
      }).valid
    ).toBe(false);

    expect(
      validateBacktestRequest({
        ...DEFAULT_BACKTEST_REQUEST,
        symbol: "BTCUSDT" as "SYNTH",
      }).valid
    ).toBe(false);

    expect(
      validateBacktestRequest({
        ...DEFAULT_BACKTEST_REQUEST,
        interval: "1h" as "1d",
      }).valid
    ).toBe(false);
  });
});

describe("formatDrawdownPercent", () => {
  it("formats canonical fixture max_drawdown fraction 0.004955 as 0.50%", () => {
    expect(formatDrawdownPercent("0.004955")).toBe("0.50%");
  });

  it("formats zero, rounding boundaries, and invalid values cleanly", () => {
    expect(formatDrawdownPercent("0")).toBe("0.00%");
    expect(formatDrawdownPercent("0.000000")).toBe("0.00%");
    expect(formatDrawdownPercent("0.00494")).toBe("0.49%");
    expect(formatDrawdownPercent("0.125")).toBe("12.50%");
    expect(formatDrawdownPercent("1")).toBe("100.00%");
    expect(formatDrawdownPercent(null)).toBe("—");
    expect(formatDrawdownPercent(undefined)).toBe("—");
    expect(formatDrawdownPercent("")).toBe("—");
    expect(formatDrawdownPercent("-0.01")).toBe("—");
  });
});

describe("walk-forward request", () => {
  const coin = { symbol: "BTCUSDT", interval: "1h", strategy: "sma_cross" };

  it("passes a valid search through with defaults", () => {
    const result = validateBacktestRequest({ ...coin, walk_forward: { grid: { fast: [5, 7], slow: [25] } } });
    expect(result.valid).toBe(true);
    expect(result.request?.walk_forward).toEqual({
      train_bars: 300, test_bars: 100, objective: "sharpe", grid: { fast: [5, 7], slow: [25] },
    });
    expect(validateBacktestRequest(coin).request).not.toHaveProperty("walk_forward");
  });

  it.each([
    [{ grid: {} }],
    [{ grid: { period: [5] } }],
    [{ grid: { fast: [] } }],
    [{ grid: { fast: [Number.NaN] } }],
    [{ grid: { fast: [2.5] } }],
    [{ train_bars: 49, grid: { fast: [5] } }],
    [{ test_bars: 501, grid: { fast: [5] } }],
    [{ grid: { fast: [5] }, extra: 1 }],
    ["yes"],
  ])("rejects %j", (walk_forward) => {
    const result = validateBacktestRequest({ ...coin, walk_forward });
    expect(result.valid).toBe(false);
    expect(result.issues[0].column).toBe("walk_forward");
  });

  it("validates the combined sets, not the fixed values a grid replaces", () => {
    const fixed = { ...coin, params: { fast: 30, slow: 25 } };
    expect(validateBacktestRequest(fixed).valid).toBe(false);
    expect(validateBacktestRequest({ ...fixed, walk_forward: { grid: { slow: [40, 60] } } }).valid).toBe(true);
  });

  it.each([
    [{ grid: { fast: [30], slow: [25] } }, "No value combination in the grid is a valid parameter set."],
    [{ train_bars: 100, grid: { slow: [60] } }, "Train bars must be at least twice the longest indicator period."],
    [{ train_bars: 600, test_bars: 450, grid: { fast: [5] } }, "Train and test bars together must be at most 1000."],
    [
      { train_bars: 500, test_bars: 10, grid: { fast: [2, 3, 4, 5, 6, 7, 8, 9, 10, 11], slow: [30, 31, 32, 33, 34] } },
      "The search is too large; use fewer values or fewer, longer windows.",
    ],
  ])("explains %j", (walk_forward, message) => {
    expect(validateBacktestRequest({ ...coin, walk_forward }).issues[0].message).toBe(message);
  });

  it("rejects the largest grid without throwing", () => {
    const twenty = (from: number) => Array.from({ length: 20 }, (_, index) => from + index);
    const result = validateBacktestRequest({
      symbol: "BTCUSDT", interval: "1h", strategy: "ma_deviation",
      walk_forward: { grid: { period: twenty(5), entry_pct: twenty(21), exit_pct: twenty(0), stop_pct: twenty(51) } },
    });
    expect(result.issues[0].message).toBe("The search is too large; use fewer values or fewer, longer windows.");
  });

  it("is refused for SYNTH", () => {
    expect(validateBacktestRequest({ walk_forward: { grid: { fast: [5] } } }).valid).toBe(false);
  });
});

describe("date range request", () => {
  const coin = { symbol: "BTCUSDT", interval: "1d", strategy: "sma_cross" };
  const day = 86400;

  it("passes a range through and omits it otherwise", () => {
    const result = validateBacktestRequest({ ...coin, start_time: 0, end_time: 400 * day });
    expect(result.valid).toBe(true);
    expect(result.request).toMatchObject({ start_time: 0, end_time: 400 * day });
    expect(validateBacktestRequest(coin).request).not.toHaveProperty("start_time");
  });

  it.each([
    [{ start_time: 0 }, "Choose both a start and an end date."],
    [{ start_time: day, end_time: day }, "The end date must be after the start date."],
    [{ start_time: 0, end_time: 10001 * day }, "The date range holds more than 10000 bars; shorten it or use a longer interval."],
  ])("explains %j", (range, message) => {
    const result = validateBacktestRequest({ ...coin, ...range });
    expect(result.issues[0]).toMatchObject({ column: "date_range", message });
  });

  it("sizes walk-forward windows against the range", () => {
    const walk_forward = { train_bars: 900, test_bars: 500, grid: { fast: [5, 7] } };
    expect(validateBacktestRequest({ ...coin, walk_forward, start_time: 0, end_time: 2000 * day }).valid).toBe(true);
    expect(validateBacktestRequest({ ...coin, walk_forward, start_time: 0, end_time: 1000 * day }).issues[0].message)
      .toBe("Train and test bars together must fit in the date range.");
  });

  it("counts candle opens for off-grid bounds", () => {
    expect(validateBacktestRequest({ ...coin, start_time: 1, end_time: 10000 * day + 2 }).valid).toBe(true);
    expect(validateBacktestRequest({ ...coin, start_time: day - 1, end_time: 10001 * day + 1 }).valid).toBe(false);
  });

  it("is refused for SYNTH", () => {
    expect(validateBacktestRequest({ start_time: 0, end_time: 10 * day }).valid).toBe(false);
  });
});
