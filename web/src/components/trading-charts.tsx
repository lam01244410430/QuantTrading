"use client";

import { useI18n } from "@/components/locale-provider";
import * as React from "react";
import {
  CandlestickSeries,
  ColorType,
  createChart,
  createSeriesMarkers,
  HistogramSeries,
  LineSeries,
  LineStyle,
  type IChartApi,
  type SeriesMarker,
  type Time,
  type UTCTimestamp,
} from "lightweight-charts";
import type {
  Candle,
  EquityPoint,
  Interval,
  MarketInterval,
  PaperTradeOrder,
  SimulatedFill,
} from "@/lib/types";
import { formatMoney, formatPrice, formatQty } from "@/lib/format";
import { mapFilledOrdersToCandles } from "@/lib/fill-candles";
import {
  analyzeMaDeviation, MA_DEVIATION_DEFAULTS, validMaDeviation, type MaDeviationSignal, type MaDeviationState,
} from "@/lib/ma-deviation";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Settings } from "lucide-react";
import {
  atr, bollinger, ema, fibonacciLevels, ichimoku, macd, pivotPoints, rsi, sma,
  stochastic, swingLevels, vwap, type IndicatorSeries, type NumericCandle,
} from "@/lib/indicators";
import {
  DEFAULT_TA_SETTINGS, loadTaSettings, saveTaSettings, type TaSettings,
} from "@/lib/ta-settings";
import { TA_LINE_COLORS, TaSettingsPanel } from "@/components/ta-settings-panel";

interface TradingChartsProps {
  candles: Candle[];
  symbol: string;
  interval: Interval;
  fills: SimulatedFill[];
  equityCurve: EquityPoint[];
  startingCapital: string;
}

// Convert decimal strings to JS numbers ONLY at chart plotting time.
function toPlotNumber(decimalStr: string): number {
  return Number(decimalStr);
}

function getCssVar(name: string): string {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}

