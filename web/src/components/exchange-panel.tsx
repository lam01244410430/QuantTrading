"use client";

import * as React from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { formatPrice, formatQty } from "@/lib/format";
import { LIVE_MAX_ORDER_NOTIONAL_USDT, liveMessage } from "@/lib/live-contract";
import { PAPER_SYMBOLS } from "@/lib/paper-contract";
import type {
  LiveAccount, LiveOrder, LiveOrderType, LiveRiskStatus, LiveStatus, PaperSide, ReconciliationBreak,
} from "@/lib/types";

const REFRESH_MS = 15_000;
const OPEN: ReadonlySet<string> = new Set(["pending_submit", "new", "partially_filled"]);
const LIMIT_FIELDS = [
  ["max_order_notional_usdt", "Max order (USDT)"],
  ["max_position_notional_usdt", "Max position (USDT)"],
  ["max_total_exposure_usdt", "Max exposure (USDT)"],
  ["daily_loss_limit_usdt", "Daily loss (USDT)"],
] as const;

export function sandboxLabel(status: Pick<LiveStatus, "mode" | "sandbox">) {
  if (status.mode === "paper") return "Paper only";
  if (status.mode === "live") return "Binance mainnet · REAL MONEY";
  return status.sandbox === "demo" ? "Binance Demo Trading" : "Binance Spot Test Network";
}

type CancelCounts = { cancelled_orders: number; failed_cancels: number };

export function haltNotice(scope: string, counts: CancelCounts) {
  const failed = counts.failed_cancels > 0
    ? ` ${counts.failed_cancels} could not be cancelled and may still be open on the exchange.` : "";
  return `${scope} ${counts.cancelled_orders} open exchange order(s) cancelled.${failed}`;
}

export function cancelNotice(order: Pick<LiveOrder, "status" | "filled_quantity" | "quantity">) {
  if (order.status === "cancelled") {
    return Number(order.filled_quantity) > 0
      ? `Rest of the order cancelled; ${formatQty(order.filled_quantity)} of ${formatQty(order.quantity)} had already filled.`
      : "Exchange order cancelled.";
  }
  return `The order was not cancelled: the exchange reports it as ${order.status}.`;
}

/** The first reason new exchange orders are refused, or null when they can be placed. */
export function exchangeBlock(status: LiveStatus): string | null {
  if (status.mode === "paper") return "exchange_mode_paper";
  if (!status.credentials_configured) return "exchange_credentials_missing";
  if (status.controls.global_halt) return "global_halt";
  // The exchange halt is tripped by the shared key; a user with their own key is not behind it.
  if (status.controls.exchange_halt && status.credentials_source !== "user") return "exchange_halt";
  if (!status.risk.live_enabled) return "live_disabled";
  if (status.risk.halted) return "risk_halted";
  return null;
}

function riskValues(risk: LiveRiskStatus) {
  return {
    max_order_notional_usdt: risk.max_order_notional_usdt,
    max_position_notional_usdt: risk.max_position_notional_usdt,
    max_total_exposure_usdt: risk.max_total_exposure_usdt,
    daily_loss_limit_usdt: risk.daily_loss_limit_usdt,
    max_open_orders: String(risk.max_open_orders),
  };
}

