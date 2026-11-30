"use client";

import * as React from "react";
import { useRouter } from "next/navigation";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import type {
  Candle,
  MarketDepth,
  MarketInterval,
  MarketQuote,
  MarketTicker,
  MarketTrades,
  PaperAccount,
  PaperOrderRequest,
  PaperOrderType,
  PaperSide,
  PaperTradeOrder,
} from "@/lib/types";
import { TradeChart } from "@/components/trade/chart";
import { TickerBar } from "@/components/trade/ticker-bar";
import { OrderBook } from "@/components/trade/order-book";
import { MarketTradesPanel } from "@/components/trade/market-trades";
import { MarketList } from "@/components/trade/market-list";
import { OrdersPanel } from "@/components/trade/orders-panel";
import { OrderForm } from "@/components/trade/order-form";

const NO_STORE = { cache: "no-store" as const };

function formatAmount(value: string | null | undefined): string {
  if (value === null || value === undefined || value === "") return "—";
  const parsed = Number(value);
  return Number.isFinite(parsed)
    ? parsed.toLocaleString("en-US", { maximumFractionDigits: 8 })
    : value;
}

function formatChange(value: string | null): string {
  if (value === null) return "24h n/a";
  const parsed = Number(value);
  if (!Number.isFinite(parsed)) return "24h n/a";
  return `24h ${parsed >= 0 ? "+" : ""}${parsed.toFixed(2)}%`;
}

function safeError(status: number, detail: unknown): string {
  if (status === 409) return "409 — Insufficient available balance.";
  if (status === 503) return "503 — Price unavailable. Wait for a recent Binance candle.";
  if (status === 422 && detail === "min_notional") return "422 — Order notional must be at least 5 USDT.";
  if (status === 422) return "422 — Check the symbol, quantity, and order fields.";
  if (typeof detail === "string" && detail) return detail;
  return `Request failed (${status}).`;
}

function statusVariant(status: PaperTradeOrder["status"]): "default" | "positive" | "negative" {
  if (status === "filled") return "positive";
  if (status === "cancelled") return "negative";
  return "default";
}

