import { CONSENSUS_DEFAULTS, validConsensus } from "./consensus";
import { MA_DEVIATION_DEFAULTS, validMaDeviation } from "./ma-deviation";
import { isTrendStrategy, trendDefaults, validTrend } from "./trend-strategies";
import type {
  BacktestRequest,
  BacktestStrategy,
  ContractIssue,
  PortfolioRequest,
  Interval,
  WalkForwardRequest,
} from "./types";

export const CONTRACT_VERSION = "ohlc-signal/v2.1.1";
export const API_CONTRACT_VERSION = "0.1.0";

export const DEFAULT_BACKTEST_REQUEST: BacktestRequest = {
  symbol: "SYNTH",
  interval: "1d",
  starting_capital: "10000.00",
  position_size: "50",
  fee_rate: "0.001",
  strategy: null,
  params: null,
  allocation_pct: "100",
};

const CAPITAL_RE = /^[0-9]{1,10}(\.[0-9]{1,2})?$/;
const SIZE_RE = /^[1-9][0-9]{0,6}$/;
const FEE_RE = /^[0-9]{1,2}(\.[0-9]{1,8})?$/;
const SLIPPAGE_RE = /^[0-9]{1,4}(\.[0-9]{1,2})?$/;
const ALLOCATION_RE = /^[0-9]{1,3}(\.[0-9]{1,2})?$/;
const VALID_INTERVALS: ReadonlySet<string> = new Set<Interval>(["1d", "15m"]);
const COIN_INTERVALS: ReadonlySet<string> = new Set(["15m", "1h", "4h", "1d"]);
export const COIN_SYMBOLS: ReadonlySet<string> = new Set([
  "BTCUSDT", "ETHUSDT", "BNBUSDT", "SOLUSDT", "XRPUSDT",
  "DOGEUSDT", "ADAUSDT", "TRXUSDT", "LINKUSDT", "AVAXUSDT",
]);

function parseScaledDecimal(value: string, scale: number): bigint {
  const [intPart, fracPart = ""] = value.split(".");
  const padded = fracPart.padEnd(scale, "0").slice(0, scale);
  return BigInt(intPart + padded);
}

const MAX_CAPITAL_CENTS = BigInt("100000000000"); // 1000000000.00
const MAX_FEE_SCALED = BigInt("1000000"); // 0.01 * 10^8
const ALLOWED_REQUEST_KEYS: ReadonlySet<string> = new Set([
  "symbol",
  "interval",
  "starting_capital",
  "position_size",
  "fee_rate",
  "slippage_bps",
  "strategy",
  "params",
  "allocation_pct",
  "risk_pct",
  "walk_forward",
  "portfolio",
  "start_time",
  "end_time",
]);

/** Volatility sizing: percent of the entry budget one average bar move may cost. */
export function validRiskPct(value: unknown): value is string {
  return typeof value === "string" && ALLOCATION_RE.test(value) && Number(value) > 0 && Number(value) <= 100;
}