async function call<T>(path: string, method: "GET" | "POST" | "PUT" | "DELETE" = "GET", body?: unknown): Promise<T> {
  const response = await fetch(path, {
    method, cache: "no-store",
    headers: body === undefined ? undefined : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const payload = await response.json().catch(() => ({})) as T & { ok?: boolean; error?: string };
  if (response.status === 401) { window.location.reload(); throw new Error("Unauthorized"); }
  if (!response.ok || !payload.ok) throw new Error(liveMessage(payload.error, "Exchange request failed."));
  return payload;
}

export function ExchangePanel() {
  const [status, setStatus] = React.useState<LiveStatus | null>(null);
  const [account, setAccount] = React.useState<LiveAccount | null>(null);
  const [orders, setOrders] = React.useState<LiveOrder[]>([]);
  const [breaks, setBreaks] = React.useState<ReconciliationBreak[]>([]);
  const [error, setError] = React.useState<string | null>(null);
  const [loadError, setLoadError] = React.useState<string | null>(null);
  const [notice, setNotice] = React.useState<string | null>(null);
  const [busy, setBusy] = React.useState(false);
  const [confirm, setConfirm] = React.useState<"user" | "global" | null>(null);
  const [symbol, setSymbol] = React.useState<string>("BTCUSDT");
  const [side, setSide] = React.useState<PaperSide>("BUY");
  const [type, setType] = React.useState<LiveOrderType>("LIMIT");
  const [quantity, setQuantity] = React.useState("");
  const [limitPrice, setLimitPrice] = React.useState("");
  const [limits, setLimits] = React.useState<ReturnType<typeof riskValues> | null>(null);
  const [enabled, setEnabled] = React.useState(false);
  const [password, setPassword] = React.useState("");
  const [apiKey, setApiKey] = React.useState("");
  const [apiSecret, setApiSecret] = React.useState("");
  const [keyPassword, setKeyPassword] = React.useState("");
  const dirty = React.useRef(false);

  const refresh = React.useCallback(async () => {
    try {
      const { status: next } = await call<{ status: LiveStatus }>("/api/live/status");
      setStatus(next);
      if (!dirty.current) { setLimits(riskValues(next.risk)); setEnabled(next.risk.live_enabled); }
      const breakList = await call<{ result: { breaks: ReconciliationBreak[] } }>("/api/live/reconciliation");
      setBreaks(breakList.result.breaks.filter((item) => !item.resolved_at));
      if (next.mode !== "paper") {
        const orderList = await call<{ result: { orders: LiveOrder[] } }>("/api/live/orders?limit=50");
        setOrders(orderList.result.orders);
        if (next.credentials_configured) {
          setAccount((await call<{ account: LiveAccount }>("/api/live/account")).account);
        }
      }
      setLoadError(null);
    } catch (caught) {
      setLoadError(caught instanceof Error ? caught.message : "Exchange status unavailable.");
    }
  }, []);

  React.useEffect(() => {
    void refresh();
    const timer = window.setInterval(() => void refresh(), REFRESH_MS);
    return () => window.clearInterval(timer);
  }, [refresh]);

  async function act(run: () => Promise<string>) {
    setBusy(true); setError(null); setNotice(null);
    try {
      setNotice(await run());
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Exchange request failed.");
    } finally {
      setConfirm(null);
      await refresh();
      setBusy(false);
    }
  }

  if (!status) {
    return <Card><CardHeader><CardTitle>Exchange sandbox</CardTitle></CardHeader>
      <CardContent className="text-sm">
        {loadError ? <p role="alert" className="text-negative">{loadError}</p>
          : <p className="text-text-muted">Loading exchange status…</p>}
      </CardContent></Card>;
  }

  const blocked = exchangeBlock(status);
  const paper = status.mode === "paper";
  const real = status.mode === "live";
  const keyName = real ? "mainnet" : "sandbox";
  const anyHalt = status.controls.global_halt || status.controls.exchange_halt;
  return (
    <Card>
      <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-3">
        <CardTitle>{real ? "Exchange (real money)" : "Exchange sandbox"}</CardTitle>
        <div className="flex flex-wrap items-center gap-2">
          <Badge variant={real ? "negative" : undefined}>{sandboxLabel(status)}</Badge>
          {!paper && <Badge variant={blocked ? "negative" : "positive"}>{blocked ? "ORDERS BLOCKED" : "ORDERS ENABLED"}</Badge>}
          {status.open_breaks > 0 && <Badge variant="negative">{status.open_breaks} BREAKS</Badge>}
        </div>
      </CardHeader>
      <CardContent className="space-y-5 text-sm">
        {real ? <p role="alert" className="rounded border border-negative p-3 text-negative">
          Real money. Orders go to the Binance mainnet account and a filled order cannot be undone.
          Manual orders only, at most {LIVE_MAX_ORDER_NOTIONAL_USDT} USDT each; bots cannot place them.
        </p> : <p className="text-text-muted">
          Test funds only. Orders go to the Binance sandbox account.
        </p>}
        {blocked && <p role="status" className="rounded border border-border-strong p-3">{liveMessage(blocked, blocked)}</p>}
        {error && <p role="alert" className="text-negative">{error}</p>}
        {loadError && loadError !== error && <p role="alert" className="text-negative">{loadError}</p>}
        {notice && <p role="status" className="text-positive">{notice}</p>}

        {!paper && <>
          <p className="font-mono text-meta text-text-muted">
            Equity {formatPrice(account?.equity_usdt)} USDT
            {(account?.balances ?? []).map((item) => ` · ${item.asset} ${formatQty(item.free)}${Number(item.locked) > 0 ? ` (+${formatQty(item.locked)} locked)` : ""}`).join("")}
            {" "}· reconciled {status.reconciled_at ? new Date(status.reconciled_at).toLocaleTimeString() : "never"}
          </p>

          <form className="grid items-end gap-3 sm:grid-cols-6" aria-label="Exchange order" onSubmit={(event) => {
            event.preventDefault();
            void act(async () => {
              const body = { symbol, side, type, quantity, ...(type === "LIMIT" ? { limit_price: limitPrice } : {}) };
              const { order } = await call<{ order: LiveOrder }>("/api/live/orders", "POST", body);
              setQuantity("");
              return `Order ${order.status}: ${order.side} ${formatQty(order.quantity)} ${order.symbol}.`;
            });
          }}>
            <label className="space-y-1 text-xs text-text-muted">Market
              <select className="h-9 w-full rounded border border-border-strong bg-surface px-2 text-sm text-text"
                value={symbol} onChange={(event) => setSymbol(event.target.value)}>
                {PAPER_SYMBOLS.map((item) => <option key={item}>{item}</option>)}
              </select></label>
            <label className="space-y-1 text-xs text-text-muted">Side
              <select className="h-9 w-full rounded border border-border-strong bg-surface px-2 text-sm text-text"
                value={side} onChange={(event) => setSide(event.target.value as PaperSide)}>
                <option>BUY</option><option>SELL</option>
              </select></label>
            <label className="space-y-1 text-xs text-text-muted">Type
              <select className="h-9 w-full rounded border border-border-strong bg-surface px-2 text-sm text-text"
                value={type} onChange={(event) => setType(event.target.value as LiveOrderType)}>
                <option>LIMIT</option><option>MARKET</option>
              </select></label>
            <label className="space-y-1 text-xs text-text-muted">Amount
              <Input value={quantity} inputMode="decimal" pattern="[0-9]{1,10}(\.[0-9]{1,8})?" required
                onChange={(event) => setQuantity(event.target.value)} /></label>
            <label className="space-y-1 text-xs text-text-muted">Limit price
              <Input value={type === "LIMIT" ? limitPrice : ""} inputMode="decimal" pattern="[0-9]{1,12}(\.[0-9]{1,8})?"
                required={type === "LIMIT"} disabled={type === "MARKET"}
                onChange={(event) => setLimitPrice(event.target.value)} /></label>
            <Button type="submit" disabled={busy || blocked !== null}>{real ? "Place REAL order" : "Place sandbox order"}</Button>
          </form>

          <Table><TableHeader><TableRow>
            <TableHead>Market</TableHead><TableHead>Side</TableHead><TableHead>Type</TableHead><TableHead>Status</TableHead>
            <TableHead>Filled / Amount</TableHead><TableHead>Limit</TableHead><TableHead>Quote</TableHead>
            <TableHead>Updated</TableHead><TableHead />
          </TableRow></TableHeader><TableBody>
            {orders.map((order) => <TableRow key={order.id}>
              <TableCell>{order.symbol}</TableCell><TableCell>{order.side}</TableCell><TableCell>{order.type}</TableCell>
              <TableCell>{order.status}{order.reject_reason ? ` (${order.reject_reason})` : ""}</TableCell>
              <TableCell className="font-mono">{formatQty(order.filled_quantity)} / {formatQty(order.quantity)}</TableCell>
              <TableCell className="font-mono">{formatPrice(order.limit_price)}</TableCell>
              <TableCell className="font-mono">{formatPrice(order.quote_quantity)}</TableCell>
              <TableCell>{new Date(order.updated_at).toLocaleString()}</TableCell>
              <TableCell>{OPEN.has(order.status) && <Button type="button" size="sm" variant="outline" disabled={busy}
                onClick={() => void act(async () => {
                  const result = await call<{ order: LiveOrder }>(`/api/live/orders/${order.id}/cancel`, "POST");
                  return cancelNotice(result.order);
                })}>Cancel</Button>}</TableCell>
            </TableRow>)}
            {orders.length === 0 && <TableRow><TableCell colSpan={9} className="text-center text-xs text-text-muted">No exchange orders.</TableCell></TableRow>}
          </TableBody></Table>

        </>}

        {breaks.length > 0 && <div className="space-y-2" aria-label="Reconciliation breaks">
          <h3 className="font-medium">Open reconciliation breaks</h3>
          {breaks.map((item) => <div key={item.id} className="flex flex-wrap items-center justify-between gap-2 rounded border border-negative p-2">
            <span className="font-mono text-meta">{item.kind} · {item.ref} · {JSON.stringify(item.detail)}</span>
            <Button type="button" size="sm" variant="outline" disabled={busy} onClick={() => void act(async () => {
              await call(`/api/live/reconciliation/${item.id}/resolve`, "POST");
              return "Break marked resolved.";
            })}>Mark resolved</Button>
          </div>)}
        </div>}

        {limits && <form className="grid items-end gap-3 sm:grid-cols-3" aria-label="Exchange risk settings" onSubmit={(event) => {
          event.preventDefault();
          void act(async () => {
            await call("/api/live/risk", "PUT", {
              live_enabled: enabled,
              max_order_notional_usdt: limits.max_order_notional_usdt,
              max_position_notional_usdt: limits.max_position_notional_usdt,
              max_total_exposure_usdt: limits.max_total_exposure_usdt,
              daily_loss_limit_usdt: limits.daily_loss_limit_usdt,
              max_open_orders: Number(limits.max_open_orders),
              ...(password ? { password } : {}),
            });
            dirty.current = false;
            setPassword("");
            return "Exchange risk settings saved.";
          });
        }}>
          {LIMIT_FIELDS.map(([key, label]) => <label key={key} className="space-y-1 text-xs text-text-muted">
            {label}<Input value={limits[key]} inputMode="decimal" pattern="[0-9]{1,7}(\.[0-9]{1,8})?" required
              onChange={(event) => { dirty.current = true; setLimits({ ...limits, [key]: event.target.value }); }} />
          </label>)}
          <label className="space-y-1 text-xs text-text-muted">Max open orders
            <Input value={limits.max_open_orders} inputMode="numeric" pattern="[1-9]|[1-4][0-9]|50" required
              onChange={(event) => { dirty.current = true; setLimits({ ...limits, max_open_orders: event.target.value }); }} />
          </label>
          <label className="flex h-9 items-center gap-2 text-sm">
            <input type="checkbox" checked={enabled}
              onChange={(event) => { dirty.current = true; setEnabled(event.target.checked); }} />
            Allow exchange orders for this account
          </label>
          {enabled && !status.risk.live_enabled && <label className="space-y-1 text-xs text-text-muted">
            Account password (required to enable)
            <Input type="password" autoComplete="current-password" value={password} required maxLength={1024}
              onChange={(event) => setPassword(event.target.value)} />
          </label>}
          <div className="sm:col-span-3"><Button type="submit" disabled={busy}>Save exchange risk settings</Button></div>
        </form>}

        {!paper && <form className="grid items-end gap-3 sm:grid-cols-3" aria-label="Exchange API key" onSubmit={(event) => {
          event.preventDefault();
          void act(async () => {
            const body = { api_key: apiKey, api_secret: apiSecret, password: keyPassword };
            // The secret and the password do not stay in the form after a refused save either.
            setApiSecret(""); setKeyPassword("");
            await call("/api/live/credentials", "PUT", body);
            setApiKey("");
            return `Your ${keyName} API key was checked with the exchange and saved.`;
          });
        }}>
          <p className="text-text-muted sm:col-span-3">
            {status.credentials_source === "user"
              ? `Orders use your own ${keyName} API key ending in ${status.credentials_key_hint}.`
              : status.credentials_source === "shared"
                ? `Orders use the ${keyName} account shared by this server.`
                : `No ${keyName} API key is available for this account.`}
            {" "}A saved key is stored encrypted and is never shown again.
          </p>
          {status.credentials_storage ? <>
            <label className="space-y-1 text-xs text-text-muted">{real ? "Mainnet" : "Sandbox"} API key
              <Input value={apiKey} autoComplete="off" required pattern="[A-Za-z0-9]{16,128}"
                title="16 to 128 letters and digits"
                onChange={(event) => setApiKey(event.target.value.trim())} />
            </label>
            <label className="space-y-1 text-xs text-text-muted">{real ? "Mainnet" : "Sandbox"} API secret
              <Input type="password" value={apiSecret} autoComplete="off" required pattern="[A-Za-z0-9]{16,128}"
                title="16 to 128 letters and digits"
                onChange={(event) => setApiSecret(event.target.value.trim())} />
            </label>
            <label className="space-y-1 text-xs text-text-muted">Account password
              <Input type="password" autoComplete="current-password" value={keyPassword} required maxLength={1024}
                onChange={(event) => setKeyPassword(event.target.value)} />
            </label>
            <div className="flex flex-wrap gap-2 sm:col-span-3">
              <Button type="submit" disabled={busy}>Save my API key</Button>
              {status.credentials_source === "user" && <Button type="button" variant="destructive" disabled={busy}
                onClick={() => void act(async () => {
                  await call("/api/live/credentials", "DELETE"); return "Your stored API key was removed.";
                })}>Remove my API key</Button>}
            </div>
          </> : <p className="text-text-muted sm:col-span-3">Storing your own key is not set up on this server.</p>}
        </form>}

        <div className="flex flex-wrap gap-2">
          {status.risk.halted
            ? <Button type="button" disabled={busy} onClick={() => void act(async () => {
              await call("/api/live/risk/resume", "POST"); return "Exchange orders resumed for this account.";
            })}>Resume my exchange orders</Button>
            : confirm === "user"
              ? <Button type="button" variant="destructive" disabled={busy} onClick={() => void act(async () => {
                const { risk } = await call<{ risk: CancelCounts }>("/api/live/risk/halt", "POST");
                return haltNotice("Exchange orders halted for this account.", risk);
              })}>Confirm: halt my exchange orders</Button>
              : <Button type="button" variant="destructive" onClick={() => setConfirm("user")}>Halt my exchange orders</Button>}
          {anyHalt && <Button type="button" disabled={busy} onClick={() => void act(async () => {
            await call("/api/ops/trading-resume", "POST"); return "Global and exchange halts lifted.";
          })}>Lift {status.controls.global_halt ? "global halt" : "exchange halt"}</Button>}
          {/* The exchange halt leaves users with their own key trading, so the global switch stays available. */}
          {status.controls.global_halt
            ? null
            : confirm === "global"
              ? <Button type="button" variant="destructive" disabled={busy} onClick={() => void act(async () => {
                const { controls } = await call<{ controls: CancelCounts }>("/api/ops/trading-halt", "POST");
                return haltNotice("Global kill switch on: paper and exchange orders are refused.", controls);
              })}>Confirm: halt ALL trading (paper too)</Button>
              : <Button type="button" variant="destructive" onClick={() => setConfirm("global")}>Global kill switch</Button>}
          {confirm && <Button type="button" variant="outline" onClick={() => setConfirm(null)}>Cancel</Button>}
        </div>
        {anyHalt && status.controls.reason && <p className="font-mono text-meta text-text-muted">
          Halt reason: {status.controls.reason}{status.controls.set_by ? ` (by ${status.controls.set_by})` : ""}
        </p>}
      </CardContent>
    </Card>
  );
}
