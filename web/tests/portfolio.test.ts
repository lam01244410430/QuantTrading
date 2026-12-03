import { describe, expect, it } from "vitest";
import { correlationTone, portfolioForm, portfolioRequest } from "@/components/portfolio";
import { validateBacktestRequest } from "@/lib/contract";

const base = { symbol: "BTCUSDT", interval: "1d", strategy: "sma_cross" };
const check = (extra: Record<string, unknown>) => validateBacktestRequest({ ...base, ...extra });

describe("portfolio backtests", () => {
  it("builds the request from the form and restores it", () => {
    expect(portfolioRequest(portfolioForm(null), "BTCUSDT")).toEqual({});
    const form = { others: ["ETHUSDT", "BTCUSDT", "SOLUSDT"], weighting: "inverse_volatility" as const, rebalanceBars: "30" };
    const { portfolio } = portfolioRequest(form, "BTCUSDT");
    expect(portfolio).toEqual({
      symbols: ["BTCUSDT", "ETHUSDT", "SOLUSDT"], weighting: "inverse_volatility", rebalance_bars: 30,
    });
    expect(portfolioForm({ ...base, portfolio } as never)).toEqual({ ...form, others: ["ETHUSDT", "SOLUSDT"] });
  });

  it("accepts a valid portfolio and keeps it in the request", () => {
    const result = check({ portfolio: { symbols: ["BTCUSDT", "ETHUSDT"], weighting: "equal", rebalance_bars: 7 } });
    expect(result.valid).toBe(true);
    expect(result.request?.portfolio?.symbols).toEqual(["BTCUSDT", "ETHUSDT"]);
    expect(check({ portfolio: { symbols: ["BTCUSDT", "ETHUSDT"] } }).valid).toBe(true);
    expect(check({}).request && "portfolio" in check({}).request!).toBe(false);
  });

  it.each([
    [{ portfolio: { symbols: ["ETHUSDT", "BTCUSDT"], weighting: "equal" } }],
    [{ portfolio: { symbols: ["BTCUSDT", "BTCUSDT"], weighting: "equal" } }],
    [{ portfolio: { symbols: ["BTCUSDT", "NOPEUSDT"], weighting: "equal" } }],
    [{ portfolio: { symbols: ["BTCUSDT", "ETHUSDT"], weighting: "kelly" } }],
    [{ portfolio: { symbols: ["BTCUSDT", "ETHUSDT"], weighting: "equal", rebalance_bars: 0 } }],
    [{ portfolio: { symbols: ["BTCUSDT", "ETHUSDT"], weighting: "equal", rebalance_bars: 5 }, risk_pct: "1" }],
    [{ portfolio: { symbols: ["BTCUSDT", "ETHUSDT"], weighting: "equal" }, strategy: "consensus" }],
    [{ portfolio: { symbols: ["BTCUSDT", "ETHUSDT"], weighting: "equal" }, walk_forward: { train_bars: 200, test_bars: 50, grid: { fast: [5, 10] } } }],
    [{ portfolio: { symbols: ["SYNTH"], weighting: "equal" }, symbol: "SYNTH", strategy: undefined }],
  ])("refuses %j", (extra) => {
    const result = check(extra);
    expect(result.valid).toBe(false);
    expect(result.issues.some((entry) => entry.column === "portfolio")).toBe(true);
  });

  it("colours correlation by strength and direction", () => {
    expect(correlationTone(null)).toBe("transparent");
    expect(correlationTone("1.0000")).toContain("--negative) 45%");
    expect(correlationTone("-0.5000")).toContain("--positive) 23%");
  });
});
