"use client";

import * as React from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import type { MarketQuote, PaperAccount, PaperRiskStatus, PaperTradeOrder } from "@/lib/types";
import { formatDateTime, formatPrice, formatQty } from "@/lib/format";
import { RiskPanel } from "./risk-panel";
import { BotsPanel } from "./bots-panel";
import { tStatus } from "@/lib/i18n/translate";
import { useI18n } from "@/components/locale-provider";
import { SandboxActivity, selectSandboxRows, useSandboxActivity } from "./sandbox-activity";

type OrdersTab = "open" | "history" | "trades" | "holdings" | "bots" | "risk";

export function OrdersPanel({
  symbol, openOrders, historyOrders, account, markets, cancellingId, onCancel, risk, onRisk, pollMs,
}: {
  symbol: string;
  openOrders: PaperTradeOrder[];
  historyOrders: PaperTradeOrder[];
  account: PaperAccount | null;
  markets: MarketQuote[];
  cancellingId: string | null;
  onCancel: (id: string) => void;
  risk: PaperRiskStatus | null;
  onRisk: (value: PaperRiskStatus) => void;
  pollMs: number;
}) {
  const [tab, setTab] = React.useState<OrdersTab>("open");
  const { t, locale } = useI18n();
  const { snapshot, failed } = useSandboxActivity(symbol, pollMs);
  const sandboxRows = selectSandboxRows(snapshot, symbol);
  const market = markets.find((row) => row.symbol === symbol);
  const base = market?.base_asset ?? symbol.replace(/USDT$/, "");
  const open = openOrders.filter((row) => row.symbol === symbol);
  const history = historyOrders.filter((row) => row.symbol === symbol);
  const showActivity = tab !== "risk" && tab !== "bots";
  const tabs: [OrdersTab, string][] = [
    ["open", t("orders.tab.open", { count: open.length + sandboxRows.open.length + sandboxRows.trainingOpen.length })],
    ["history", t("orders.tab.history")],
    ["trades", t("orders.tab.trades")], ["holdings", t("orders.tab.holdings")], ["bots", t("orders.tab.bots")], ["risk", t("orders.tab.risk")],
  ];
  return <Card>
    <CardHeader className="items-center">
      <div className="flex flex-wrap gap-1">
        {tabs.map(([key, label]) => <button key={key} type="button" onClick={() => setTab(key)}
          className={`border-b-2 px-3 py-2 text-xs font-medium ${tab === key ? "border-[var(--accent)] text-white" : "border-transparent text-[var(--bar-muted)]"}`}>
          {label}
        </button>)}
      </div>
      <div className="text-right text-xs">
        <span className="mr-4 text-[var(--bar-muted)]">{t("common.equity")} <b className="font-mono text-white">{formatPrice(account?.equity_usdt)} USDT</b></span>
        <span className={Number(account?.pnl_usdt ?? "0") >= 0 ? "text-[var(--positive)]" : "text-[var(--negative)]"}>
          PnL {formatPrice(account?.pnl_usdt)} USDT
        </span>
      </div>
    </CardHeader>
    <CardContent className="p-0">
      {showActivity && <h3 className="border-b border-border bg-surface-subtle px-3 py-2 text-xs font-semibold">
        {t("exchange.label.paper")} · {symbol}
      </h3>}
      {tab === "open" && <Table><TableHeader><TableRow>
        <TableHead>{t("orders.market")}</TableHead><TableHead>{t("common.side")}</TableHead><TableHead>{t("orders.type")}</TableHead><TableHead>{t("common.amount")}</TableHead>
        <TableHead>{t("common.price")}</TableHead><TableHead>{t("orders.stop")}</TableHead><TableHead>{t("orders.reserved")}</TableHead><TableHead />
      </TableRow></TableHeader><TableBody>
        {open.map((order) => <TableRow key={order.id}>
          <TableCell>{order.symbol}</TableCell><TableCell>{order.side}</TableCell><TableCell>{order.type}</TableCell>
          <TableCell className="font-mono">
            {order.status === "partially_filled" ? `${formatQty(order.filled_quantity ?? "0")} / ` : ""}{formatQty(order.quantity)}
          </TableCell>
          <TableCell className="font-mono">{formatPrice(order.limit_price)}</TableCell>
          <TableCell className="font-mono">{formatPrice(order.stop_price)}{order.triggered_at && <Badge className="ml-2" variant="positive">{t("orders.triggered")}</Badge>}</TableCell>
          <TableCell className="font-mono">{order.side === "BUY" ? formatPrice(order.reserved) : formatQty(order.reserved)}</TableCell>
          <TableCell><Button type="button" size="sm" variant="outline" disabled={cancellingId === order.id} onClick={() => onCancel(order.id)}>{t("common.cancel")}</Button></TableCell>
        </TableRow>)}
        {open.length === 0 && <TableRow><TableCell colSpan={8} className="text-center text-xs text-text-muted">{t("orders.none")}</TableCell></TableRow>}
      </TableBody></Table>}
      {tab === "history" && <Table><TableHeader><TableRow>
        <TableHead>{t("orders.market")}</TableHead><TableHead>{t("common.side")}</TableHead><TableHead>{t("orders.type")}</TableHead><TableHead>{t("common.status")}</TableHead>
        <TableHead>{t("common.amount")}</TableHead><TableHead>{t("orders.fillPrice")}</TableHead><TableHead>{t("common.fee")}</TableHead><TableHead>{t("common.time")}</TableHead>
      </TableRow></TableHeader><TableBody>
        {history.map((order) => <TableRow key={order.id}>
          <TableCell>{order.symbol}</TableCell><TableCell>{order.side}</TableCell><TableCell>{order.type}</TableCell>
          <TableCell>{tStatus(t, order.status)}</TableCell><TableCell className="font-mono">{formatQty(order.quantity)}</TableCell>
          <TableCell className="font-mono">{formatPrice(order.fill_price)}</TableCell><TableCell className="font-mono">{formatPrice(order.fee)}</TableCell>
          <TableCell>{formatDateTime(order.updated_at, locale)} {order.bot_id && <Badge className="ml-1">Bot</Badge>}</TableCell>
        </TableRow>)}
      </TableBody></Table>}
      {tab === "trades" && <Table><TableHeader><TableRow>
        <TableHead>{t("orders.market")}</TableHead><TableHead>{t("common.side")}</TableHead><TableHead>{t("orders.fillPrice")}</TableHead><TableHead>{t("common.amount")}</TableHead><TableHead>{t("common.fee")}</TableHead><TableHead>{t("common.time")}</TableHead>
      </TableRow></TableHeader><TableBody>
        {history.filter((order) => order.status === "filled").map((order) => <TableRow key={order.id}>
          <TableCell>{order.symbol}</TableCell><TableCell>{order.side}</TableCell><TableCell className="font-mono">{formatPrice(order.fill_price)}</TableCell>
          <TableCell className="font-mono">{formatQty(order.quantity)}</TableCell><TableCell className="font-mono">{formatPrice(order.fee)}</TableCell>
          <TableCell>{formatDateTime(order.filled_at, locale)}</TableCell>
        </TableRow>)}
      </TableBody></Table>}
      {tab === "holdings" && <Table><TableHeader><TableRow>
        <TableHead>{t("orders.asset")}</TableHead><TableHead>{t("orders.free")}</TableHead><TableHead>{t("orders.locked")}</TableHead><TableHead>{t("orders.usdtValue")}</TableHead>
      </TableRow></TableHeader><TableBody>
        {(account?.balances ?? []).filter((balance) => balance.asset === base).map((balance) => {
          const market = markets.find((item) => item.base_asset === balance.asset);
          const value = balance.asset === "USDT" ? Number(balance.free) + Number(balance.locked) :
            (Number(balance.free) + Number(balance.locked)) * Number(market?.last_price ?? 0);
          return <TableRow key={balance.asset}><TableCell>{balance.asset}</TableCell>
            <TableCell className="font-mono">{balance.asset === "USDT" ? formatPrice(balance.free) : formatQty(balance.free)}</TableCell>
            <TableCell className="font-mono">{balance.asset === "USDT" ? formatPrice(balance.locked) : formatQty(balance.locked)}</TableCell>
            <TableCell className="font-mono">{formatPrice(value)}</TableCell></TableRow>;
        })}
      </TableBody></Table>}
      {showActivity && failed && <p role="alert" className="px-3 py-2 text-xs text-negative">{t("orders.sandboxUnavailable")}</p>}
      {showActivity && snapshot?.status.mode === "testnet" &&
        <SandboxActivity tab={tab} rows={sandboxRows} snapshot={snapshot} market={market} />}
      {tab === "risk" && <RiskPanel risk={risk} onRisk={onRisk} />}
      {tab === "bots" && <BotsPanel pollMs={pollMs} />}
    </CardContent>
  </Card>;
}
