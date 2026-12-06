"use client";

import * as React from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { useI18n } from "@/components/locale-provider";
import { formatPrice, formatQty, formatDateTime, formatTime } from "@/lib/format";
import { tError, translator, tStatus, type Translate } from "@/lib/i18n/translate";
import { LIVE_MAX_ORDER_NOTIONAL_USDT, liveMessage, withLiveOrderRequestId } from "@/lib/live-contract";
import { LIVE_BOT_CAPITAL_USDT, LIVE_BOT_ENTRY_NOTIONAL_USDT } from "@/lib/paper-bot-contract";
import { PAPER_SYMBOLS } from "@/lib/paper-contract";
import type {
  LiveAccount, LiveOrder, LiveOrderType, LiveRiskStatus, LiveStatus, PaperSide, ReconciliationBreak,
} from "@/lib/types";

const REFRESH_MS = 15_000;
const OPEN: ReadonlySet<string> = new Set(["pending_submit", "new", "partially_filled"]);
const LIMIT_FIELDS = [
  ["max_order_notional_usdt", "exchange.risk.maxOrder"],
  ["max_position_notional_usdt", "exchange.risk.maxPosition"],
  ["max_total_exposure_usdt", "exchange.risk.maxExposure"],
  ["daily_loss_limit_usdt", "exchange.risk.dailyLoss"],
] as const;

const EN = translator("en");

export function sandboxLabel(status: Pick<LiveStatus, "mode" | "sandbox">, t: Translate = EN) {
  if (status.mode === "paper") return t("exchange.label.paper");
  if (status.mode === "live") return t("exchange.label.mainnet");
  return t(status.sandbox === "demo" ? "exchange.label.demo" : "exchange.label.testnet");
}

type CancelCounts = { cancelled_orders: number; failed_cancels: number };

export function haltNotice(scope: string, counts: CancelCounts, t: Translate = EN) {
  const failed = counts.failed_cancels > 0
    ? ` ${t("exchange.halt.failed", { count: counts.failed_cancels })}` : "";
  return `${scope} ${t("exchange.halt.cancelled", { count: counts.cancelled_orders })}${failed}`;
}