export function TradingCharts({
  candles,
  symbol,
  interval,
  fills,
  equityCurve,
  startingCapital,
}: TradingChartsProps) {
  const { t } = useI18n();
  const [equityMode, setEquityMode] = React.useState<"equity" | "pnl">("equity");
  const ohlcContainerRef = React.useRef<HTMLDivElement | null>(null);
  const equityContainerRef = React.useRef<HTMLDivElement | null>(null);

  // OHLC Candlestick Chart + Simulated Fill Markers anchored to actual fill_time (UTC Unix seconds)
  React.useEffect(() => {
    const el = ohlcContainerRef.current;
    if (!el || candles.length === 0) return;

    const accent = getCssVar("--accent");
    const positive = getCssVar("--positive");
    const negative = getCssVar("--negative");
    const textMuted = getCssVar("--text-muted");
    const border = getCssVar("--border");
    const borderStrong = getCssVar("--border-strong");
    const surface = getCssVar("--surface");
    const surfaceSubtle = getCssVar("--surface-subtle");
    const fontMono = getCssVar("--font-mono");

    const chart: IChartApi = createChart(el, {
      height: 320,
      layout: {
        background: { type: ColorType.Solid, color: surface },
        textColor: textMuted,
        fontFamily: fontMono,
        fontSize: 11,
      },
      grid: {
        vertLines: { color: surfaceSubtle },
        horzLines: { color: surfaceSubtle },
      },
      rightPriceScale: { borderColor: border },
      timeScale: {
        borderColor: border,
        timeVisible: interval === "15m",
        secondsVisible: false,
      },
      crosshair: {
        vertLine: { color: borderStrong, style: LineStyle.Dashed, labelBackgroundColor: accent },
        horzLine: { color: borderStrong, style: LineStyle.Dashed, labelBackgroundColor: accent },
      },
    });

    const candleSeries = chart.addSeries(CandlestickSeries, {
      upColor: positive,
      downColor: negative,
      borderVisible: false,
      wickUpColor: positive,
      wickDownColor: negative,
    });

    const ohlcData = [...candles]
      .sort((a, b) => a.time - b.time)
      .map((c) => ({
        time: c.time as UTCTimestamp,
        open: toPlotNumber(c.open),
        high: toPlotNumber(c.high),
        low: toPlotNumber(c.low),
        close: toPlotNumber(c.close),
      }));

    candleSeries.setData(ohlcData);

    // Anchor BUY/SELL markers strictly to actual simulated execution fill_time (never signal_time)
    if (fills.length > 0) {
      const markers: SeriesMarker<Time>[] = fills
        .map((fill) => ({
          time: fill.fill_time as UTCTimestamp as Time,
          position: fill.side === "BUY" ? ("belowBar" as const) : ("aboveBar" as const),
          color: fill.side === "BUY" ? positive : negative,
          shape: fill.side === "BUY" ? ("arrowUp" as const) : ("arrowDown" as const),
          text: `${fill.side} ${formatQty(fill.units)} @ ${formatPrice(fill.price)}`,
        }))
        .sort((a, b) => Number(a.time) - Number(b.time));

      createSeriesMarkers(candleSeries, markers);
    }

    chart.timeScale().fitContent();

    const resizeObserver = new ResizeObserver(() => {
      if (el.clientWidth > 0) {
        chart.applyOptions({ width: el.clientWidth });
        chart.timeScale().fitContent();
      }
    });
    resizeObserver.observe(el);

    return () => {
      resizeObserver.disconnect();
      chart.remove();
    };
  }, [candles, fills, interval]);

  // Equity Curve / Cumulative PnL Chart
  React.useEffect(() => {
    const el = equityContainerRef.current;
    if (!el || equityCurve.length === 0) return;

    const accent = getCssVar("--accent");
    const positive = getCssVar("--positive");
    const negative = getCssVar("--negative");
    const textMuted = getCssVar("--text-muted");
    const border = getCssVar("--border");
    const borderStrong = getCssVar("--border-strong");
    const surface = getCssVar("--surface");
    const surfaceSubtle = getCssVar("--surface-subtle");
    const fontMono = getCssVar("--font-mono");

    const startCap = toPlotNumber(startingCapital);
    const lastEquity = toPlotNumber(equityCurve[equityCurve.length - 1].equity);
    const isPositivePnl = lastEquity >= startCap;

    const chart: IChartApi = createChart(el, {
      height: 260,
      layout: {
        background: { type: ColorType.Solid, color: surface },
        textColor: textMuted,
        fontFamily: fontMono,
        fontSize: 11,
      },
      grid: {
        vertLines: { color: surfaceSubtle },
        horzLines: { color: surfaceSubtle },
      },
      rightPriceScale: { borderColor: border },
      timeScale: {
        borderColor: border,
        timeVisible: interval === "15m",
        secondsVisible: false,
      },
      crosshair: {
        vertLine: { color: borderStrong, style: LineStyle.Dashed, labelBackgroundColor: accent },
        horzLine: { color: borderStrong, style: LineStyle.Dashed, labelBackgroundColor: accent },
      },
    });

    const lineSeries = chart.addSeries(LineSeries, {
      color: equityMode === "equity" ? accent : isPositivePnl ? positive : negative,
      lineWidth: 2,
      priceFormat: {
        type: "custom",
        minMove: 0.01,
        formatter: (value: number) => formatMoney(value),
      },
    });

    const seriesData = [...equityCurve]
      .sort((a, b) => a.time - b.time)
      .map((point) => ({
        time: point.time as UTCTimestamp,
        value:
          equityMode === "equity"
            ? toPlotNumber(point.equity)
            : Number((toPlotNumber(point.equity) - startCap).toFixed(2)),
      }));

    lineSeries.setData(seriesData);

    if (equityMode === "equity") {
      lineSeries.createPriceLine({
        price: startCap,
        color: borderStrong,
        lineWidth: 1,
        lineStyle: LineStyle.Dashed,
        axisLabelVisible: true,
        title: "Start",
      });
    } else {
      lineSeries.createPriceLine({
        price: 0,
        color: borderStrong,
        lineWidth: 1,
        lineStyle: LineStyle.Dashed,
        axisLabelVisible: true,
        title: "0.00",
      });
    }

    chart.timeScale().fitContent();

    const resizeObserver = new ResizeObserver(() => {
      if (el.clientWidth > 0) {
        chart.applyOptions({ width: el.clientWidth });
        chart.timeScale().fitContent();
      }
    });
    resizeObserver.observe(el);

    return () => {
      resizeObserver.disconnect();
      chart.remove();
    };
  }, [equityCurve, equityMode, interval, startingCapital]);

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader className="flex flex-row items-center justify-between gap-4 pb-3">
          <div>
            <CardTitle>
              {symbol} OHLC ({interval}) &amp; Simulated Fills
            </CardTitle>
            <CardDescription>
              BUY/SELL markers anchored to actual execution fill_time (UTC Unix seconds).
            </CardDescription>
          </div>
          <a
            href="https://www.tradingview.com/"
            target="_blank"
            rel="noopener noreferrer"
            className="text-meta text-[var(--text-muted)] underline decoration-[var(--border)] underline-offset-4 hover:text-[var(--text)]"
          >
            {t("chart.by")}
          </a>
        </CardHeader>
        <CardContent>
          {candles.length === 0 ? (
            <div className="flex h-[320px] items-center justify-center rounded border border-dashed border-[var(--border)] text-sm text-[var(--text-muted)]">
              {t("chart.noSynth")}
            </div>
          ) : (
            <div
              ref={ohlcContainerRef}
              className="w-full"
              aria-label={t("chart.ohlcAria")}
            />
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader className="flex flex-row items-center justify-between gap-4 pb-3">
          <div>
            <CardTitle>
              {equityMode === "equity" ? t("chart.equityCurve") : t("chart.cumPnl")}
            </CardTitle>
            <CardDescription>
              {t("chart.equityDesc", { amount: formatMoney(startingCapital) })}
            </CardDescription>
          </div>
          <div className="flex items-center gap-1 rounded border border-[var(--border)] bg-surface-subtle p-0.5 text-meta">
            <button
              type="button"
              onClick={() => setEquityMode("equity")}
              className={`rounded px-2.5 py-1 font-medium transition-colors ${
                equityMode === "equity"
                  ? "bg-[var(--surface)] text-[var(--text)]"
                  : "text-[var(--text-muted)] hover:text-[var(--text)]"
              }`}
            >
              {t("common.equity")}
            </button>
            <button
              type="button"
              onClick={() => setEquityMode("pnl")}
              className={`rounded px-2.5 py-1 font-medium transition-colors ${
                equityMode === "pnl"
                  ? "bg-[var(--surface)] text-[var(--text)]"
                  : "text-[var(--text-muted)] hover:text-[var(--text)]"
              }`}
            >
              {t("common.netPnl")}
            </button>
          </div>
        </CardHeader>
        <CardContent>
          {equityCurve.length === 0 ? (
            <div className="flex h-[260px] items-center justify-center rounded border border-dashed border-[var(--border)] text-sm text-[var(--text-muted)]">
              {t("chart.runFirst")}
            </div>
          ) : (
            <div
              ref={equityContainerRef}
              className="w-full"
              aria-label={t("chart.equityAria")}
            />
          )}
        </CardContent>
      </Card>
    </div>
  );
}

const SIGNAL_DOT = { entry: "bg-[var(--positive)]", target: "bg-[var(--accent)]", stop: "bg-[var(--negative)]" };

interface LegendItem {
  label: string;
  color?: string;
}

const MARKET_INTERVAL_SECONDS: Record<MarketInterval, number> = {
  "1m": 60, "15m": 900, "1h": 3600, "4h": 14400, "1d": 86400, "1w": 604800,
};

export function MarketCandleChart({
  candles,
  symbol,
  interval,
  orders,
  className,
  onIntervalChange,
}: {
  candles: Candle[];
  symbol: string;
  interval: MarketInterval;
  orders: PaperTradeOrder[];
  className?: string;
  onIntervalChange: (interval: MarketInterval) => void;
}) {
  const { t } = useI18n();
  const containerRef = React.useRef<HTMLDivElement | null>(null);
  const [settings, setSettings] = React.useState<TaSettings>(DEFAULT_TA_SETTINGS);
  const [settingsInterval, setSettingsInterval] = React.useState<string | null>(null);
  const [panelOpen, setPanelOpen] = React.useState(false);
  const [legend, setLegend] = React.useState<LegendItem[]>([]);
  const [entryPct, setEntryPct] = React.useState(String(MA_DEVIATION_DEFAULTS.entry_pct));
  const [stopPct, setStopPct] = React.useState(String(MA_DEVIATION_DEFAULTS.stop_pct));
  const [analysis, setAnalysis] = React.useState<MaDeviationState | null>(null);
  const [latestFill, setLatestFill] = React.useState<string | null>(null);
  const [latestSignals, setLatestSignals] = React.useState<MaDeviationSignal[]>([]);
  const rule = React.useMemo(() => {
    const params = { ...MA_DEVIATION_DEFAULTS, entry_pct: Number(entryPct), stop_pct: Number(stopPct) };
    return validMaDeviation(params) ? params : null;
  }, [entryPct, stopPct]);
  const analysisOn = settings.maDeviation.on;
  const paneCount = [settings.rsi.on, settings.macd.on, settings.stochastic.on, settings.atr.on]
    .filter(Boolean).length;

  // Settings persist per interval; load before saving so a stored value is
  // never overwritten by the default during mount or an interval switch.
  React.useEffect(() => {
    setSettings(loadTaSettings(interval));
    setSettingsInterval(interval);
  }, [interval]);
  React.useEffect(() => {
    if (settingsInterval === interval) saveTaSettings(interval, settings);
  }, [interval, settings, settingsInterval]);

  React.useEffect(() => {
    const el = containerRef.current;
    if (!el || candles.length === 0) return;

    const positive = getCssVar("--positive");
    const negative = getCssVar("--negative");
    const textMuted = getCssVar("--text-muted");
    const border = getCssVar("--border");
    const borderStrong = getCssVar("--border-strong");
    const surface = getCssVar("--surface");
    const surfaceSubtle = getCssVar("--surface-subtle");
    const fontMono = getCssVar("--font-mono");
    const accent = getCssVar("--accent");
    const chart: IChartApi = createChart(el, {
      height: el.clientHeight || 360,
      layout: {
        background: { type: ColorType.Solid, color: surface },
        textColor: textMuted,
        fontFamily: fontMono,
        fontSize: 11,
        panes: { separatorColor: border, separatorHoverColor: borderStrong },
      },
      grid: {
        vertLines: { color: surfaceSubtle },
        horzLines: { color: surfaceSubtle },
      },
      rightPriceScale: { borderColor: border },
      timeScale: {
        borderColor: border,
        timeVisible: interval !== "1d" && interval !== "1w",
        // Room for a fill arrow on the newest candle, which is wider than the candle itself.
        rightOffset: 2,
        secondsVisible: false,
      },
      crosshair: {
        vertLine: { color: borderStrong, style: LineStyle.Dashed, labelBackgroundColor: accent },
        horzLine: { color: borderStrong, style: LineStyle.Dashed, labelBackgroundColor: accent },
      },
    });
    const series = chart.addSeries(CandlestickSeries, {
      upColor: positive,
      downColor: negative,
      borderVisible: false,
      wickUpColor: positive,
      wickDownColor: negative,
    });
    const numeric: NumericCandle[] = [...candles]
      .sort((a, b) => a.time - b.time)
      .map((candle) => ({
        time: candle.time,
        open: toPlotNumber(candle.open),
        high: toPlotNumber(candle.high),
        low: toPlotNumber(candle.low),
        close: toPlotNumber(candle.close),
        volume: toPlotNumber(candle.volume),
      }));
    const data = numeric.map((candle) => ({
      time: candle.time as UTCTimestamp,
      open: candle.open,
      high: candle.high,
      low: candle.low,
      close: candle.close,
    }));
    series.setData(data);
    const closes = numeric.map((candle) => candle.close);
    const legendItems: LegendItem[] = [];
    const lastValue = (values: IndicatorSeries) => {
      for (let i = values.length - 1; i >= 0; i -= 1) {
        if (values[i] !== null) return values[i] as number;
      }
      return undefined;
    };
    const addLine = (
      values: IndicatorSeries,
      color: string,
      options: { paneIndex?: number; dashed?: boolean; width?: 1 | 2 } = {},
    ) => {
      const line = chart.addSeries(LineSeries, {
        color,
        lineWidth: options.width ?? 1,
        lineStyle: options.dashed ? LineStyle.Dashed : LineStyle.Solid,
        priceLineVisible: false,
        lastValueVisible: false,
      }, options.paneIndex);
      line.setData(values.flatMap((value, index) =>
        value === null ? [] : [{ time: numeric[index].time as UTCTimestamp, value }]));
      return line;
    };

    // Trend overlays (standard formulas in @/lib/indicators, cited there).
    if (settings.ema.on) {
      settings.ema.periods.forEach((period, index) => {
        const values = ema(closes, period);
        addLine(values, TA_LINE_COLORS.ema[index]);
        legendItems.push({ label: `EMA(${period}) ${formatPrice(lastValue(values))}`, color: TA_LINE_COLORS.ema[index] });
      });
    }
    if (settings.sma.on) {
      settings.sma.periods.forEach((period, index) => {
        const values = sma(closes, period);
        addLine(values, TA_LINE_COLORS.sma[index]);
        legendItems.push({ label: `SMA(${period}) ${formatPrice(lastValue(values))}`, color: TA_LINE_COLORS.sma[index] });
      });
    }
    if (settings.bollinger.on) {
      const bands = bollinger(closes, settings.bollinger.period, settings.bollinger.mult);
      addLine(bands.upper, TA_LINE_COLORS.bollinger, { dashed: true });
      addLine(bands.middle, TA_LINE_COLORS.bollinger);
      addLine(bands.lower, TA_LINE_COLORS.bollinger, { dashed: true });
      legendItems.push({
        label: `BB(${settings.bollinger.period},${settings.bollinger.mult}) ${formatPrice(lastValue(bands.lower))}–${formatPrice(lastValue(bands.upper))}`,
        color: TA_LINE_COLORS.bollinger,
      });
    }
    if (settings.vwap.on) {
      const { values, partialCurrentDay } = vwap(numeric);
      addLine(values, TA_LINE_COLORS.vwap);
      legendItems.push({
        label: `${partialCurrentDay ? t("chart.ta.vwapPartial") : "VWAP"} ${formatPrice(lastValue(values))}`,
        color: TA_LINE_COLORS.vwap,
      });
    }
    if (settings.ichimoku.on) {
      const cloud = ichimoku(numeric);
      addLine(cloud.tenkan, TA_LINE_COLORS.ichimoku.tenkan);
      addLine(cloud.kijun, TA_LINE_COLORS.ichimoku.kijun);
      // Senkou spans plot 26 periods ahead, Chikou 26 back (Hosoda); future
      // timestamps use the median candle spacing. Lines only, no cloud fill.
      const spacings = numeric.slice(1).map((candle, index) => candle.time - numeric[index].time)
        .sort((a, b) => a - b);
      const step = spacings[Math.floor(spacings.length / 2)] ?? 0;
      const shifted = (values: IndicatorSeries, color: string, periods: number) => {
        const line = chart.addSeries(LineSeries, {
          color, lineWidth: 1, priceLineVisible: false, lastValueVisible: false,
        });
        line.setData(values.flatMap((value, index) => {
          const time = numeric[index].time + periods * step;
          return value === null || time < numeric[0].time
            ? []
            : [{ time: time as UTCTimestamp, value }];
        }));
      };
      shifted(cloud.senkouA, TA_LINE_COLORS.ichimoku.senkouA, cloud.displacement);
      shifted(cloud.senkouB, TA_LINE_COLORS.ichimoku.senkouB, cloud.displacement);
      shifted(cloud.chikou, TA_LINE_COLORS.ichimoku.chikou, -cloud.displacement);
      legendItems.push({
        label: `Ichimoku ${formatPrice(lastValue(cloud.tenkan))} / ${formatPrice(lastValue(cloud.kijun))}`,
        color: TA_LINE_COLORS.ichimoku.kijun,
      });
    }

    // Support/resistance, Fibonacci, pivots: dashed price lines with axis labels.
    if (settings.sr.on) {
      const levels = swingLevels(numeric, settings.sr.sensitivity, settings.sr.levels);
      levels.resistance.forEach((level) => {
        series.createPriceLine({
          price: level.price, color: negative, lineWidth: 1, lineStyle: LineStyle.Dashed,
          axisLabelVisible: true, title: t("chart.ta.resistance"),
        });
        legendItems.push({
          label: `${t("chart.ta.resistance")} ${formatPrice(level.price)} · ${t("chart.ta.touches", { count: level.touches })}`,
          color: negative,
        });
      });
      levels.support.forEach((level) => {
        series.createPriceLine({
          price: level.price, color: positive, lineWidth: 1, lineStyle: LineStyle.Dashed,
          axisLabelVisible: true, title: t("chart.ta.support"),
        });
        legendItems.push({
          label: `${t("chart.ta.support")} ${formatPrice(level.price)} · ${t("chart.ta.touches", { count: level.touches })}`,
          color: positive,
        });
      });
    }
    if (settings.fibonacci.on) {
      const fib = fibonacciLevels(numeric);
      fib?.levels.forEach(({ ratio, price }) => {
        series.createPriceLine({
          price, color: TA_LINE_COLORS.fibonacci, lineWidth: 1, lineStyle: LineStyle.Dotted,
          axisLabelVisible: true, title: `${(ratio * 100).toFixed(1)}%`,
        });
      });
      const golden = fib?.levels.find((level) => level.ratio === 0.618);
      if (golden) {
        legendItems.push({ label: `Fib 61.8% ${formatPrice(golden.price)}`, color: TA_LINE_COLORS.fibonacci });
      }
    }
    if (settings.pivot.on) {
      const pivots = pivotPoints(numeric, MARKET_INTERVAL_SECONDS[interval]);
      if (pivots) {
        ([["R2", pivots.r2], ["R1", pivots.r1], ["P", pivots.p], ["S1", pivots.s1], ["S2", pivots.s2]] as const)
          .forEach(([title, price]) => {
            series.createPriceLine({
              price, color: TA_LINE_COLORS.pivot, lineWidth: 1,
              lineStyle: title === "P" ? LineStyle.Solid : LineStyle.Dashed,
              axisLabelVisible: true, title,
            });
          });
        legendItems.push({ label: `Pivot ${formatPrice(pivots.p)}`, color: TA_LINE_COLORS.pivot });
      }
    }

    if (settings.volume.on) {
      const volume = chart.addSeries(HistogramSeries, {
        priceScaleId: "volume",
        priceFormat: { type: "volume" },
      });
      volume.setData(numeric.map((candle) => ({
        time: candle.time as UTCTimestamp,
        value: candle.volume,
        color: candle.close >= candle.open ? positive : negative,
      })));
      chart.priceScale("volume").applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });
    }

    // Momentum oscillators, each in its own pane below the price pane.
    let nextPane = 1;
    if (settings.rsi.on) {
      const values = rsi(closes, settings.rsi.period);
      const line = addLine(values, TA_LINE_COLORS.rsi, { paneIndex: nextPane });
      [30, 70].forEach((price) => line.createPriceLine({
        price, color: borderStrong, lineWidth: 1, lineStyle: LineStyle.Dashed,
        axisLabelVisible: true, title: String(price),
      }));
      legendItems.push({
        label: `RSI(${settings.rsi.period}) ${lastValue(values)?.toFixed(1) ?? "—"}`,
        color: TA_LINE_COLORS.rsi,
      });
      nextPane += 1;
    }
    if (settings.macd.on) {
      const result = macd(closes, settings.macd.fast, settings.macd.slow, settings.macd.signal);
      const histogram = chart.addSeries(HistogramSeries, {
        priceLineVisible: false, lastValueVisible: false,
      }, nextPane);
      histogram.setData(result.histogram.flatMap((value, index) =>
        value === null ? [] : [{
          time: numeric[index].time as UTCTimestamp,
          value,
          color: value >= 0 ? positive : negative,
        }]));
      addLine(result.macd, TA_LINE_COLORS.macd, { paneIndex: nextPane });
      addLine(result.signal, TA_LINE_COLORS.macdSignal, { paneIndex: nextPane });
      const lastHistogram = lastValue(result.histogram);
      legendItems.push({
        label: `MACD ${lastHistogram === undefined ? "—" : lastHistogram >= 0 ? "▲" : "▼"}`,
        color: TA_LINE_COLORS.macd,
      });
      nextPane += 1;
    }
    if (settings.stochastic.on) {
      const result = stochastic(numeric, settings.stochastic.period);
      const line = addLine(result.k, TA_LINE_COLORS.stochasticK, { paneIndex: nextPane });
      addLine(result.d, TA_LINE_COLORS.stochasticD, { paneIndex: nextPane });
      [20, 80].forEach((price) => line.createPriceLine({
        price, color: borderStrong, lineWidth: 1, lineStyle: LineStyle.Dashed,
        axisLabelVisible: true, title: String(price),
      }));
      legendItems.push({
        label: `Stoch(${settings.stochastic.period}) ${lastValue(result.k)?.toFixed(1) ?? "—"}`,
        color: TA_LINE_COLORS.stochasticK,
      });
      nextPane += 1;
    }
    if (settings.atr.on) {
      const values = atr(numeric, settings.atr.period);
      addLine(values, TA_LINE_COLORS.atr, { paneIndex: nextPane });
      legendItems.push({
        label: `ATR(${settings.atr.period}) ${formatPrice(lastValue(values))}`,
        color: TA_LINE_COLORS.atr,
      });
      nextPane += 1;
    }
    if (nextPane > 1) {
      const panes = chart.panes();
      panes[0]?.setStretchFactor(3);
      panes.slice(1).forEach((pane) => pane.setStretchFactor(1));
    }
    setLegend(legendItems);

    const candleTimes = data.map((point) => Number(point.time));
    // Marker text is clipped at the right edge, where recent fills sit; the header names the latest fill instead.
    const fills = mapFilledOrdersToCandles(orders, symbol, candleTimes);
    const lastFill = fills.reduce<(typeof fills)[number] | null>(
      (latest, fill) => (
        latest === null || Date.parse(fill.order.filled_at ?? "") > Date.parse(latest.order.filled_at ?? "") ? fill : latest
      ), null,
    )?.order;
    setLatestFill(lastFill
      ? `${lastFill.side === "BUY" ? "▲" : "▼"} ${lastFill.side} ${formatQty(lastFill.quantity)} @ ${formatPrice(lastFill.fill_price)}`
      : null);
    const markers: SeriesMarker<Time>[] = fills.map(({ order, time }) => ({
      time: time as UTCTimestamp as Time,
      position: order.side === "BUY" ? ("belowBar" as const) : ("aboveBar" as const),
      color: order.side === "BUY" ? positive : negative,
      shape: order.side === "BUY" ? ("arrowUp" as const) : ("arrowDown" as const),
    }));
    let state: MaDeviationState | null = null;
    let latest: MaDeviationSignal[] = [];
    const signalColors = { entry: positive, target: accent, stop: negative };
    if (analysisOn && rule) {
      const result = analyzeMaDeviation(data.map((point) => ({ time: Number(point.time), close: point.close })), rule);
      state = result.last;
      ([["entry", positive], ["stop", negative]] as const).forEach(([key, color]) => {
        const line = chart.addSeries(LineSeries, {
          color, lineWidth: 1, lineStyle: LineStyle.Dashed, priceLineVisible: false, lastValueVisible: false,
        });
        line.setData(result.bands.map((band) => ({ time: band.time as UTCTimestamp, value: band[key] })));
      });
      // Marker text overprints on neighbouring candles, so markers are shape and colour only and the header names the latest two.
      latest = (["BUY", "SELL"] as const).flatMap((side) => result.signals.findLast((item) => item.side === side) ?? []);
      markers.push(...result.signals.map((item) => ({
        time: item.time as UTCTimestamp as Time,
        position: item.side === "BUY" ? ("belowBar" as const) : ("aboveBar" as const),
        color: signalColors[item.reason],
        shape: item.reason === "stop" ? ("square" as const) : ("circle" as const),
      })));
    }
    setLatestSignals(latest);
    setAnalysis(state);
    markers.sort((a, b) => Number(a.time) - Number(b.time));
    if (markers.length > 0) createSeriesMarkers(series, markers);
    chart.timeScale().fitContent();

    const resizeObserver = new ResizeObserver(() => {
      if (el.clientWidth > 0) {
        chart.applyOptions({ width: el.clientWidth, height: el.clientHeight || 360 });
        chart.timeScale().fitContent();
      }
    });
    resizeObserver.observe(el);
    return () => {
      resizeObserver.disconnect();
      chart.remove();
    };
  }, [analysisOn, candles, interval, orders, rule, settings, symbol, t]);

  return (
    <Card
      className={`relative flex flex-col overflow-hidden ${className ?? ""}`}
      style={{ height: 480 + Math.min(paneCount, 4) * 110 }}
    >
      <CardHeader className="shrink-0 gap-3">
        <div className="min-w-0 flex-1">
          <CardTitle>{t("chart.marketTitle", { symbol, interval })}</CardTitle>
          <CardDescription>{t("chart.marketDesc", { seconds: interval === "1m" ? 10 : 30 })}</CardDescription>
          <div className="mt-1 flex flex-wrap gap-x-3 gap-y-1 font-mono text-[10px]">
            {legend.map((item) => (
              <span key={item.label} style={item.color ? { color: item.color } : undefined}>{item.label}</span>
            ))}
            {latestFill && <span className={latestFill.startsWith("▲") ? "text-[var(--positive)]" : "text-[var(--negative)]"}>{latestFill}</span>}
          </div>
          {analysisOn && (
            <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-[10px]" aria-label={t("chart.analysis")}>
              <span>{t("chart.analysis")}</span>
              {([["common.entryPct", entryPct, setEntryPct], ["common.stopPct", stopPct, setStopPct]] as const).map(([key, value, set]) =>
                <label key={key} className="flex items-center gap-1">{t(key)}
                  <input className="h-5 w-10 rounded border border-border-strong bg-surface px-1 font-mono text-text"
                    inputMode="numeric" value={value} aria-invalid={rule === null}
                    onChange={(event) => set(event.target.value)} />
                </label>)}
              {analysis ? <span className="font-mono" role="status" title={t("chart.analysisNote")}>
                {t("chart.analysisLine", {
                  trend: t(`chart.trend.${analysis.trend}`), deviation: analysis.deviationPct.toFixed(2),
                  period: MA_DEVIATION_DEFAULTS.period,
                  state: t(analysis.holding ? "chart.state.holding" : "chart.state.waiting"),
                })}
                {" · "}
                {t("chart.analysisLevels", {
                  entry: formatPrice(analysis.entry), target: formatPrice(analysis.target), stop: formatPrice(analysis.stop),
                })}
              </span> : rule && <span>{t("chart.analysisShort", { period: MA_DEVIATION_DEFAULTS.period })}</span>}
              {analysis && <span className="flex flex-wrap gap-x-3 font-mono">
                {(["entry", "target", "stop"] as const).map((reason) => {
                  const signal = latestSignals.find((item) => item.reason === reason);
                  return <span key={reason} className="flex items-center gap-1">
                    <span aria-hidden className={`inline-block h-2 w-2 ${reason === "stop" ? "" : "rounded-full"} ${SIGNAL_DOT[reason]}`} />
                    {t(`chart.signal.${reason}`)}
                    {signal && ` ${formatPrice(signal.price)} · ${new Date(signal.time * 1000).toISOString().slice(0, interval === "1d" || interval === "1w" ? 10 : 16).replace("T", " ")}`}
                  </span>;
                })}
              </span>}
            </div>
          )}
        </div>
        <div className="flex shrink-0 flex-wrap items-start gap-1" aria-label="Chart intervals">
          {(["1m", "15m", "1h", "4h", "1d", "1w"] as const).map((value) => (
            <button key={value} type="button" aria-pressed={interval === value}
              onClick={() => onIntervalChange(value)}
              className={`h-8 rounded px-2 text-xs font-medium ${interval === value
                ? "bg-[var(--accent)] text-[var(--accent-fg)]"
                : "text-[var(--bar-muted)] hover:bg-white/10 hover:text-white"}`}>
              {value === "1d" ? "1D" : value === "1w" ? "1W" : value}
            </button>
          ))}
          <button
            type="button"
            aria-label={t("chart.ta.settings")}
            aria-expanded={panelOpen}
            onClick={() => setPanelOpen((open) => !open)}
            className={`flex h-8 w-8 items-center justify-center rounded ${
              panelOpen
                ? "bg-[var(--accent)] text-[var(--accent-fg)]"
                : "text-[var(--bar-muted)] hover:bg-white/10 hover:text-white"
            }`}
          >
            <Settings className="h-4 w-4" aria-hidden />
          </button>
        </div>
      </CardHeader>
      <CardContent className="relative min-h-0 flex-1">
        {candles.length === 0 ? (
          <div role="status" className="flex h-full items-center justify-center rounded border border-dashed border-[var(--border)] text-sm text-[var(--text-muted)]">
            {t("chart.waiting")}
          </div>
        ) : (
          <div
            ref={containerRef}
            className="h-full w-full"
            aria-label={t("chart.marketAria", { symbol, interval })}
          />
        )}
        {panelOpen && (
          <div className="absolute right-3 top-1 z-20 max-h-[calc(100%-0.5rem)] overflow-y-auto">
            <TaSettingsPanel settings={settings} onChange={setSettings} t={t} candleCount={candles.length} />
          </div>
        )}
      </CardContent>
    </Card>
  );
}