export function validateBacktestRequest(
  input: Partial<BacktestRequest> | Record<string, unknown>
): {
  valid: boolean;
  request?: BacktestRequest;
  issues: ContractIssue[];
} {
  const record = input as Record<string, unknown>;
  const issues: ContractIssue[] = [];

  for (const key of Object.keys(record)) {
    if (!ALLOWED_REQUEST_KEYS.has(key)) {
      issues.push({
        code: "E102_BAD_PARAMETER",
        row: 0,
        column: "request",
        message: "Unexpected parameter.",
      });
      break;
    }
  }
  const rawSymbol =
    record.symbol === undefined ? DEFAULT_BACKTEST_REQUEST.symbol : record.symbol;
  if (rawSymbol !== "SYNTH") {
    return validateCoinBacktestRequest(record, rawSymbol, issues);
  }

  const rawInterval =
    record.interval === undefined ? DEFAULT_BACKTEST_REQUEST.interval : record.interval;
  const rawCapital =
    record.starting_capital === undefined
      ? DEFAULT_BACKTEST_REQUEST.starting_capital
      : record.starting_capital;
  const rawSize =
    record.position_size === undefined
      ? DEFAULT_BACKTEST_REQUEST.position_size
      : record.position_size;
  const rawFee =
    record.fee_rate === undefined ? DEFAULT_BACKTEST_REQUEST.fee_rate : record.fee_rate;

  const symbol = typeof rawSymbol === "string" ? rawSymbol : "";
  const interval = typeof rawInterval === "string" ? rawInterval : "";
  const starting_capital = typeof rawCapital === "string" ? rawCapital : "";
  const position_size = typeof rawSize === "string" ? rawSize : "";
  const fee_rate = typeof rawFee === "string" ? rawFee : "";

  if (symbol !== "SYNTH") {
    issues.push({
      code: "E102_BAD_PARAMETER",
      row: 0,
      column: "symbol",
      message: "Only bundled synthetic symbol SYNTH is supported in this slice.",
    });
  }
  if (record.strategy !== undefined && record.strategy !== null) {
    issues.push(issue("strategy", "SYNTH does not accept a strategy."));
  }
  if (Object.hasOwn(record, "slippage_bps")) {
    issues.push(issue("slippage_bps", "SYNTH does not accept slippage."));
  }
  if (record.walk_forward !== undefined && record.walk_forward !== null) {
    issues.push(issue("walk_forward", "SYNTH does not accept walk-forward."));
  }
  if (record.portfolio !== undefined && record.portfolio !== null) {
    issues.push(issue("portfolio", "SYNTH does not accept a portfolio."));
  }
  if (record.params !== undefined && record.params !== null) {
    issues.push(issue("params", "SYNTH does not accept strategy parameters."));
  }
  if ((record.start_time ?? null) !== null || (record.end_time ?? null) !== null) {
    issues.push(issue("date_range", "SYNTH does not accept a date range."));
  }

  if (!VALID_INTERVALS.has(interval)) {
    issues.push({
      code: "E102_BAD_PARAMETER",
      row: 0,
      column: "interval",
      message: "Interval must be 1d or 15m.",
    });
  }

  if (!CAPITAL_RE.test(starting_capital)) {
    issues.push({
      code: "E102_BAD_PARAMETER",
      row: 0,
      column: "starting_capital",
      message: "Must be > 0 and <= 1000000000.00 with at most 2 decimal places.",
    });
  } else {
    const cents = parseScaledDecimal(starting_capital, 2);
    if (cents <= 0n || cents > MAX_CAPITAL_CENTS) {
      issues.push({
        code: "E102_BAD_PARAMETER",
        row: 0,
        column: "starting_capital",
        message: "Must be > 0 and <= 1000000000.00.",
      });
    }
  }

  if (!SIZE_RE.test(position_size)) {
    issues.push({
      code: "E102_BAD_PARAMETER",
      row: 0,
      column: "position_size",
      message: "Must be an integer from 1 through 1000000 with no leading zero.",
    });
  } else {
    const sizeNum = Number(position_size);
    if (sizeNum < 1 || sizeNum > 1000000) {
      issues.push({
        code: "E102_BAD_PARAMETER",
        row: 0,
        column: "position_size",
        message: "Must be an integer from 1 through 1000000.",
      });
    }
  }

  if (!FEE_RE.test(fee_rate)) {
    issues.push({
      code: "E102_BAD_PARAMETER",
      row: 0,
      column: "fee_rate",
      message: "Must be between 0 and 0.01 inclusive with at most 8 decimal places.",
    });
  } else {
    const feeScaled = parseScaledDecimal(fee_rate, 8);
    if (feeScaled < 0n || feeScaled > MAX_FEE_SCALED) {
      issues.push({
        code: "E102_BAD_PARAMETER",
        row: 0,
        column: "fee_rate",
        message: "Must be between 0 and 0.01 inclusive.",
      });
    }
  }

  if (issues.length > 0) {
    return { valid: false, issues };
  }
  const allocation = record.allocation_pct === undefined
    ? DEFAULT_BACKTEST_REQUEST.allocation_pct!
    : record.allocation_pct;
  if (
    typeof allocation !== "string" ||
    !ALLOCATION_RE.test(allocation) ||
    Number(allocation) < 1 ||
    Number(allocation) > 100
  ) {
    issues.push(issue("allocation_pct", "Must be between 1 and 100 with at most 2 decimals."));
  }
  if (issues.length > 0) return { valid: false, issues };

  return {
    valid: true,
    request: {
      symbol: "SYNTH",
      interval: interval as Interval,
      starting_capital,
      position_size,
      fee_rate,
      strategy: null,
      params: null,
      allocation_pct: allocation as string,
    },
    issues: [],
  };
}

const INTERVAL_SECONDS: Record<string, number> = { "15m": 900, "1h": 3600, "4h": 14400, "1d": 86400 };
const RANGE_MAX_BARS = 10000;
const MAX_TIME = 253402300799;

