import type { BacktestDetail, MarketInterval } from "./types";

/** The candles a finished run was simulated on; later backfill must not shift them. */
export function runCandleQuery(
  run: BacktestDetail
): { symbol: string; interval: MarketInterval; limit: number; end?: number; start?: number } | null {
  const { symbol, interval } = run.request;
  if (symbol === "SYNTH") return { symbol, interval, limit: 200 };
  const result = run.result;
  const lastPoint = result?.equity_curve[result.equity_curve.length - 1];
  if (!result || !lastPoint) return null;
  return result.history
    ? { symbol, interval, limit: 10000, start: result.history.first_time, end: result.history.last_time }
    : { symbol, interval, limit: Math.min(result.summary.bars, 10000), end: lastPoint.time };
}