export function PaperTradingDesk() {
  const router = useRouter();
  const [markets, setMarkets] = React.useState<MarketQuote[]>([]);
  const [symbol, setSymbol] = React.useState("BTCUSDT");
  const [interval, setInterval] = React.useState<MarketInterval>("15m");
  const [candles, setCandles] = React.useState<Candle[]>([]);
  const [account, setAccount] = React.useState<PaperAccount | null>(null);
  const [openOrders, setOpenOrders] = React.useState<PaperTradeOrder[]>([]);
  const [orders, setOrders] = React.useState<PaperTradeOrder[]>([]);
  const [orderType, setOrderType] = React.useState<PaperOrderType>("MARKET");
  const [quantity, setQuantity] = React.useState("");
  const [limitPrice, setLimitPrice] = React.useState("");
  const [stopPrice, setStopPrice] = React.useState("");
  const [ticker, setTicker] = React.useState<MarketTicker | null>(null);
  const [executionPrice, setExecutionPrice] = React.useState<string | null>(null);
  const [depth, setDepth] = React.useState<MarketDepth | null>(null);
  const [trades, setTrades] = React.useState<MarketTrades | null>(null);
  const [submitting, setSubmitting] = React.useState(false);
  const [cancellingId, setCancellingId] = React.useState<string | null>(null);
  const [loading, setLoading] = React.useState(true);
  const [updatedAt, setUpdatedAt] = React.useState<string | null>(null);
  const [refreshErrorMessage, setRefreshErrorMessage] = React.useState<string | null>(null);
  const [orderErrorMessage, setOrderErrorMessage] = React.useState<string | null>(null);
  const [noticeMessage, setNoticeMessage] = React.useState<string | null>(null);

  const clearOrderFeedback = () => {
    setOrderErrorMessage(null);
    setNoticeMessage(null);
  };

  const refresh = React.useCallback(async (signal?: AbortSignal) => {
    try {
      const query = new URLSearchParams({ symbol, interval, limit: "200" });
      const [
        marketResponse,
        accountResponse,
        openOrdersResponse,
        ordersResponse,
        candlesResponse,
      ] = await Promise.all([
        fetch("/api/markets", { ...NO_STORE, signal }),
        fetch("/api/paper/account", { ...NO_STORE, signal }),
        fetch("/api/paper/orders?status=open&limit=100", { ...NO_STORE, signal }),
        fetch("/api/paper/orders?limit=50", { ...NO_STORE, signal }),
        fetch(`/api/candles?${query.toString()}`, { ...NO_STORE, signal }),
      ]);
      if (
        marketResponse.status === 401 ||
        accountResponse.status === 401 ||
        openOrdersResponse.status === 401 ||
        ordersResponse.status === 401 ||
        candlesResponse.status === 401
      ) {
        router.refresh();
        return;
      }
      const [
        marketPayload,
        accountPayload,
        openOrdersPayload,
        ordersPayload,
        candlesPayload,
      ] = await Promise.all(
        [
          marketResponse,
          accountResponse,
          openOrdersResponse,
          ordersResponse,
          candlesResponse,
        ].map((response) => response.json().catch(() => ({})))
      ) as Record<string, unknown>[];
      const responses = [
        marketResponse,
        accountResponse,
        openOrdersResponse,
        ordersResponse,
        candlesResponse.status === 404 ? null : candlesResponse,
      ];
      const failedIndex = responses.findIndex((response) => response && !response.ok);
      if (failedIndex >= 0) {
        const failed = responses[failedIndex]!;
        setRefreshErrorMessage(safeError(failed.status, ([
          marketPayload,
          accountPayload,
          openOrdersPayload,
          ordersPayload,
          candlesPayload,
        ][failedIndex] as Record<string, unknown>).error));
      } else {
        setRefreshErrorMessage(null);
        const rows = marketPayload.markets;
        if (Array.isArray(rows)) setMarkets(rows as MarketQuote[]);
        if (accountPayload.account) setAccount(accountPayload.account as PaperAccount);
        const openOrderRows = openOrdersPayload.orders;
        if (Array.isArray(openOrderRows)) setOpenOrders(openOrderRows as PaperTradeOrder[]);
        const orderRows = ordersPayload.orders;
        if (Array.isArray(orderRows)) setOrders(orderRows as PaperTradeOrder[]);
        const candleRows = candlesPayload.candles;
        setCandles(Array.isArray(candleRows) ? candleRows as Candle[] : []);
        setUpdatedAt(new Date().toISOString());
      }
    } catch (error) {
      if (error instanceof DOMException && error.name === "AbortError") return;
      setRefreshErrorMessage("Network error while refreshing market and paper data.");
    } finally {
      setLoading(false);
    }
  }, [interval, router, symbol]);

  React.useEffect(() => {
    const controller = new AbortController();
    void refresh(controller.signal);
    const timer = window.setInterval(() => void refresh(controller.signal), interval === "1m" ? 10_000 : 30_000);
    return () => {
      controller.abort();
      window.clearInterval(timer);
    };
  }, [refresh]);

  const refreshTicker = React.useCallback(async () => {
    const response = await fetch(`/api/markets/${symbol}/ticker`, NO_STORE);
    if (response.status === 401) { router.refresh(); return; }
    if (response.ok) {
      const payload = await response.json().catch(() => ({}));
      setTicker(payload as MarketTicker);
    }
  }, [router, symbol]);

  const refreshExecutionPrice = React.useCallback(async () => {
    const response = await fetch(`/api/candles?symbol=${symbol}&interval=1m&limit=1`, NO_STORE);
    if (response.status === 401) { router.refresh(); return; }
    if (response.ok) {
      const payload = await response.json().catch(() => ({}));
      const rows = payload.candles;
      setExecutionPrice(Array.isArray(rows) && rows[0]?.close ? String(rows[0].close) : null);
    } else {
      setExecutionPrice(null);
    }
  }, [router, symbol]);

  const refreshBookAndTrades = React.useCallback(async () => {
    const [bookResponse, tradeResponse] = await Promise.all([
      fetch(`/api/markets/${symbol}/depth?limit=20`, NO_STORE),
      fetch(`/api/markets/${symbol}/trades?limit=30`, NO_STORE),
    ]);
    if (bookResponse.status === 401 || tradeResponse.status === 401) { router.refresh(); return; }
    if (bookResponse.ok) setDepth(await bookResponse.json().catch(() => null));
    if (tradeResponse.ok) setTrades(await tradeResponse.json().catch(() => null));
  }, [router, symbol]);

  React.useEffect(() => {
    void refreshTicker();
    void refreshBookAndTrades();
    const tickerTimer = window.setInterval(() => void refreshTicker(), 5000);
    void refreshExecutionPrice();
    const priceTimer = window.setInterval(() => void refreshExecutionPrice(), 10_000);
    const depthTimer = window.setInterval(() => void refreshBookAndTrades(), 2000);
    return () => {
      window.clearInterval(tickerTimer);
      window.clearInterval(priceTimer);
      window.clearInterval(depthTimer);
    };
  }, [refreshBookAndTrades, refreshExecutionPrice, refreshTicker]);

  const selectedMarket = markets.find((market) => market.symbol === symbol);
  const usdtFree = account?.balances.find((balance) => balance.asset === "USDT")?.free ?? "0";
  const baseAsset = selectedMarket?.base_asset ?? symbol.replace(/USDT$/, "");
  const baseFree = account?.balances.find((balance) => balance.asset === baseAsset)?.free ?? "0";
  const historyOrders = orders.filter((order) => order.status !== "open");

  async function submitOrder(event: React.FormEvent<HTMLFormElement>, orderSide: PaperSide) {
    event.preventDefault();
    clearOrderFeedback();
    setSubmitting(true);
    const body: PaperOrderRequest = { symbol, side: orderSide, type: orderType, quantity: quantity.trim() };
    if (orderType === "LIMIT" || orderType === "STOP_LIMIT") body.limit_price = limitPrice.trim();
    if (orderType === "STOP_LIMIT") body.stop_price = stopPrice.trim();
    try {
      const response = await fetch("/api/paper/orders", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      if (response.status === 401) {
        router.refresh();
        return;
      }
      const payload = await response.json().catch(() => ({})) as {
        order?: PaperTradeOrder;
        error?: string;
      };
      if (!response.ok || !payload.order) {
        setOrderErrorMessage(safeError(response.status, payload.error));
        return;
      }
      setNoticeMessage(
        payload.order.status === "filled"
          ? `${payload.order.side} market order filled at ${formatAmount(payload.order.fill_price)} USDT.`
          : `${payload.order.side} ${payload.order.type} order is open.`
      );
      setQuantity("");
      await refresh();
    } catch {
      setOrderErrorMessage("Network error while submitting paper order.");
    } finally {
      setSubmitting(false);
    }
  }

  async function cancelOrder(orderId: string) {
    clearOrderFeedback();
    setCancellingId(orderId);
    try {
      const response = await fetch(`/api/paper/orders/${encodeURIComponent(orderId)}/cancel`, {
        method: "POST",
      });
      if (response.status === 401) {
        router.refresh();
        return;
      }
      const payload = await response.json().catch(() => ({})) as {
        order?: PaperTradeOrder;
        error?: string;
      };
      if (!response.ok || !payload.order) {
        setOrderErrorMessage(safeError(response.status, payload.error));
        await refresh();
        return;
      }
      setNoticeMessage("Paper order cancelled and its reservation released.");
      await refresh();
    } catch {
      setOrderErrorMessage("Network error while cancelling paper order.");
    } finally {
      setCancellingId(null);
    }
  }

  return (
    <section className="space-y-4" aria-label="Manual paper trading desk">
      <Card>
        <CardHeader className="gap-3">
          <div className="flex flex-wrap items-center gap-2">
            <CardTitle>Market &amp; Paper Trading</CardTitle>
            <Badge className="border-transparent bg-[var(--accent)] font-bold text-[var(--accent-fg)]">PAPER TRADING — virtual funds, real Binance prices</Badge>
          </div>
          <CardDescription>
            Public Binance Spot candles; all orders use virtual balances. No exchange keys or live orders.
          </CardDescription>
        </CardHeader>
        <CardContent className="flex flex-wrap items-end gap-4">
          <div className="min-w-[220px] flex-1 space-y-1.5">
            <label htmlFor="market-symbol" className="block text-xs font-medium uppercase tracking-wider text-[var(--text-muted)]">
              Market
            </label>
            <select
              id="market-symbol"
              value={symbol}
              onChange={(event) => {
                clearOrderFeedback();
                setSymbol(event.target.value);
              }}
              className="h-9 w-full rounded border border-border-strong bg-surface px-3 text-sm text-text focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent"
            >
              {markets.map((market) => (
                <option key={market.symbol} value={market.symbol}>
                  {market.symbol} · {market.last_price ? formatAmount(market.last_price) : "waiting for price"} · {formatChange(market.change_24h_pct)}
                </option>
              ))}
              {!markets.some((market) => market.symbol === symbol) ? (
                <option value={symbol}>{symbol}</option>
              ) : null}
            </select>
          </div>
          <div className="flex items-center gap-2">
            <div className="text-[11px] uppercase tracking-wider text-[var(--text-muted)]">Interval</div>
            {(["1m", "15m", "1h", "4h", "1d", "1w"] as const).map((value) => (
              <Button
                key={value}
                type="button"
                size="sm"
                variant={interval === value ? "default" : "outline"}
                onClick={() => setInterval(value)}
              >
                {value === "1d" ? "1D" : value === "1w" ? "1W" : value}
              </Button>
            ))}
          </div>
          <div className="min-w-[150px] text-right">
            <div className="text-[11px] font-medium uppercase tracking-wider text-[var(--text-muted)]">Last price</div>
            <div className="font-mono text-lg font-semibold">{formatAmount(selectedMarket?.last_price)}</div>
            <div className={`font-mono text-xs ${Number(selectedMarket?.change_24h_pct ?? "0") >= 0 ? "text-[var(--positive)]" : "text-[var(--negative)]"}`}>
              {formatChange(selectedMarket?.change_24h_pct ?? null)}
            </div>
          </div>
          <div className="w-full text-right text-[11px] text-[var(--text-muted)]">
            {loading ? "Loading market data…" : updatedAt ? `Updated ${new Date(updatedAt).toLocaleTimeString()}` : "Waiting for market data"}
          </div>
        </CardContent>
      </Card>

      <TickerBar symbol={symbol} ticker={ticker} />

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-[22fr_53fr_25fr]">
        <div className="min-w-0 space-y-4">
          <Card><CardHeader><CardTitle>Order Book</CardTitle></CardHeader>
            <OrderBook depth={depth} lastPrice={ticker?.last_price ?? null} />
          </Card>
        </div>
        <div className="min-w-0 space-y-4">
          <TradeChart candles={candles} symbol={symbol} interval={interval} orders={orders} />
          <OrderForm
            type={orderType}
            quantity={quantity}
            limitPrice={limitPrice}
            stopPrice={stopPrice}
            baseAsset={baseAsset}
            usdtAvailable={usdtFree}
            baseAvailable={baseFree}
            marketPrice={executionPrice ?? ""}
            submitting={submitting}
            disabled={!selectedMarket}
            refreshError={refreshErrorMessage}
            orderError={orderErrorMessage}
            notice={noticeMessage}
            onType={(value) => { clearOrderFeedback(); setOrderType(value); }}
            onQuantity={(value) => { clearOrderFeedback(); setQuantity(value); }}
            onLimitPrice={(value) => { clearOrderFeedback(); setLimitPrice(value); }}
            onStopPrice={(value) => { clearOrderFeedback(); setStopPrice(value); }}
            onSideSelect={() => clearOrderFeedback()}
            onSubmit={submitOrder}
          />
        </div>
        <div className="min-w-0 space-y-4">
          <Card><CardHeader><CardTitle>Markets</CardTitle></CardHeader>
            <MarketList markets={markets} selected={symbol} onSelect={(value) => {
              clearOrderFeedback(); setSymbol(value);
            }} />
          </Card>
          <Card><CardHeader><CardTitle>Market Trades</CardTitle></CardHeader>
            <MarketTradesPanel data={trades} />
          </Card>
        </div>
      </div>

      <OrdersPanel
        openOrders={openOrders}
        historyOrders={historyOrders}
        account={account}
        markets={markets}
        cancellingId={cancellingId}
        onCancel={(id) => void cancelOrder(id)}
        formatAmount={formatAmount}
      />
    </section>
  );
}