function issue(column: string, message: string): ContractIssue {
  return { code: "E102_BAD_PARAMETER", row: 0, column, message };
}

function validateCoinBacktestRequest(
  record: Record<string, unknown>,
  rawSymbol: unknown,
  issues: ContractIssue[]
): { valid: boolean; request?: BacktestRequest; issues: ContractIssue[] } {
  const symbol = typeof rawSymbol === "string" ? rawSymbol : "";
  const interval = record.interval === undefined ? "1d" : record.interval;
  const strategy = record.strategy;
  const allocation = record.allocation_pct === undefined
    ? DEFAULT_BACKTEST_REQUEST.allocation_pct!
    : record.allocation_pct;
  if (!COIN_SYMBOLS.has(symbol)) issues.push(issue("symbol", "Select a supported Binance Spot pair."));
  if (typeof interval !== "string" || !COIN_INTERVALS.has(interval)) {
    issues.push(issue("interval", "Select a supported candle interval."));
  }
  const slippage = record.slippage_bps === undefined ? "0" : record.slippage_bps;
  if (typeof slippage !== "string" || !SLIPPAGE_RE.test(slippage) || Number(slippage) > 1000) {
    issues.push(issue("slippage_bps", "Must be between 0 and 1000 bps with at most 2 decimals."));
  }
  if (strategy !== "sma_cross" && strategy !== "rsi_reversion" && strategy !== "ma_deviation" && strategy !== "consensus" && !isTrendStrategy(strategy)) {
    issues.push(issue("strategy", "Select a strategy."));
  }
  if (
    typeof allocation !== "string" ||
    !ALLOCATION_RE.test(allocation) ||
    Number(allocation) < 1 ||
    Number(allocation) > 100
  ) {
    issues.push(issue("allocation_pct", "Must be between 1 and 100 with at most 2 decimals."));
  }
  const risk = record.risk_pct ?? undefined;
  if (risk !== undefined && !validRiskPct(risk)) {
    issues.push(issue("risk_pct", "Must be above 0 and at most 100 with at most 2 decimals."));
  } else if (risk !== undefined && strategy === "consensus") {
    issues.push(issue("risk_pct", "Consensus sizes its entries by tier."));
  }
  const defaults: Record<string, number> = strategy === "rsi_reversion"
    ? { period: 14, oversold: 30, overbought: 70 }
    : strategy === "ma_deviation" ? { ...MA_DEVIATION_DEFAULTS }
    : isTrendStrategy(strategy) ? trendDefaults(strategy)
    : strategy === "consensus" ? { ...CONSENSUS_DEFAULTS } : { fast: 7, slow: 25 };
  const searching = record.walk_forward !== undefined && record.walk_forward !== null;
  if (searching && strategy === "consensus") {
    issues.push(issue("walk_forward", "Consensus does not accept walk-forward."));
  }
  const portfolio = record.portfolio ?? undefined;
  if (portfolio !== undefined) {
    const problem = portfolioIssue(portfolio, symbol, strategy, searching, risk !== undefined);
    if (problem) issues.push(issue("portfolio", problem));
  }
  let params: Record<string, number> | null = null;
  if (record.params === null || (Object.hasOwn(record, "params") && record.params === undefined)) {
    issues.push(issue("params", "Strategy parameters cannot be null."));
  } else {
    const input = record.params === undefined ? {} : record.params;
    if (!input || typeof input !== "object" || Array.isArray(input)) {
      issues.push(issue("params", "Strategy parameters must be an object."));
    } else {
      const supplied = input as Record<string, unknown>;
      const keys = Object.keys(defaults);
      for (const key of Object.keys(supplied)) {
        if (!keys.includes(key)) issues.push(issue("params", "Unexpected strategy parameter."));
      }
      const normalized: Record<string, number> = {};
      for (const key of keys) {
        const value = Object.hasOwn(supplied, key) ? supplied[key] : defaults[key];
        if (typeof value !== "number" || !Number.isInteger(value)) {
          issues.push(issue("params", "Strategy parameters must be integers."));
        } else {
          normalized[key] = value;
        }
      }
      const problem = strategyIssue(strategy as string, normalized);
      if (problem && !searching) issues.push(issue("params", problem));
      params = normalized;
    }
  }

  const start = record.start_time ?? null;
  const end = record.end_time ?? null;
  let history = 1000;
  const ranged = start !== null || end !== null;
  if (ranged) {
    const seconds = INTERVAL_SECONDS[interval as string];
    if (!wholeNumber(start, 0, MAX_TIME) || !wholeNumber(end, 0, MAX_TIME)) {
      issues.push(issue("date_range", "Choose both a start and an end date."));
    } else if (seconds) {
      // Candle opens in [start, end): opens sit on multiples of the interval.
      history = Math.ceil(end / seconds) - Math.ceil(start / seconds);
      if (history < 2) issues.push(issue("date_range", "The end date must be after the start date."));
      else if (history > RANGE_MAX_BARS) {
        issues.push(issue("date_range", "The date range holds more than 10000 bars; shorten it or use a longer interval."));
      }
    }
  }

  const walkForward = searching
    ? validateWalkForward(record.walk_forward, Object.keys(defaults), issues)
    : null;
  if (walkForward && params && issues.length === 0) {
    const problem = searchIssue(strategy as string, params, walkForward, history, ranged);
    if (problem) issues.push(issue("walk_forward", problem));
  }

  const base = validateBacktestRequest({
    interval: "1d",
    starting_capital: record.starting_capital,
    position_size: DEFAULT_BACKTEST_REQUEST.position_size,
    fee_rate: record.fee_rate,
  });
  if (!base.valid || !base.request) return { valid: false, issues: [...issues, ...base.issues] };
  if (issues.length > 0 || !params) return { valid: false, issues };
  return {
    valid: true,
    request: {
      ...base.request,
      symbol: symbol as BacktestRequest["symbol"],
      interval: interval as Interval,
      strategy: strategy as BacktestStrategy,
      params,
      allocation_pct: allocation as string,
      slippage_bps: slippage as string,
      ...(risk !== undefined ? { risk_pct: risk as string } : {}),
      ...(walkForward ? { walk_forward: walkForward } : {}),
      ...(portfolio !== undefined ? { portfolio: portfolio as PortfolioRequest } : {}),
      ...(ranged ? { start_time: start as number, end_time: end as number } : {}),
    },
    issues: [],
  };
}

