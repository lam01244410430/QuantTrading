import type { BacktestDetail, MarketInterval } from "./types";

/** The candles a finished run was simulated on; later backfill must not shift them. */
export function runCandleQuery(
  run: BacktestDetail
): { symbol: string; interval: MarketInterval; limit: number; end?: number; start?: number } | null {
  const { symbol, interval } = run.request;
  if (symbol === "SYNTH") return { symbol, interval, limit: 200 };
  const curve = run.result?.equity_curve ?? [];
  if (curve.length === 0) return null;
  // The reported span: a walk-forward curve starts at its first test bar, after the train window.
  return { symbol, interval, limit: 10000, start: curve[0].time, end: curve[curve.length - 1].time };
}
