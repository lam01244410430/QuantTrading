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
  Interval,
  MarketQuote,
  PaperAccount,
  PaperOrderRequest,
  PaperOrderType,
  PaperSide,
  PaperTradeOrder,
} from "@/lib/types";
import { MarketCandleChart } from "@/components/trading-charts";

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
  const [interval, setInterval] = React.useState<Interval>("15m");
  const [candles, setCandles] = React.useState<Candle[]>([]);
  const [account, setAccount] = React.useState<PaperAccount | null>(null);
  const [openOrders, setOpenOrders] = React.useState<PaperTradeOrder[]>([]);
  const [orders, setOrders] = React.useState<PaperTradeOrder[]>([]);
  const [side, setSide] = React.useState<PaperSide>("BUY");
  const [orderType, setOrderType] = React.useState<PaperOrderType>("MARKET");
  const [quantity, setQuantity] = React.useState("");
  const [limitPrice, setLimitPrice] = React.useState("");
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
    const timer = window.setInterval(() => void refresh(controller.signal), 30_000);
    return () => {
      controller.abort();
      window.clearInterval(timer);
    };
  }, [refresh]);

  const selectedMarket = markets.find((market) => market.symbol === symbol);
  const usdtFree = account?.balances.find((balance) => balance.asset === "USDT")?.free ?? "0";
  const baseAsset = selectedMarket?.base_asset ?? symbol.replace(/USDT$/, "");
  const baseFree = account?.balances.find((balance) => balance.asset === baseAsset)?.free ?? "0";
  const availableBalance = side === "BUY" ? usdtFree : baseFree;
  const estimatePrice = orderType === "LIMIT" ? limitPrice : selectedMarket?.last_price ?? "";
  const estimate = React.useMemo(() => {
    const qty = Number(quantity);
    const price = Number(estimatePrice);
    if (!Number.isFinite(qty) || qty <= 0 || !Number.isFinite(price) || price <= 0) return null;
    const notional = qty * price;
    return side === "BUY" ? notional * 1.001 : notional * 0.999;
  }, [estimatePrice, quantity, side]);
  const historyOrders = orders.filter((order) => order.status !== "open");

  async function submitOrder(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    clearOrderFeedback();
    setSubmitting(true);
    const body: PaperOrderRequest = { symbol, side, type: orderType, quantity: quantity.trim() };
    if (orderType === "LIMIT") body.limit_price = limitPrice.trim();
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
          : `${payload.order.side} limit order is open.`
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
            <Badge variant="warning">PAPER TRADING — virtual funds, real Binance prices</Badge>
          </div>
          <CardDescription>
            Public Binance Spot candles; all orders use virtual balances. No exchange keys or live orders.
          </CardDescription>
        </CardHeader>
        <CardContent className="flex flex-wrap items-end gap-4">
          <div className="min-w-[220px] flex-1 space-y-1.5">
            <label htmlFor="market-symbol" className="block text-meta font-medium uppercase tracking-wider text-[var(--text-muted)]">
              Market
            </label>
            <select
              id="market-symbol"
              value={symbol}
              onChange={(event) => {
                clearOrderFeedback();
                setCandles([]);
                setSymbol(event.target.value);
              }}
              className="h-9 w-full rounded border border-border-strong bg-surface px-3 font-mono text-sm text-text focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent"
            >
              {markets.map((market) => (
                <option key={market.symbol} value={market.symbol}>
                  {market.symbol} · {market.last_price ? formatAmount(market.last_price) : "waiting for price"}
                  {/* The selected option is the closed control's text and must fit at 360px; its change is shown beside the selector. */}
                  {market.symbol === symbol ? "" : ` · ${formatChange(market.change_24h_pct)}`}
                </option>
              ))}
              {!markets.some((market) => market.symbol === symbol) ? (
                <option value={symbol}>{symbol}</option>
              ) : null}
            </select>
          </div>
          <div className="flex items-center gap-2">
            <div className="text-meta uppercase tracking-wider text-[var(--text-muted)]">Interval</div>
            {(["15m", "1d"] as const).map((value) => (
              <Button
                key={value}
                type="button"
                size="sm"
                variant={interval === value ? "default" : "outline"}
                onClick={() => {
                  if (value !== interval) setCandles([]);
                  setInterval(value);
                }}
              >
                {value}
              </Button>
            ))}
          </div>
          <div className="min-w-[150px] text-right">
            <div className="text-meta font-medium uppercase tracking-wider text-[var(--text-muted)]">Latest 15m close</div>
            <div className="font-mono text-lg font-semibold">{formatAmount(selectedMarket?.last_price)}</div>
            <div className={`font-mono text-meta ${Number(selectedMarket?.change_24h_pct ?? "0") >= 0 ? "text-[var(--positive)]" : "text-[var(--negative)]"}`}>
              {formatChange(selectedMarket?.change_24h_pct ?? null)}
            </div>
          </div>
          <div className="w-full text-right font-mono text-meta text-[var(--text-muted)]">
            {loading ? "Loading market data…" : updatedAt ? `Updated ${new Date(updatedAt).toLocaleTimeString()}` : "Waiting for market data"}
          </div>
        </CardContent>
      </Card>

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-12">
        <div className="space-y-4 xl:col-span-8">
          <MarketCandleChart candles={candles} symbol={symbol} interval={interval} orders={orders} />
        </div>
        <div className="space-y-4 xl:col-span-4">
          <Card>
            <CardHeader>
              <CardTitle>Trade</CardTitle>
              <CardDescription>Manual orders against the latest Binance close. Fee: 0.1% in USDT.</CardDescription>
            </CardHeader>
            <CardContent>
              <form className="space-y-3" onSubmit={submitOrder}>
                <div className="grid grid-cols-2 gap-2">
                  {(["BUY", "SELL"] as const).map((value) => (
                    <Button
                      key={value}
                      type="button"
                      variant={side === value ? "default" : "outline"}
                      onClick={() => {
                        clearOrderFeedback();
                        setSide(value);
                      }}
                    >
                      {value}
                    </Button>
                  ))}
                </div>
                <div className="grid grid-cols-2 gap-2">
                  {(["MARKET", "LIMIT"] as const).map((value) => (
                    <Button
                      key={value}
                      type="button"
                      variant={orderType === value ? "default" : "outline"}
                      onClick={() => {
                        clearOrderFeedback();
                        setOrderType(value);
                      }}
                    >
                      {value}
                    </Button>
                  ))}
                </div>
                <div className="space-y-1.5">
                  <label htmlFor="paper-quantity" className="block text-meta font-medium uppercase tracking-wider text-[var(--text-muted)]">
                    Quantity ({baseAsset})
                  </label>
                  <Input
                    id="paper-quantity"
                    className="font-mono"
                    value={quantity}
                    onChange={(event) => {
                      clearOrderFeedback();
                      setQuantity(event.target.value);
                    }}
                    inputMode="decimal"
                    pattern="[0-9]{1,10}(\.[0-9]{1,8})?"
                    placeholder="0.001"
                    required
                  />
                </div>
                {orderType === "LIMIT" ? (
                  <div className="space-y-1.5">
                    <label htmlFor="paper-limit-price" className="block text-meta font-medium uppercase tracking-wider text-[var(--text-muted)]">
                      Limit price (USDT)
                    </label>
                    <Input
                      id="paper-limit-price"
                      className="font-mono"
                      value={limitPrice}
                      onChange={(event) => {
                        clearOrderFeedback();
                        setLimitPrice(event.target.value);
                      }}
                      inputMode="decimal"
                      pattern="[0-9]{1,12}(\.[0-9]{1,8})?"
                      placeholder="65000.00"
                      required
                    />
                  </div>
                ) : null}
                <div className="space-y-1 text-meta">
                  <div className="flex justify-between gap-2 text-[var(--text-muted)]">
                    <span>Available {side === "BUY" ? "USDT" : baseAsset}</span>
                    <span className="font-mono">{formatAmount(availableBalance)}</span>
                  </div>
                  <div className="flex justify-between gap-2">
                    <span>{side === "BUY" ? "Estimated cost incl. fee" : "Estimated proceeds after fee"}</span>
                    <span className="font-mono">{estimate === null ? "—" : `${formatAmount(estimate.toFixed(8))} USDT`}</span>
                  </div>
                </div>
                {refreshErrorMessage ? (
                  <div role="alert" className="rounded border border-[var(--negative)] bg-[var(--negative-bg)] px-3 py-2 text-meta text-[var(--negative)]">
                    {refreshErrorMessage}
                  </div>
                ) : null}
                {orderErrorMessage ? (
                  <div role="alert" className="rounded border border-[var(--negative)] bg-[var(--negative-bg)] px-3 py-2 text-meta text-[var(--negative)]">
                    {orderErrorMessage}
                  </div>
                ) : null}
                {noticeMessage ? (
                  <div role="status" className="rounded border border-[var(--positive)] bg-[var(--positive-bg)] px-3 py-2 text-meta text-[var(--positive)]">
                    {noticeMessage}
                  </div>
                ) : null}
                <Button type="submit" className="w-full" disabled={submitting || !selectedMarket}>
                  {submitting ? "Submitting…" : `${side} ${orderType} paper order`}
                </Button>
              </form>
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle>Paper Balances</CardTitle>
              <CardDescription>Virtual funds seeded with 10,000 USDT.</CardDescription>
            </CardHeader>
            <CardContent className="space-y-3">
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-1">
                <div>
                  <div className="text-meta uppercase tracking-wider text-[var(--text-muted)]">Equity (USDT)</div>
                  <div className="break-all font-mono text-figure font-semibold">{formatAmount(account?.equity_usdt)}</div>
                </div>
                <div>
                  <div className="text-meta uppercase tracking-wider text-[var(--text-muted)]">PnL vs {formatAmount(account?.starting_usdt)} USDT</div>
                  <div className={`break-all font-mono text-figure font-semibold ${Number(account?.pnl_usdt ?? "0") >= 0 ? "text-[var(--positive)]" : "text-[var(--negative)]"}`}>
                    {account ? `${Number(account.pnl_usdt) >= 0 ? "+" : ""}${formatAmount(account.pnl_usdt)}` : "—"}
                  </div>
                </div>
              </div>
              <Table>
                <TableHeader>
                  <TableRow><TableHead>Asset</TableHead><TableHead>Free</TableHead><TableHead>Locked</TableHead></TableRow>
                </TableHeader>
                <TableBody>
                  {(account?.balances ?? []).map((balance) => (
                    <TableRow key={balance.asset}>
                      <TableCell className="font-mono">{balance.asset}</TableCell>
                      <TableCell className="font-mono">{formatAmount(balance.free)}</TableCell>
                      <TableCell className="font-mono">{formatAmount(balance.locked)}</TableCell>
                    </TableRow>
                  ))}
                  {!account || account.balances.length === 0 ? (
                    <TableRow><TableCell colSpan={3} className="text-center text-meta text-[var(--text-muted)]">Loading paper balances…</TableCell></TableRow>
                  ) : null}
                </TableBody>
              </Table>
            </CardContent>
          </Card>
        </div>
      </div>

      <Card>
        <CardHeader>
          <CardTitle>Paper Orders</CardTitle>
          <CardDescription>Limit orders match against 15-minute close prices. The order desk refreshes every 30 seconds.</CardDescription>
        </CardHeader>
        <CardContent className="space-y-5">
          <div>
            <h3 className="mb-2 text-meta font-semibold uppercase tracking-wider text-[var(--text-muted)]">Open orders</h3>
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Market</TableHead><TableHead>Side</TableHead><TableHead>Type</TableHead>
                  <TableHead>Quantity</TableHead><TableHead>Limit</TableHead><TableHead>Reserved</TableHead><TableHead />
                </TableRow>
              </TableHeader>
              <TableBody>
                {openOrders.map((order) => (
                  <TableRow key={order.id}>
                    <TableCell className="font-mono">{order.symbol}</TableCell>
                    <TableCell>{order.side}</TableCell>
                    <TableCell>{order.type}</TableCell>
                    <TableCell className="font-mono">{formatAmount(order.quantity)}</TableCell>
                    <TableCell className="font-mono">{formatAmount(order.limit_price)}</TableCell>
                    <TableCell className="font-mono">{formatAmount(order.reserved)}</TableCell>
                    <TableCell>
                      <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        disabled={cancellingId === order.id}
                        onClick={() => void cancelOrder(order.id)}
                      >
                        {cancellingId === order.id ? "Cancelling…" : "Cancel"}
                      </Button>
                    </TableCell>
                  </TableRow>
                ))}
                {openOrders.length === 0 ? (
                  <TableRow><TableCell colSpan={7} className="text-center text-meta text-[var(--text-muted)]">No open paper orders.</TableCell></TableRow>
                ) : null}
              </TableBody>
            </Table>
          </div>
          <div>
            <h3 className="mb-2 text-meta font-semibold uppercase tracking-wider text-[var(--text-muted)]">History</h3>
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Market</TableHead><TableHead>Side</TableHead><TableHead>Type</TableHead>
                  <TableHead>Status</TableHead><TableHead>Quantity</TableHead><TableHead>Fill price</TableHead><TableHead>Fee</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {historyOrders.map((order) => (
                  <TableRow key={order.id}>
                    <TableCell className="font-mono">{order.symbol}</TableCell>
                    <TableCell>{order.side}</TableCell>
                    <TableCell>{order.type}</TableCell>
                    <TableCell><Badge variant={statusVariant(order.status)}>{order.status}</Badge></TableCell>
                    <TableCell className="font-mono">{formatAmount(order.quantity)}</TableCell>
                    <TableCell className="font-mono">{formatAmount(order.fill_price)}</TableCell>
                    <TableCell className="font-mono">{formatAmount(order.fee)}</TableCell>
                  </TableRow>
                ))}
                {historyOrders.length === 0 ? (
                  <TableRow><TableCell colSpan={7} className="text-center text-meta text-[var(--text-muted)]">Filled and cancelled orders appear here.</TableCell></TableRow>
                ) : null}
              </TableBody>
            </Table>
          </div>
        </CardContent>
      </Card>
    </section>
  );
}
