// Mirrors the `ma_deviation` branch of backend/strategies.py; the backend decides bot and backtest orders.
export interface MaDeviationParams {
  period: number;
  entry_pct: number;
  exit_pct: number;
  stop_pct: number;
}

export const MA_DEVIATION_DEFAULTS: MaDeviationParams = { period: 25, entry_pct: 5, exit_pct: 0, stop_pct: 10 };

const RANGES: Record<keyof MaDeviationParams, [number, number]> = {
  period: [5, 200], entry_pct: [1, 50], exit_pct: [0, 49], stop_pct: [2, 90],
};
const TREND_BARS = 5;
const TREND_FLAT_PCT = 0.2;

export function validMaDeviation(params: Record<string, unknown>): params is Record<keyof MaDeviationParams, number> {
  const inRange = (Object.keys(RANGES) as (keyof MaDeviationParams)[]).every((key) => {
    const value = params[key];
    return typeof value === "number" && Number.isInteger(value) && value >= RANGES[key][0] && value <= RANGES[key][1];
  });
  return inRange && (params.exit_pct as number) < (params.entry_pct as number)
    && (params.entry_pct as number) < (params.stop_pct as number);
}

export interface MaDeviationBand { time: number; average: number; entry: number; stop: number }
export interface MaDeviationSignal {
  time: number;
  side: "BUY" | "SELL";
  reason: "entry" | "target" | "stop";
  price: number;
}
export interface MaDeviationState extends MaDeviationBand {
  deviationPct: number;
  target: number;
  trend: "up" | "down" | "flat";
  holding: boolean;
}

/** Bands, the signals the strategy would have given on these bars, and where the newest bar stands. */
export function analyzeMaDeviation(
  bars: { time: number; close: number }[],
  params: MaDeviationParams,
): { bands: MaDeviationBand[]; signals: MaDeviationSignal[]; last: MaDeviationState | null } {
  const bands: MaDeviationBand[] = [];
  const signals: MaDeviationSignal[] = [];
  let holding = false;
  let sum = 0;
  let deviationPct = 0;
  bars.forEach((bar, index) => {
    sum += bar.close;
    if (index >= params.period) sum -= bars[index - params.period].close;
    if (index + 1 < params.period) return;
    const average = sum / params.period;
    if (!(average > 0)) return;
    bands.push({
      time: bar.time, average,
      entry: average * (1 - params.entry_pct / 100), stop: average * (1 - params.stop_pct / 100),
    });
    deviationPct = (bar.close - average) / average * 100;
    if (!holding) {
      if (deviationPct > -params.stop_pct && deviationPct <= -params.entry_pct) {
        holding = true;
        signals.push({ time: bar.time, side: "BUY", reason: "entry", price: bar.close });
      }
    } else if (deviationPct >= -params.exit_pct || deviationPct <= -params.stop_pct) {
      holding = false;
      signals.push({
        time: bar.time, side: "SELL", price: bar.close,
        reason: deviationPct <= -params.stop_pct ? "stop" : "target",
      });
    }
  });
  const band = bands.at(-1);
  if (!band) return { bands, signals, last: null };
  const earlier = bands.at(-1 - TREND_BARS);
  const slopePct = earlier ? (band.average - earlier.average) / earlier.average * 100 : 0;
  return {
    bands, signals,
    last: {
      ...band, deviationPct, holding,
      target: band.average * (1 - params.exit_pct / 100),
      trend: slopePct > TREND_FLAT_PCT ? "up" : slopePct < -TREND_FLAT_PCT ? "down" : "flat",
    },
  };
}
