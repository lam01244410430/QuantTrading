"use client";

import { useEffect, useState } from "react";
import type { Fill, Order, Position } from "@/app/training/training-tables";
import { useI18n } from "@/components/locale-provider";
import { Badge } from "@/components/ui/badge";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { formatDateTime, formatPrice, formatQty } from "@/lib/format";
import { tStatus } from "@/lib/i18n/translate";
import type { LiveAccount, LiveOrder, LiveStatus, MarketQuote } from "@/lib/types";

type Tab = "open" | "history" | "trades" | "holdings";
type Training = {
  sandbox: "demo" | "testnet";
  positions: Position[];
  pending_orders: Order[];
  order_history: Order[];
  recent_fills: Fill[];
};
type LiveFill = Omit<Fill, "side"> & { trade_id: number; side: LiveOrder["side"]; fee: string; fee_asset: string };
type Activity = { orders: LiveOrder[]; fills: LiveFill[] };
type Snapshot = { symbol: string; status: LiveStatus; activity?: Activity; account?: LiveAccount; training?: Training; failed: boolean };

async function get<T>(url: string, signal: AbortSignal): Promise<T> {
  const response = await fetch(url, { cache: "no-store", signal });
  if (!response.ok) throw new Error(String(response.status));
  return response.json();
}

export function useSandboxActivity(symbol: string, pollMs: number) {
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  const [failedSymbol, setFailedSymbol] = useState<string | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    let timer: ReturnType<typeof setTimeout>;
    async function refresh() {
      try {
        const { status } = await get<{ status: LiveStatus }>("/api/live/status", signal);
        if (signal.aborted) return;
        if (status.mode !== "testnet") {
          setSnapshot({ symbol, status, failed: false });
          setFailedSymbol(null);
          return;
        }
        const query = `?symbol=${encodeURIComponent(symbol)}`;
        const [activity, training, account] = await Promise.allSettled([
          get<{ result: Activity }>(`/api/live/activity${query}`, signal),
          get<{ status: Training }>(`/api/training/status${query}`, signal),
          status.credentials_configured ? get<{ account: LiveAccount }>("/api/live/account", signal) : null,
        ]);
        if (signal.aborted) return;
        setSnapshot({
          symbol, status,
          activity: activity.status === "fulfilled" ? activity.value.result : undefined,
          training: training.status === "fulfilled" && training.value.status.sandbox === status.sandbox ? training.value.status : undefined,
          account: account.status === "fulfilled" && account.value?.account.mode === "testnet" ? account.value.account : undefined,
          failed: [activity, training, account].some((result) => result.status === "rejected"),
        });
        setFailedSymbol(null);
      } catch {
        if (!signal.aborted) setFailedSymbol(symbol);
      } finally {
        if (!signal.aborted) timer = setTimeout(refresh, pollMs);
      }
    }
    void refresh();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [symbol, pollMs]);
  return { snapshot: snapshot?.symbol === symbol ? snapshot : null, failed: failedSymbol === symbol };
}

export function selectSandboxRows(snapshot: Snapshot | null, symbol: string) {
  const matches = <T extends { symbol: string }>(rows: T[] | undefined) => (rows ?? []).filter((row) => row.symbol === symbol);
  const orders = matches(snapshot?.activity?.orders);
  const pending = new Set(["pending_submit", "new", "partially_filled"]);
  return {
    open: orders.filter((order) => pending.has(order.status)),
    history: orders.filter((order) => !pending.has(order.status)),
    fills: matches(snapshot?.activity?.fills),
    trainingOpen: matches(snapshot?.training?.pending_orders),
    trainingHistory: matches(snapshot?.training?.order_history),
    trainingFills: matches(snapshot?.training?.recent_fills),
    positions: matches(snapshot?.training?.positions),
  };
}

