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
  const [maValues, setMaValues] = React.useState<[string, string, string]>(["—", "—", "—"]);
  const [analysisOn, setAnalysisOn] = React.useState(true);
  const [entryPct, setEntryPct] = React.useState(String(MA_DEVIATION_DEFAULTS.entry_pct));
  const [stopPct, setStopPct] = React.useState(String(MA_DEVIATION_DEFAULTS.stop_pct));
  const [analysis, setAnalysis] = React.useState<MaDeviationState | null>(null);
  const [latestFill, setLatestFill] = React.useState<string | null>(null);
  const [latestSignals, setLatestSignals] = React.useState<MaDeviationSignal[]>([]);
  const rule = React.useMemo(() => {
    const params = { ...MA_DEVIATION_DEFAULTS, entry_pct: Number(entryPct), stop_pct: Number(stopPct) };
    return validMaDeviation(params) ? params : null;
  }, [entryPct, stopPct]);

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
    const data = [...candles]
      .sort((a, b) => a.time - b.time)
      .map((candle) => ({
        time: candle.time as UTCTimestamp,
        open: toPlotNumber(candle.open),
        high: toPlotNumber(candle.high),
        low: toPlotNumber(candle.low),
        close: toPlotNumber(candle.close),
      }));
    series.setData(data);
    const averages = [7, 25, 99].map((period) => data.flatMap((point, index) => {
      if (index + 1 < period) return [];
      const value = data.slice(index + 1 - period, index + 1)
        .reduce((sum, candle) => sum + candle.close, 0) / period;
      return [{ time: point.time, value }];
    }));
    setMaValues(averages.map((rows) => formatPrice(rows.at(-1)?.value)) as [string, string, string]);
    [accent, textMuted, getCssVar("--text")].forEach((color, index) => {
      const line = chart.addSeries(LineSeries, {
        color, lineWidth: 1, priceLineVisible: false, lastValueVisible: false,
      });
      line.setData(averages[index]);
    });
    const volume = chart.addSeries(HistogramSeries, {
      priceScaleId: "volume",
      priceFormat: { type: "volume" },
    });
    volume.setData([...candles].sort((a, b) => a.time - b.time).map((candle) => ({
      time: candle.time as UTCTimestamp,
      value: toPlotNumber(candle.volume),
      color: Number(candle.close) >= Number(candle.open) ? positive : negative,
    })));
    chart.priceScale("volume").applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });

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
  }, [analysisOn, candles, interval, orders, rule, symbol, t]);

  return (
    <Card className={`flex h-[480px] flex-col overflow-hidden ${className ?? ""}`}>
      <CardHeader className="shrink-0 gap-3">
        <div className="min-w-0 flex-1">
          <CardTitle>{symbol} · {interval} Binance Spot candles</CardTitle>
          <CardDescription>Open bars refresh every {interval === "1m" ? 10 : 30} seconds. Volume and moving averages are calculated from visible candles.</CardDescription>
          <div className="mt-1 flex flex-wrap gap-x-3 gap-y-1 font-mono text-[10px]">
            <span className="text-accent">MA(7) {maValues[0]}</span>
            <span className="text-text-muted">MA(25) {maValues[1]}</span>
            <span className="rounded bg-[var(--surface)] px-1 text-text">MA(99) {maValues[2]}</span>
            {latestFill && <span className={latestFill.startsWith("▲") ? "text-[var(--positive)]" : "text-[var(--negative)]"}>{latestFill}</span>}
          </div>
          <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-[10px]" aria-label={t("chart.analysis")}>
            <label className="flex items-center gap-1">
              <input type="checkbox" checked={analysisOn} onChange={(event) => setAnalysisOn(event.target.checked)} />
              {t("chart.analysis")}
            </label>
            {analysisOn && <>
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
            </>}
          </div>
        </div>
        <div className="flex shrink-0 flex-wrap gap-1" aria-label="Chart intervals">
          {(["1m", "15m", "1h", "4h", "1d", "1w"] as const).map((value) => (
            <button key={value} type="button" aria-pressed={interval === value}
              onClick={() => onIntervalChange(value)}
              className={`h-8 rounded px-2 text-xs font-medium ${interval === value
                ? "bg-[var(--accent)] text-[var(--accent-fg)]"
                : "text-[var(--bar-muted)] hover:bg-white/10 hover:text-white"}`}>
              {value === "1d" ? "1D" : value === "1w" ? "1W" : value}
            </button>
          ))}
        </div>
      </CardHeader>
      <CardContent className="min-h-0 flex-1">
        {candles.length === 0 ? (
          <div className="flex h-full items-center justify-center rounded border border-dashed border-[var(--border)] text-sm text-[var(--text-muted)]">
            {t("chart.waiting")}
          </div>
        ) : (
          <div
            ref={containerRef}
            className="h-full w-full"
            aria-label={t("chart.marketAria", { symbol, interval })}
          />
        )}
      </CardContent>
    </Card>
  );
}
