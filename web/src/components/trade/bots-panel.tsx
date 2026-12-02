"use client";

import { useAccountEvents } from "@/lib/account-events";
import * as React from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { formatQty } from "@/lib/format";
import { validatePaperBot } from "@/lib/paper-bot-contract";
import { paperOrderError } from "@/lib/paper-order-errors";
import type { PaperBot, PaperBotEvent } from "@/lib/types";

const SYMBOLS = ["BTCUSDT", "ETHUSDT", "BNBUSDT", "SOLUSDT", "XRPUSDT", "DOGEUSDT", "ADAUSDT", "TRXUSDT", "LINKUSDT", "AVAXUSDT"];
export function BotsPanel({ pollMs }: { pollMs: number }) {
  const [bots, setBots] = React.useState<PaperBot[]>([]);
  const [events, setEvents] = React.useState<PaperBotEvent[]>([]);
  const [selected, setSelected] = React.useState<string | null>(null);
  const [name, setName] = React.useState("");
  const [symbol, setSymbol] = React.useState(SYMBOLS[0]);
  const [interval, setInterval] = React.useState("15m");
  const [strategy, setStrategy] = React.useState("sma_cross");
  const [fast, setFast] = React.useState("7");
  const [slow, setSlow] = React.useState("25");
  const [period, setPeriod] = React.useState("14");
  const [oversold, setOversold] = React.useState("30");
  const [overbought, setOverbought] = React.useState("70");
  const [notional, setNotional] = React.useState("100");
  const [venue, setVenue] = React.useState("paper");
  const [error, setError] = React.useState("");
  const [busy, setBusy] = React.useState(false);

  const refresh = React.useCallback(async () => {
    const response = await fetch("/api/paper/bots", { cache: "no-store" });
    const data = await response.json().catch(() => ({})) as { bots?: PaperBot[] };
    if (response.ok) setBots(data.bots ?? []);
    if (selected) {
      const eventResponse = await fetch(`/api/paper/bots/${selected}/events?limit=50`, { cache: "no-store" });
      const eventData = await eventResponse.json().catch(() => ({})) as { events?: PaperBotEvent[] };
      if (eventResponse.ok) setEvents(eventData.events ?? []);
    }
  }, [selected]);
  React.useEffect(() => {
    void refresh();
    const timer = window.setInterval(() => void refresh(), pollMs);
    return () => window.clearInterval(timer);
  }, [refresh, pollMs]);
  const refreshOnEvent = React.useCallback(() => void refresh(), [refresh]);
  useAccountEvents(refreshOnEvent);

  async function action(url: string, method: string, body?: unknown) {
    setBusy(true); setError("");
    try {
      const response = await fetch(url, { method, headers: body ? { "Content-Type": "application/json" } : undefined, body: body ? JSON.stringify(body) : undefined });
      const data = await response.json().catch(() => ({})) as { error?: string };
      if (!response.ok) { setError(paperOrderError(response.status, data.error)); return; }
      await refresh();
    } catch { setError("Network error"); } finally { setBusy(false); }
  }
  const params = strategy === "sma_cross"
    ? { fast: Number(fast), slow: Number(slow) }
    : { period: Number(period), oversold: Number(oversold), overbought: Number(overbought) };
  const createValidation = validatePaperBot({
    name, symbol, interval, strategy, params, order_notional_usdt: notional, venue,
  });
  return <section className="space-y-4 p-4">
    <p className="text-xs text-text-muted">Bots act only on candles that close after they start. Paper bots place paper orders; exchange sandbox bots place test-fund orders on the Binance sandbox and need exchange orders enabled in the exchange risk settings. Both pass the same risk checks as manual orders.</p>
    <form className="grid gap-2 md:grid-cols-4" onSubmit={(event) => {
      event.preventDefault();
      if (!createValidation.valid) return;
      void action("/api/paper/bots", "POST", createValidation.request);
    }}>
      <label className="space-y-1 text-xs text-text-muted">Name
        <Input placeholder="Bot name" value={name} onChange={(e) => setName(e.target.value)} required />
      </label>
      <label className="space-y-1 text-xs text-text-muted">Pair
        <select className="h-9 w-full rounded border bg-surface px-2 text-sm text-foreground" value={symbol} onChange={(e) => setSymbol(e.target.value)}>
          {SYMBOLS.map((value) => <option key={value}>{value}</option>)}
        </select>
      </label>
      <label className="space-y-1 text-xs text-text-muted">Interval
        <select className="h-9 w-full rounded border bg-surface px-2 text-sm text-foreground" value={interval} onChange={(e) => setInterval(e.target.value)}>
          {["15m", "1h", "4h", "1d"].map((value) => <option key={value}>{value}</option>)}
        </select>
      </label>
      <label className="space-y-1 text-xs text-text-muted">Strategy
        <select className="h-9 w-full rounded border bg-surface px-2 text-sm text-foreground" value={strategy} onChange={(e) => setStrategy(e.target.value)}>
          <option value="sma_cross">SMA cross</option><option value="rsi_reversion">RSI reversion</option>
        </select>
      </label>
      {strategy === "sma_cross" ? <>
        <label className="space-y-1 text-xs text-text-muted">Fast SMA
          <Input inputMode="numeric" value={fast} onChange={(e) => setFast(e.target.value)} />
        </label>
        <label className="space-y-1 text-xs text-text-muted">Slow SMA
          <Input inputMode="numeric" value={slow} onChange={(e) => setSlow(e.target.value)} />
        </label>
      </> : <>
        <label className="space-y-1 text-xs text-text-muted">Period
          <Input inputMode="numeric" value={period} onChange={(e) => setPeriod(e.target.value)} />
        </label>
        <label className="space-y-1 text-xs text-text-muted">Oversold
          <Input inputMode="numeric" value={oversold} onChange={(e) => setOversold(e.target.value)} />
        </label>
        <label className="space-y-1 text-xs text-text-muted">Overbought
          <Input inputMode="numeric" value={overbought} onChange={(e) => setOverbought(e.target.value)} />
        </label>
      </>}
      <label className="space-y-1 text-xs text-text-muted">Order size (USDT)
        <Input inputMode="decimal" value={notional} onChange={(e) => setNotional(e.target.value)} />
        <span className="block text-[10px] text-text-muted">Minimum 10 USDT</span>
      </label>
      <label className="space-y-1 text-xs text-text-muted">Orders go to
        <select className="h-9 w-full rounded border bg-surface px-2 text-sm text-foreground" value={venue} onChange={(e) => setVenue(e.target.value)}>
          <option value="paper">Paper account</option><option value="exchange">Exchange sandbox</option>
        </select>
      </label>
      <Button type="submit" disabled={busy || !createValidation.valid}>Create bot</Button>
    </form>
    {error && <p role="alert" className="text-sm text-negative">{error}</p>}
    <div className="space-y-2">
      {bots.map((bot) => {
        const paramsSummary = bot.strategy === "sma_cross"
          ? `SMA ${bot.params.fast}/${bot.params.slow}`
          : `RSI ${bot.params.period} · ${bot.params.oversold}/${bot.params.overbought}`;
        const baseAsset = bot.symbol.replace(/USDT$/, "");
        return <div key={bot.id} className="rounded border p-3">
        <button type="button" className="flex w-full items-center justify-between text-left" onClick={() => setSelected(selected === bot.id ? null : bot.id)}>
          <span><b>{bot.name}</b>{bot.venue === "exchange" && <Badge className="ml-2">sandbox</Badge>} · {bot.symbol} · {bot.interval} · {paramsSummary}</span>
          <span><Badge variant={bot.status === "running" ? "positive" : "default"}>{bot.status}</Badge> <span className="ml-2 font-mono">Position {formatQty(bot.position_qty)} {baseAsset} · {bot.orders_count} orders</span></span>
        </button>
        <div className="mt-2 flex gap-2">
          {bot.status === "running" ? <Button size="sm" variant="outline" disabled={busy} onClick={() => void action(`/api/paper/bots/${bot.id}/stop`, "POST")}>Stop</Button> : <Button size="sm" variant="outline" disabled={busy} onClick={() => void action(`/api/paper/bots/${bot.id}/start`, "POST")}>Start</Button>}
          <Button size="sm" variant="outline" disabled={busy || bot.status === "running"} onClick={() => void action(`/api/paper/bots/${bot.id}`, "DELETE")}>Delete</Button>
        </div>
        {selected === bot.id && <div className="mt-3 border-t pt-2 text-xs">
          {events.map((event) => <p key={event.id}>{new Date(event.created_at).toLocaleString()} · <b className={event.action === "BUY" ? "text-[var(--positive)]" : event.action === "SELL" ? "text-[var(--negative)]" : "text-[var(--bar-muted)]"}>{event.action}</b>{event.action !== "REJECTED" ? (event.detail === "exchange" ? " · exchange sandbox order" : "") : event.detail ? ` · ${paperOrderError(event.detail === "price_unavailable" ? 503 : event.detail === "min_notional" ? 422 : 409, event.detail)}` : ""}</p>)}
          {!events.length && <p className="text-text-muted">No bot events.</p>}
        </div>}
        </div>;
      })}
    </div>
  </section>;
}