export function SandboxActivity({ tab, rows, snapshot, market }: {
  tab: Tab; rows: ReturnType<typeof selectSandboxRows>; snapshot: Snapshot; market?: MarketQuote;
}) {
  const { t, locale } = useI18n();
  const sideBadge = (side: "BUY" | "SELL") => <Badge variant={side === "BUY" ? "positive" : "negative"}>{t(`side.${side}`)}</Badge>;
  let headers: string[];
  let cells: { key: string; values: React.ReactNode[]; time?: string }[];
  if (tab === "holdings") {
    headers = [t("orders.asset"), t("orders.free"), t("orders.locked"), t("common.amount"),
      t("orders.avgCost"), t("orders.currentPrice"), "PnL (USDT)", "PnL (%)"];
    const base = market?.base_asset ?? snapshot.symbol.replace(/USDT$/, "");
    const balance = snapshot.account?.balances.find((item) => item.asset === base);
    cells = balance ? [{
      key: base, values: [base, formatQty(balance.free), formatQty(balance.locked), "—", "—", formatPrice(market?.last_price), "—", "—"],
    }] : [];
    cells.push(...rows.positions.map((position) => ({
      key: position.id, values: [<>{position.symbol} <Badge>{t("orders.training")}</Badge></>, "—", "—",
        formatQty(position.details.remaining), formatPrice(position.details.entry_price), formatPrice(position.current_price),
        <span className={Number(position.unrealized_pnl) > 0 ? "text-positive" : Number(position.unrealized_pnl) < 0 ? "text-negative" : ""}>
          {formatPrice(position.unrealized_pnl)}</span>,
        <span className={Number(position.unrealized_pct) > 0 ? "text-positive" : Number(position.unrealized_pct) < 0 ? "text-negative" : ""}>
          {position.unrealized_pct == null ? "—" : `${formatPrice(position.unrealized_pct)}%`}</span>],
    })));
  } else if (tab === "trades") {
    headers = [t("orders.market"), t("common.side"), t("orders.fillPrice"), t("common.amount"), t("common.fee"), t("common.time")];
    cells = [
      ...rows.fills.map((fill) => ({ key: `exchange-${fill.trade_id}`, time: fill.filled_at,
        values: [fill.symbol, sideBadge(fill.side), formatPrice(fill.price), formatQty(fill.quantity),
          `${formatQty(fill.fee)} ${fill.fee_asset}`, formatDateTime(fill.filled_at, locale)] })),
      ...rows.trainingFills.map((fill, i) => ({ key: `training-${fill.order_id}-${i}`, time: fill.filled_at,
        values: [<>{fill.symbol} <Badge>{t("orders.training")}</Badge></>, sideBadge(fill.side),
          formatPrice(fill.price), formatQty(fill.quantity), "—", formatDateTime(fill.filled_at, locale)] })),
    ];
  } else {
    headers = [t("orders.market"), t("common.side"), t("orders.type"), t("common.status"),
      t("exchange.col.filledAmount"), t("common.price"), t("common.time")];
    cells = [
      ...rows[tab].map((order) => ({ key: `exchange-${order.id}`, time: order.updated_at,
        values: [order.symbol, sideBadge(order.side), order.type, tStatus(t, order.status),
          `${formatQty(order.filled_quantity)} / ${formatQty(order.quantity)}`, formatPrice(order.limit_price),
          formatDateTime(order.updated_at, locale)] })),
      ...(tab === "open" ? rows.trainingOpen : rows.trainingHistory).map((order) => ({
        key: `training-${order.id}`, time: order.created_at,
        values: [<>{order.symbol} <Badge>{t("orders.training")}</Badge></>, sideBadge(order.side), "IOC",
          t(`orders.training.${order.state}`), `${formatQty(order.filled_quantity)} / ${formatQty(order.quantity)}`,
          formatPrice(order.price), formatDateTime(order.created_at, locale)],
      })),
    ];
  }
  cells.sort((a, b) => (b.time ?? "").localeCompare(a.time ?? ""));
  return <section aria-label={t("exchange.title.sandbox")}>
    <h3 className="border-y border-border bg-surface-subtle px-3 py-2 text-xs font-semibold">
      {t(snapshot.status.sandbox === "demo" ? "exchange.label.demo" : "exchange.label.testnet")} · {snapshot.symbol}
    </h3>
    {snapshot.failed && <p role="alert" className="px-3 py-2 text-xs text-negative">{t("orders.sandboxUnavailable")}</p>}
    <Table>
      <TableHeader><TableRow className="hover:bg-transparent">{headers.map((header) => <TableHead key={header} scope="col">{header}</TableHead>)}</TableRow></TableHeader>
      <TableBody>{cells.length ? cells.map(({ key, values }) => <TableRow key={key}>
        {values.map((value, i) => <TableCell key={i} className={i === 0 ? "font-semibold" : i >= 2 ? "font-mono" : undefined}>{value}</TableCell>)}
      </TableRow>) : <TableRow><TableCell colSpan={headers.length} className="text-center text-xs text-text-muted">{t("exchange.empty")}</TableCell></TableRow>}</TableBody>
    </Table>
  </section>;
}