export function cancelNotice(
  order: Pick<LiveOrder, "status" | "filled_quantity" | "quantity">,
  t: Translate = EN,
) {
  if (order.status === "cancelled") {
    return Number(order.filled_quantity) > 0
      ? t("exchange.cancel.partial", { filled: formatQty(order.filled_quantity), quantity: formatQty(order.quantity) })
      : t("exchange.cancel.done");
  }
  return t("exchange.cancel.not", { status: tStatus(t, order.status) });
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

/** A refused request; `code` is the server's error code or text, translated where it is shown. */
class LiveCallError extends Error {
  constructor(readonly code: string | undefined, readonly status: number) { super(code ?? "exchange_request_failed"); }
}

function errorText(caught: unknown, fallback: string, t: Translate) {
  if (caught instanceof LiveCallError) return liveMessage(caught.code, fallback, t);
  return caught instanceof Error ? tError(t, caught.message) : fallback;
}

/** Text kept as a function of the translator, so it follows a language switch. */
type Message = (t: Translate) => string;

async function call<T>(path: string, method: "GET" | "POST" | "PUT" | "DELETE" = "GET", body?: unknown): Promise<T> {
  const response = await fetch(path, {
    method, cache: "no-store",
    headers: body === undefined ? undefined : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const payload = await response.json().catch(() => ({})) as T & { ok?: boolean; error?: string };
  if (response.status === 401) { window.location.reload(); throw new LiveCallError("Unauthorized", 401); }
  if (!response.ok || !payload.ok) throw new LiveCallError(payload.error, response.status);
  return payload;
}

export function ExchangePanel() {
  const { t, locale } = useI18n();
  const [status, setStatus] = React.useState<LiveStatus | null>(null);
  const [account, setAccount] = React.useState<LiveAccount | null>(null);
  const [orders, setOrders] = React.useState<LiveOrder[]>([]);
  const [breaks, setBreaks] = React.useState<ReconciliationBreak[]>([]);
  const [failure, setFailure] = React.useState<Message | null>(null);
  const [loadFailure, setLoadFailure] = React.useState<Message | null>(null);
  const [pendingNotice, setNotice] = React.useState<Message | null>(null);
  const error = failure?.(t) ?? null;
  const loadError = loadFailure?.(t) ?? null;
  const notice = pendingNotice?.(t) ?? null;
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
  const [userResumePassword, setUserResumePassword] = React.useState("");
  const [globalResumePassword, setGlobalResumePassword] = React.useState("");
  const [apiKey, setApiKey] = React.useState("");
  const [apiSecret, setApiSecret] = React.useState("");
  const [keyPassword, setKeyPassword] = React.useState("");
  const dirty = React.useRef(false);
  const orderRequestKey = React.useRef<string | null>(null);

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
      setLoadFailure(null);
    } catch (caught) {
      setLoadFailure(() => (t: Translate) => errorText(caught, t("exchange.err.status"), t));
    }
  }, []);

  React.useEffect(() => {
    void refresh();
    const timer = window.setInterval(() => void refresh(), REFRESH_MS);
    return () => window.clearInterval(timer);
  }, [refresh]);

  async function act(run: () => Promise<Message>) {
    setBusy(true); setFailure(null); setNotice(null);
    try {
      const message = await run();
      setNotice(() => message);
    } catch (caught) {
      setFailure(() => (t: Translate) => errorText(caught, t("exchange.err.request"), t));
    } finally {
      setConfirm(null);
      await refresh();
      setBusy(false);
    }
  }

  if (!status) {
    return <Card><CardHeader><CardTitle>{t("exchange.title.sandbox")}</CardTitle></CardHeader>
      <CardContent className="text-sm">
        {loadError ? <p role="alert" className="text-negative">{loadError}</p>
          : <p className="text-text-muted">{t("exchange.loading")}</p>}
      </CardContent></Card>;
  }

  const blocked = exchangeBlock(status);
  const paper = status.mode === "paper";
  const real = status.mode === "live";
  const keyName = t(real ? "exchange.key.mainnet" : "exchange.key.sandbox");
  const anyHalt = status.controls.global_halt || status.controls.exchange_halt;
  const riskNeedsConfirmation = Boolean(limits && (
    (enabled && !status.risk.live_enabled) ||
    LIMIT_FIELDS.some(([key]) => Number(limits[key]) > Number(status.risk[key])) ||
    Number(limits.max_open_orders) > status.risk.max_open_orders
  ));
  return (
    <Card>
      <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-3">
        <CardTitle>{t(real ? "exchange.title.real" : "exchange.title.sandbox")}</CardTitle>
        <div className="flex flex-wrap items-center gap-2">
          <Badge variant={real ? "negative" : undefined}>{sandboxLabel(status, t)}</Badge>
          {!paper && <Badge variant={blocked ? "negative" : "positive"}>{t(blocked ? "exchange.badge.blocked" : "exchange.badge.enabled")}</Badge>}
          {status.open_breaks > 0 && <Badge variant="negative">{t("exchange.badge.breaks", { count: status.open_breaks })}</Badge>}
        </div>
      </CardHeader>
      <CardContent className="space-y-5 text-sm">
        {real ? <p role="alert" className="rounded border border-negative p-3 text-negative">
          {t("exchange.warn.real", {
            max: LIVE_MAX_ORDER_NOTIONAL_USDT, entry: LIVE_BOT_ENTRY_NOTIONAL_USDT, total: LIVE_BOT_CAPITAL_USDT,
          })}
        </p> : <p className="text-text-muted">
          {t(paper ? "exchange.note.paper" : "exchange.note.sandbox")}
        </p>}
        {blocked && <p role="status" className="rounded border border-border-strong p-3">{liveMessage(blocked, blocked, t)}</p>}
        {error && <p role="alert" className="text-negative">{error}</p>}
        {loadError && loadError !== error && <p role="alert" className="text-negative">{loadError}</p>}
        {notice && <p role="status" className="text-positive">{notice}</p>}

        {!paper && <>
          <p className="font-mono text-meta text-text-muted">
            {t("common.equity")} {formatPrice(account?.equity_usdt)} USDT
            {(account?.balances ?? []).map((item) => ` · ${item.asset} ${formatQty(item.free)}${Number(item.locked) > 0 ? ` ${t("exchange.locked", { amount: formatQty(item.locked) })}` : ""}`).join("")}
            {" "}· {t("exchange.reconciled", { time: status.reconciled_at ? formatTime(status.reconciled_at, locale) : t("exchange.never") })}
          </p>

          <form className="grid items-end gap-3 sm:grid-cols-6" aria-label={t("exchange.form.order")} onSubmit={(event) => {
            event.preventDefault();
            void act(async () => {
              const body = { symbol, side, type, quantity, ...(type === "LIMIT" ? { limit_price: limitPrice } : {}) };
              const { order } = await withLiveOrderRequestId(
                orderRequestKey, body,
                (request) => call<{ order: LiveOrder }>("/api/live/orders", "POST", request),
              );
              setQuantity("");
              return (t) => t("exchange.notice.order", {
                status: tStatus(t, order.status), side: order.side, quantity: formatQty(order.quantity), symbol: order.symbol,
              });
            });
          }}>
            <label className="space-y-1 text-xs text-text-muted">{t("exchange.form.market")}
              <select className="h-9 w-full rounded border border-border-strong bg-surface px-2 text-sm text-text"
                value={symbol} onChange={(event) => { orderRequestKey.current = null; setSymbol(event.target.value); }}>
                {PAPER_SYMBOLS.map((item) => <option key={item}>{item}</option>)}
              </select></label>
            <label className="space-y-1 text-xs text-text-muted">{t("common.side")}
              <select className="h-9 w-full rounded border border-border-strong bg-surface px-2 text-sm text-text"
                value={side} onChange={(event) => { orderRequestKey.current = null; setSide(event.target.value as PaperSide); }}>
                <option>BUY</option><option>SELL</option>
              </select></label>
            <label className="space-y-1 text-xs text-text-muted">{t("exchange.form.type")}
              <select className="h-9 w-full rounded border border-border-strong bg-surface px-2 text-sm text-text"
                value={type} onChange={(event) => { orderRequestKey.current = null; setType(event.target.value as LiveOrderType); }}>
                <option>LIMIT</option><option>MARKET</option>
              </select></label>
            <label className="space-y-1 text-xs text-text-muted">{t("common.amount")}
              <Input value={quantity} inputMode="decimal" pattern="[0-9]{1,10}(\.[0-9]{1,8})?" required
                onChange={(event) => { orderRequestKey.current = null; setQuantity(event.target.value); }} /></label>
            <label className="space-y-1 text-xs text-text-muted">{t("exchange.form.limitPrice")}
              <Input value={type === "LIMIT" ? limitPrice : ""} inputMode="decimal" pattern="[0-9]{1,12}(\.[0-9]{1,8})?"
                required={type === "LIMIT"} disabled={type === "MARKET"}
                onChange={(event) => { orderRequestKey.current = null; setLimitPrice(event.target.value); }} /></label>
            <Button type="submit" disabled={busy || blocked !== null}>{t(real ? "exchange.submit.real" : "exchange.submit.sandbox")}</Button>
          </form>

          <Table><TableHeader><TableRow>
            <TableHead>{t("exchange.form.market")}</TableHead><TableHead>{t("common.side")}</TableHead><TableHead>{t("exchange.form.type")}</TableHead><TableHead>{t("common.status")}</TableHead>
            <TableHead>{t("exchange.col.filledAmount")}</TableHead><TableHead>{t("exchange.col.limit")}</TableHead><TableHead>{t("exchange.col.quote")}</TableHead>
            <TableHead>{t("exchange.col.updated")}</TableHead><TableHead />
          </TableRow></TableHeader><TableBody>
            {orders.map((order) => <TableRow key={order.id}>
              <TableCell>{order.symbol}</TableCell><TableCell>{order.side}</TableCell><TableCell>{order.type}</TableCell>
              <TableCell>{tStatus(t, order.status)}{order.reject_reason ? ` (${order.reject_reason})` : ""}</TableCell>
              <TableCell className="font-mono">{formatQty(order.filled_quantity)} / {formatQty(order.quantity)}</TableCell>
              <TableCell className="font-mono">{formatPrice(order.limit_price)}</TableCell>
              <TableCell className="font-mono">{formatPrice(order.quote_quantity)}</TableCell>
              <TableCell>{formatDateTime(order.updated_at, locale)}</TableCell>
              <TableCell>{OPEN.has(order.status) && <Button type="button" size="sm" variant="outline" disabled={busy}
                onClick={() => void act(async () => {
                  const result = await call<{ order: LiveOrder }>(`/api/live/orders/${order.id}/cancel`, "POST");
                  return (t) => cancelNotice(result.order, t);
                })}>{t("common.cancel")}</Button>}</TableCell>
            </TableRow>)}
            {orders.length === 0 && <TableRow><TableCell colSpan={9} className="text-center text-xs text-text-muted">{t("exchange.empty")}</TableCell></TableRow>}
          </TableBody></Table>

        </>}

        {breaks.length > 0 && <div className="space-y-2" aria-label={t("exchange.breaks.label")}>
          <h3 className="font-medium">{t("exchange.breaks.title")}</h3>
          {breaks.map((item) => <div key={item.id} className="flex flex-wrap items-center justify-between gap-2 rounded border border-negative p-2">
            <span className="font-mono text-meta">{item.kind} · {item.ref} · {JSON.stringify(item.detail)}</span>
            <Button type="button" size="sm" variant="outline" disabled={busy} onClick={() => void act(async () => {
              await call(`/api/live/reconciliation/${item.id}/resolve`, "POST");
              return (t) => t("exchange.breaks.resolved");
            })}>{t("exchange.breaks.resolve")}</Button>
          </div>)}
        </div>}

        {limits && <form className="grid items-end gap-3 sm:grid-cols-3" aria-label={t("exchange.risk.form")} onSubmit={(event) => {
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
            return (t) => t("exchange.risk.saved");
          });
        }}>
          {LIMIT_FIELDS.map(([key, label]) => <label key={key} className="space-y-1 text-xs text-text-muted">
            {t(label)}<Input value={limits[key]} inputMode="decimal" pattern="[0-9]{1,7}(\.[0-9]{1,8})?" required
              onChange={(event) => { dirty.current = true; setLimits({ ...limits, [key]: event.target.value }); }} />
          </label>)}
          <label className="space-y-1 text-xs text-text-muted">{t("exchange.risk.maxOpen")}
            <Input value={limits.max_open_orders} inputMode="numeric" pattern="[1-9]|[1-4][0-9]|50" required
              onChange={(event) => { dirty.current = true; setLimits({ ...limits, max_open_orders: event.target.value }); }} />
          </label>
          <label className="flex h-9 items-center gap-2 text-sm">
            <input type="checkbox" checked={enabled}
              onChange={(event) => { dirty.current = true; setEnabled(event.target.checked); }} />
            {t("exchange.risk.allow")}
          </label>
          {riskNeedsConfirmation && <label className="space-y-1 text-xs text-text-muted">
            {t("exchange.risk.password")}
            <Input type="password" autoComplete="current-password" value={password} maxLength={1024}
              onChange={(event) => setPassword(event.target.value)} />
          </label>}
          <div className="sm:col-span-3"><Button type="submit" disabled={busy}>{t("exchange.risk.save")}</Button></div>
        </form>}

        {!paper && <form className="grid items-end gap-3 sm:grid-cols-3" aria-label={t("exchange.key.form")} onSubmit={(event) => {
          event.preventDefault();
          void act(async () => {
            const body = { api_key: apiKey, api_secret: apiSecret, password: keyPassword };
            // The secret and the password do not stay in the form after a refused save either.
            setApiSecret(""); setKeyPassword("");
            await call("/api/live/credentials", "PUT", body);
            setApiKey("");
            return (t) => t("exchange.key.saved", { name: t(real ? "exchange.key.mainnet" : "exchange.key.sandbox") });
          });
        }}>
          <p className="text-text-muted sm:col-span-3">
            {status.credentials_source === "user"
              ? t("exchange.key.user", { name: keyName, hint: status.credentials_key_hint ?? "" })
              : status.credentials_source === "shared"
                ? t("exchange.key.shared", { name: keyName })
                : t("exchange.key.none", { name: keyName })}
            {" "}{t("exchange.key.stored")}
          </p>
          {status.credentials_storage ? <>
            <label className="space-y-1 text-xs text-text-muted">{t("exchange.key.apiKey", { name: keyName })}
              <Input value={apiKey} autoComplete="off" required pattern="[A-Za-z0-9]{16,128}"
                title={t("exchange.key.pattern")}
                onChange={(event) => setApiKey(event.target.value.trim())} />
            </label>
            <label className="space-y-1 text-xs text-text-muted">{t("exchange.key.apiSecret", { name: keyName })}
              <Input type="password" value={apiSecret} autoComplete="off" required pattern="[A-Za-z0-9]{16,128}"
                title={t("exchange.key.pattern")}
                onChange={(event) => setApiSecret(event.target.value.trim())} />
            </label>
            <label className="space-y-1 text-xs text-text-muted">{t("exchange.key.password")}
              <Input type="password" autoComplete="current-password" value={keyPassword} required maxLength={1024}
                onChange={(event) => setKeyPassword(event.target.value)} />
            </label>
            <div className="flex flex-wrap gap-2 sm:col-span-3">
              <Button type="submit" disabled={busy}>{t("exchange.key.save")}</Button>
              {status.credentials_source === "user" && <Button type="button" variant="destructive" disabled={busy}
                onClick={() => void act(async () => {
                  await call("/api/live/credentials", "DELETE"); return (t) => t("exchange.key.removed");
                })}>{t("exchange.key.remove")}</Button>}
            </div>
          </> : <p className="text-text-muted sm:col-span-3">{t("exchange.key.disabled")}</p>}
        </form>}

        <div className="flex flex-wrap items-end gap-2">
          {status.risk.halted
            ? <>
              <label className="space-y-1 text-xs text-text-muted">{t("exchange.confirm.password")}
                <Input type="password" autoComplete="current-password" value={userResumePassword} required maxLength={1024}
                  onChange={(event) => setUserResumePassword(event.target.value)} />
              </label>
              <Button type="button" disabled={busy || !userResumePassword} onClick={() => void act(async () => {
                const submittedPassword = userResumePassword; setUserResumePassword("");
                await call("/api/live/risk/resume", "POST", { password: submittedPassword });
                return (t) => t("exchange.halt.resumedMine");
              })}>{t("exchange.halt.resumeMine")}</Button>
            </>
            : confirm === "user"
              ? <Button type="button" variant="destructive" disabled={busy} onClick={() => void act(async () => {
                const { risk } = await call<{ risk: CancelCounts }>("/api/live/risk/halt", "POST");
                return (t) => haltNotice(t("exchange.halt.mineDone"), risk, t);
              })}>{t("exchange.halt.confirmMine")}</Button>
              : <Button type="button" variant="destructive" onClick={() => setConfirm("user")}>{t("exchange.halt.mine")}</Button>}
          {anyHalt && <>
            <label className="space-y-1 text-xs text-text-muted">{t("exchange.confirm.password")}
              <Input type="password" autoComplete="current-password" value={globalResumePassword} required maxLength={1024}
                onChange={(event) => setGlobalResumePassword(event.target.value)} />
            </label>
            <Button type="button" disabled={busy || !globalResumePassword} onClick={() => void act(async () => {
              const submittedPassword = globalResumePassword; setGlobalResumePassword("");
              await call("/api/ops/trading-resume", "POST", { password: submittedPassword });
              return (t) => t("exchange.halt.lifted");
            })}>{t(status.controls.global_halt ? "exchange.halt.liftGlobal" : "exchange.halt.liftExchange")}</Button>
          </>}
          {/* The exchange halt leaves users with their own key trading, so the global switch stays available. */}
          {status.controls.global_halt
            ? null
            : confirm === "global"
              ? <Button type="button" variant="destructive" disabled={busy} onClick={() => void act(async () => {
                const { controls } = await call<{ controls: CancelCounts }>("/api/ops/trading-halt", "POST");
                return (t) => haltNotice(t("exchange.halt.globalDone"), controls, t);
              })}>{t("exchange.halt.confirmGlobal")}</Button>
              : <Button type="button" variant="destructive" onClick={() => setConfirm("global")}>{t("exchange.halt.global")}</Button>}
          {confirm && <Button type="button" variant="outline" onClick={() => setConfirm(null)}>{t("common.cancel")}</Button>}
        </div>
        {anyHalt && status.controls.reason && <p className="font-mono text-meta text-text-muted">
          {t("exchange.halt.reason", { reason: status.controls.reason })}{status.controls.set_by ? ` ${t("exchange.halt.by", { user: status.controls.set_by })}` : ""}
        </p>}
      </CardContent>
    </Card>
  );
}