function portfolioIssue(
  value: unknown, symbol: unknown, strategy: unknown, searching: boolean, sized: boolean,
): string | null {
  if (!value || typeof value !== "object" || Array.isArray(value)) return "Portfolio must be an object.";
  const { symbols, weighting, rebalance_bars: rebalance, ...rest } = value as Record<string, unknown>;
  if (Object.keys(rest).length > 0) return "Portfolio must be an object.";
  if (
    !Array.isArray(symbols) || symbols.length < 1 || symbols.length > 10
    || symbols.some((coin) => !COIN_SYMBOLS.has(coin)) || new Set(symbols).size !== symbols.length
    || symbols[0] !== symbol
  ) return "Pick up to 10 different coins, starting with the run's coin.";
  if (weighting !== undefined && weighting !== "equal" && weighting !== "inverse_volatility") return "Select a portfolio weighting.";
  if ((rebalance ?? null) !== null) {
    if (!Number.isInteger(rebalance) || (rebalance as number) < 1 || (rebalance as number) > 10000) {
      return "Rebalance interval must be a whole number of bars from 1 to 10000.";
    }
    if (sized) return "Rebalancing and volatility sizing cannot be combined.";
  }
  if (strategy === "consensus") return "Consensus does not accept a portfolio.";
  if (searching) return "Walk-forward runs on one coin.";
  return null;
}

function strategyIssue(strategy: string, values: Record<string, number>): string | null {
  if (strategy === "sma_cross") {
    return values.fast < 2 || values.fast > 200 || values.slow < 3 || values.slow > 400 || values.fast >= values.slow
      ? "Fast SMA must be 2–200 and less than slow SMA (3–400)."
      : null;
  }
  if (strategy === "rsi_reversion") {
    return values.period < 2 || values.period > 100 || values.oversold < 1 || values.oversold > 49 ||
      values.overbought < 51 || values.overbought > 99
      ? "RSI parameters are outside their allowed ranges."
      : null;
  }
  if (strategy === "consensus") {
    return validConsensus(values) ? null : "Entry sizes must not decrease; stop 1–90%, Bitcoin drop 0.5–50%.";
  }
  if (strategy === "breakout") {
    return validTrend(strategy, values) ? null : "Entry lookback must be 2–200, and exit lookback 1–200 and no longer than it.";
  }
  if (strategy === "momentum") {
    return validTrend(strategy, values) ? null : "Lookback must be 1–200, entry rise 1–100%, exit drop 0–50%.";
  }
  return validMaDeviation(values) ? null : "MA period must be 5–200, with exit % below entry % below stop %.";
}

