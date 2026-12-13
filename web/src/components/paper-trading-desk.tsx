"use client";

import { useAccountEvents, useAccountEventSource } from "@/lib/account-events";
import * as React from "react";
import { useRouter } from "next/navigation";
import { Card, CardHeader, CardTitle } from "@/components/ui/card";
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
  PaperRiskStatus,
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
import { formatPrice } from "@/lib/format";
import { paperOrderError } from "@/lib/paper-order-errors";
import { useI18n } from "@/components/locale-provider";

const NO_STORE = { cache: "no-store" as const };

export function PaperTradingDesk() {
  const router = useRouter();
  const { t } = useI18n();
  const [markets, setMarkets] = React.useState<MarketQuote[]>([]);
  const [symbol, setSymbol] = React.useState("BTCUSDT");
  const [interval, setInterval] = React.useState<MarketInterval>("15m");
  const [candles, setCandles] = React.useState<Candle[]>([]);
  const [account, setAccount] = React.useState<PaperAccount | null>(null);
  const [riskStatus, setRiskStatus] = React.useState<PaperRiskStatus | null>(null);
  const [openOrders, setOpenOrders] = React.useState<PaperTradeOrder[]>([]);
  const [orders, setOrders] = React.useState<PaperTradeOrder[]>([]);
  const [orderType, setOrderType] = React.useState<PaperOrderType>("MARKET");
  const [quantity, setQuantity] = React.useState("");
  const [limitPrice, setLimitPrice] = React.useState("");
  const [stopPrice, setStopPrice] = React.useState("");
  const [ticker, setTicker] = React.useState<MarketTicker | null>(null);
  const [depth, setDepth] = React.useState<MarketDepth | null>(null);
  const [trades, setTrades] = React.useState<MarketTrades | null>(null);
  const [submitting, setSubmitting] = React.useState(false);
  const [cancellingId, setCancellingId] = React.useState<string | null>(null);
  const [refreshErrorMessage, setRefreshErrorMessage] = React.useState<string | null>(null);
  const [orderErrorMessage, setOrderErrorMessage] = React.useState<string | null>(null);
  const [orderErrorSide, setOrderErrorSide] = React.useState<PaperSide | null>(null);
  const [noticeMessage, setNoticeMessage] = React.useState<string | null>(null);

  const clearOrderFeedback = () => {
    setOrderErrorMessage(null);
    setOrderErrorSide(null);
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
        riskResponse,
      ] = await Promise.all([
        fetch("/api/markets", { ...NO_STORE, signal }),
        fetch("/api/paper/account", { ...NO_STORE, signal }),
        fetch(`/api/paper/orders?status=open&limit=100&symbol=${encodeURIComponent(symbol)}`, { ...NO_STORE, signal }),
        fetch(`/api/paper/orders?limit=50&symbol=${encodeURIComponent(symbol)}`, { ...NO_STORE, signal }),
        fetch(`/api/candles?${query.toString()}`, { ...NO_STORE, signal }),
        fetch("/api/paper/risk", { ...NO_STORE, signal }),
      ]);
      if (
        marketResponse.status === 401 ||
        accountResponse.status === 401 ||
        openOrdersResponse.status === 401 ||
        ordersResponse.status === 401 ||
        candlesResponse.status === 401 ||
        riskResponse.status === 401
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
        riskPayload,
      ] = await Promise.all(
        [
          marketResponse,
          accountResponse,
          openOrdersResponse,
          ordersResponse,
          candlesResponse,
          riskResponse,
        ].map((response) => response.json().catch(() => ({})))
      ) as Record<string, unknown>[];
      const responses = [
        marketResponse,
        accountResponse,
        openOrdersResponse,
        ordersResponse,
        candlesResponse.status === 404 ? null : candlesResponse,
        riskResponse,
      ];
      const failedIndex = responses.findIndex((response) => response && !response.ok);
      if (failedIndex >= 0) {
        const failed = responses[failedIndex]!;
        setRefreshErrorMessage(paperOrderError(failed.status, ([
          marketPayload,
          accountPayload,
          openOrdersPayload,
          ordersPayload,
          candlesPayload,
          riskPayload,
        ][failedIndex] as Record<string, unknown>).error, t));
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
        if (riskPayload.risk) setRiskStatus(riskPayload.risk as PaperRiskStatus);
      }
    } catch (error) {
      if (error instanceof DOMException && error.name === "AbortError") return;
      setRefreshErrorMessage(t("desk.err.refresh"));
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

  useAccountEventSource();
  const refreshOnEvent = React.useCallback(() => void refresh(), [refresh]);
  useAccountEvents(refreshOnEvent);

  const refreshTicker = React.useCallback(async () => {
    const response = await fetch(`/api/markets/${symbol}/ticker`, NO_STORE);
    if (response.status === 401) { router.refresh(); return; }
    if (response.ok) {
      const payload = await response.json().catch(() => ({}));
      setTicker(payload as MarketTicker);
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
    const depthTimer = window.setInterval(() => void refreshBookAndTrades(), 2000);
    return () => {
      window.clearInterval(tickerTimer);
      window.clearInterval(depthTimer);
    };
  }, [refreshBookAndTrades, refreshTicker]);

  const selectedMarket = markets.find((market) => market.symbol === symbol);
  const usdtFree = account?.balances.find((balance) => balance.asset === "USDT")?.free ?? "0";
  const baseAsset = selectedMarket?.base_asset ?? symbol.replace(/USDT$/, "");
  const baseFree = account?.balances.find((balance) => balance.asset === baseAsset)?.free ?? "0";
  const historyOrders = orders.filter((order) => order.status !== "open" && order.status !== "partially_filled");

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
        setOrderErrorMessage(paperOrderError(response.status, payload.error, t));
        setOrderErrorSide(payload.error === "risk_daily_loss" ? "BUY" : null);
        return;
      }
      setNoticeMessage(
        payload.order.status === "filled"
          ? t("desk.notice.filled", { side: payload.order.side, type: payload.order.type, price: formatPrice(payload.order.fill_price) })
          : payload.order.status === "partially_filled"
            ? t("desk.notice.partial", { side: payload.order.side, type: payload.order.type })
            : t("desk.notice.open", { side: payload.order.side, type: payload.order.type })
      );
      setQuantity("");
      await refresh();
    } catch {
      setOrderErrorMessage(t("desk.err.submit"));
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
        setOrderErrorMessage(paperOrderError(response.status, payload.error, t));
        await refresh();
        return;
      }
      setNoticeMessage(t("desk.notice.cancelled"));
      await refresh();
    } catch {
      setOrderErrorMessage(t("desk.err.cancel"));
    } finally {
      setCancellingId(null);
    }
  }

  return (
    <section className="space-y-4" aria-label={t("desk.aria")}>
      <TickerBar symbol={symbol} ticker={ticker} />

      {/* Row 1 height is auto: oscillator panes grow the chart card past
          480px, and a fixed row would let it overlap the order form. */}
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-[22fr_53fr_25fr] xl:grid-rows-[auto_auto]">
        <Card className="flex h-[480px] min-w-0 flex-col overflow-hidden xl:col-start-1 xl:row-start-1">
          <CardHeader className="shrink-0"><CardTitle>{t("trade.orderBook")}</CardTitle></CardHeader>
          <OrderBook depth={depth} lastPrice={ticker?.last_price ?? null} />
        </Card>
        <TradeChart
          className="xl:col-start-2 xl:row-start-1"
          candles={candles}
          symbol={symbol}
          interval={interval}
          orders={orders}
          onIntervalChange={(value) => {
            setCandles([]);
            setInterval(value);
          }}
        />
        <Card className="h-[480px] min-w-0 overflow-hidden xl:col-start-3 xl:row-start-1">
          <CardHeader className="shrink-0"><CardTitle>{t("trade.markets")}</CardTitle></CardHeader>
          <MarketList markets={markets} selected={symbol} onSelect={(value) => {
            clearOrderFeedback();
            setCandles([]);
            setSymbol(value);
          }} />
        </Card>
        <div className="min-w-0 xl:col-start-2 xl:row-start-2">
          <OrderForm
            type={orderType}
            quantity={quantity}
            limitPrice={limitPrice}
            stopPrice={stopPrice}
            baseAsset={baseAsset}
            usdtAvailable={usdtFree}
            baseAvailable={baseFree}
            marketPrice={ticker?.last_price ?? ""}
            submitting={submitting}
            disabled={!selectedMarket || riskStatus?.halted === true}
            refreshError={refreshErrorMessage}
            orderError={orderErrorMessage}
            orderErrorSide={orderErrorSide}
            notice={noticeMessage}
            onType={(value) => { clearOrderFeedback(); setOrderType(value); }}
            onQuantity={(value) => { clearOrderFeedback(); setQuantity(value); }}
            onLimitPrice={(value) => { clearOrderFeedback(); setLimitPrice(value); }}
            onStopPrice={(value) => { clearOrderFeedback(); setStopPrice(value); }}
            onSideSelect={() => clearOrderFeedback()}
            onSubmit={submitOrder}
          />
        </div>
        <Card className="flex h-[480px] min-w-0 flex-col overflow-hidden xl:col-start-3 xl:row-start-2">
          <CardHeader className="shrink-0"><CardTitle>{t("trade.marketTrades")}</CardTitle></CardHeader>
          <MarketTradesPanel data={trades} />
        </Card>
      </div>

      <OrdersPanel
        symbol={symbol}
        openOrders={openOrders}
        historyOrders={historyOrders}
        account={account}
        markets={markets}
        cancellingId={cancellingId}
        onCancel={(id) => void cancelOrder(id)}
        risk={riskStatus}
        pollMs={interval === "1m" ? 10_000 : 30_000}
        onRisk={(value) => { setRiskStatus(value); void refresh(); }}
      />
    </section>
  );
}
