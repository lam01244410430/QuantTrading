"use client";

import * as React from "react";
import {
  CandlestickSeries,
  ColorType,
  createChart,
  createSeriesMarkers,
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
  PaperTradeOrder,
  SimulatedFill,
} from "@/lib/types";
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
          text: `${fill.side} ${fill.units} @ ${fill.price}`,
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
      priceFormat: { type: "price", precision: 2, minMove: 0.01 },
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
            Charts by TradingView
          </a>
        </CardHeader>
        <CardContent>
          {candles.length === 0 ? (
            <div className="flex h-[320px] items-center justify-center rounded border border-dashed border-[var(--border)] text-sm text-[var(--text-muted)]">
              No synthetic candle series loaded yet.
            </div>
          ) : (
            <div
              ref={ohlcContainerRef}
              className="w-full"
              aria-label="OHLC Candlestick Chart with Simulated Fill Markers"
            />
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader className="flex flex-row items-center justify-between gap-4 pb-3">
          <div>
            <CardTitle>
              {equityMode === "equity" ? "Equity Curve" : "Cumulative Net PnL"}
            </CardTitle>
            <CardDescription>
              Mark-to-market simulated equity vs starting capital ({startingCapital}).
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
              Equity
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
              Net PnL
            </button>
          </div>
        </CardHeader>
        <CardContent>
          {equityCurve.length === 0 ? (
            <div className="flex h-[260px] items-center justify-center rounded border border-dashed border-[var(--border)] text-sm text-[var(--text-muted)]">
              Run a backtest to render the equity curve.
            </div>
          ) : (
            <div
              ref={equityContainerRef}
              className="w-full"
              aria-label="Equity Curve and Net PnL Chart"
            />
          )}
        </CardContent>
      </Card>
    </div>
  );
}

export function MarketCandleChart({
  candles,
  symbol,
  interval,
  orders,
}: {
  candles: Candle[];
  symbol: string;
  interval: Interval;
  orders: PaperTradeOrder[];
}) {
  const containerRef = React.useRef<HTMLDivElement | null>(null);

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
      height: 360,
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

    const times = data.map((point) => Number(point.time));
    const firstTime = times[0];
    const lastTime = times[times.length - 1];
    const barSeconds = interval === "15m" ? 900 : 86_400;
    const markers: SeriesMarker<Time>[] = orders
      .filter((order) => order.symbol === symbol && order.status === "filled" && order.filled_at)
      .flatMap((order) => {
        const filledAt = Math.floor(Date.parse(order.filled_at!) / 1000);
        const aligned = Math.floor(filledAt / barSeconds) * barSeconds;
        if (!Number.isFinite(aligned) || aligned < firstTime || aligned > lastTime) return [];
        const candidates = times.filter((time) => time <= aligned);
        const markerTime = candidates[candidates.length - 1];
        if (markerTime === undefined) return [];
        return [{
          time: markerTime as UTCTimestamp as Time,
          position: order.side === "BUY" ? ("belowBar" as const) : ("aboveBar" as const),
          color: order.side === "BUY" ? positive : negative,
          shape: order.side === "BUY" ? ("arrowUp" as const) : ("arrowDown" as const),
          text: `${order.side} ${order.quantity} @ ${order.fill_price ?? ""}`,
        }];
      })
      .sort((a, b) => Number(a.time) - Number(b.time));
    if (markers.length > 0) createSeriesMarkers(series, markers);
    chart.timeScale().fitContent();

    const resizeObserver = new ResizeObserver(() => {
      if (el.clientWidth > 0) chart.applyOptions({ width: el.clientWidth });
    });
    resizeObserver.observe(el);
    return () => {
      resizeObserver.disconnect();
      chart.remove();
    };
  }, [candles, interval, orders, symbol]);

  return (
    <Card>
      <CardHeader className="pb-3">
        <div>
          <CardTitle>{symbol} · {interval} Binance Spot candles</CardTitle>
          <CardDescription>Open bars refresh every 30 seconds. Filled paper orders are marked when visible.</CardDescription>
        </div>
      </CardHeader>
      <CardContent>
        {candles.length === 0 ? (
          <div className="flex h-[360px] items-center justify-center rounded border border-dashed border-[var(--border)] text-sm text-[var(--text-muted)]">
            Waiting for Binance candle data.
          </div>
        ) : (
          <div
            ref={containerRef}
            className="w-full"
            aria-label={`${symbol} ${interval} Binance Spot candlestick chart`}
          />
        )}
      </CardContent>
    </Card>
  );
}