/** Mirrors the backend limits, which answer only "Invalid request". */
function searchIssue(
  strategy: string,
  fixed: Record<string, number>,
  search: WalkForwardRequest,
  history: number,
  ranged: boolean
): string | null {
  if (search.train_bars + search.test_bars > history) {
    return ranged
      ? "Train and test bars together must fit in the date range."
      : "Train and test bars together must be at most 1000.";
  }
  let sets: Record<string, number>[] = [fixed];
  for (const name of Object.keys(search.grid).sort()) {
    const values = [...new Set(search.grid[name])];
    sets = sets.flatMap((set) => values.map((value) => ({ ...set, [name]: value })));
  }
  sets = sets.filter((set) => strategyIssue(strategy, set) === null);
  if (sets.length === 0) return "No value combination in the grid is a valid parameter set.";
  const warmup = sets.reduce((longest, set) => Math.max(
    longest,
    strategy === "sma_cross" ? set.slow + 1 : strategy === "ma_deviation" ? set.period : set.period + 1
  ), 0);
  if (2 * warmup > search.train_bars) return "Train bars must be at least twice the longest indicator period.";
  const folds = Math.floor((history - search.train_bars) / search.test_bars);
  return sets.length * folds * search.train_bars > 250000
    ? "The search is too large; use fewer values or fewer, longer windows."
    : null;
}

function wholeNumber(value: unknown, low: number, high: number): value is number {
  return typeof value === "number" && Number.isInteger(value) && value >= low && value <= high;
}

function validateWalkForward(
  input: unknown,
  parameters: string[],
  issues: ContractIssue[]
): WalkForwardRequest | null {
  const fail = (message: string) => {
    issues.push(issue("walk_forward", message));
    return null;
  };
  if (!input || typeof input !== "object" || Array.isArray(input)) {
    return fail("Walk-forward settings must be an object.");
  }
  const { train_bars = 300, test_bars = 100, objective = "sharpe", grid, ...extra } =
    input as Record<string, unknown>;
  if (Object.keys(extra).length > 0) return fail("Walk-forward settings must be an object.");
  if (!wholeNumber(train_bars, 50, 900)) return fail("Train bars must be a whole number from 50 to 900.");
  if (!wholeNumber(test_bars, 10, 500)) return fail("Test bars must be a whole number from 10 to 500.");
  if (objective !== "sharpe" && objective !== "return") return fail("Walk-forward settings must be an object.");
  if (!grid || typeof grid !== "object" || Array.isArray(grid)) {
    return fail("List at least one value to try for a parameter.");
  }
  const entries = Object.entries(grid as Record<string, unknown>);
  if (entries.length === 0) return fail("List at least one value to try for a parameter.");
  for (const [name, values] of entries) {
    if (!parameters.includes(name)) return fail("Unexpected strategy parameter.");
    if (
      !Array.isArray(values) || values.length < 1 || values.length > 20 ||
      !values.every((value) => wholeNumber(value, 0, 400))
    ) {
      return fail("Each parameter takes 1 to 20 whole numbers to try.");
    }
  }
  return { train_bars, test_bars, objective, grid: grid as Record<string, number[]> };
}

const FRACTION_RE = /^[0-9]+(\.[0-9]+)?$/;

/**
 * Formats a contract drawdown fraction decimal string (e.g. "0.004955") as a
 * display percentage rounded half-up to 2 decimal places (e.g. "0.50%").
 * Uses exact BigInt decimal arithmetic at the display boundary.
 */
export function formatDrawdownPercent(fraction: string | null | undefined): string {
  if (typeof fraction !== "string") return "—";
  const trimmed = fraction.trim();
  if (!FRACTION_RE.test(trimmed)) return "—";

  const [intPart, fracPart = ""] = trimmed.split(".");
  // Multiply by 100 (shift decimal point right by 2) and keep 2 display decimals
  // plus 1 extra digit for half-up rounding => 4 fractional digits from original.
  const padded = fracPart.padEnd(5, "0");
  const shiftedDigits = intPart + padded.slice(0, 4);
  const roundDigit = Number(padded[4]);
  let scaled = BigInt(shiftedDigits);
  if (roundDigit >= 5) {
    scaled += 1n;
  }

  const whole = scaled / 100n;
  const hundredths = (scaled % 100n).toString().padStart(2, "0");
  return `${whole.toString()}.${hundredths}%`;
}
