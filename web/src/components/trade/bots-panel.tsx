"use client";

import { useAccountEvents } from "@/lib/account-events";
import * as React from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { formatDateTime, formatQty } from "@/lib/format";
import { CONSENSUS_DEFAULTS } from "@/lib/consensus";
import { validRiskPct } from "@/lib/contract";
import { LIVE_BOT_CAPITAL_USDT, LIVE_BOT_ENTRY_NOTIONAL_USDT, validatePaperBot } from "@/lib/paper-bot-contract";
import { paperOrderError } from "@/lib/paper-order-errors";
import type { PaperBot, PaperBotEvent } from "@/lib/types";
import { tStatus } from "@/lib/i18n/translate";
import { useI18n } from "@/components/locale-provider";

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
  const [maPeriod, setMaPeriod] = React.useState("25");
  const [entryPct, setEntryPct] = React.useState("5");
  const [exitPct, setExitPct] = React.useState("0");
  const [stopPct, setStopPct] = React.useState("10");
  const [desk, setDesk] = React.useState<Record<keyof typeof CONSENSUS_DEFAULTS, string>>(
    { tier1_pct: "5", tier2_pct: "8", tier3_pct: "40", stop_loss_pct: "20", btc_drop_bps: "250" },
  );
  const [notional, setNotional] = React.useState("100");
  const [riskPct, setRiskPct] = React.useState("");
  const [venue, setVenue] = React.useState("paper");
  const [error, setError] = React.useState("");
  const [busy, setBusy] = React.useState(false);
  const { t, locale } = useI18n();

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
      if (!response.ok) { setError(paperOrderError(response.status, data.error, t)); return; }
      await refresh();
    } catch { setError(t("bots.err.network")); } finally { setBusy(false); }
  }
  const params = strategy === "sma_cross"
    ? { fast: Number(fast), slow: Number(slow) }
    : strategy === "consensus"
    ? Object.fromEntries(Object.entries(desk).map(([key, value]) => [key, Number(value)]))
    : strategy === "ma_deviation"
    ? { period: Number(maPeriod), entry_pct: Number(entryPct), exit_pct: Number(exitPct), stop_pct: Number(stopPct) }
    : { period: Number(period), oversold: Number(oversold), overbought: Number(overbought) };
  const realMoney = venue === "live" && strategy === "consensus";
  const entry = realMoney ? String(LIVE_BOT_ENTRY_NOTIONAL_USDT) : notional;
  const createValidation = validatePaperBot({
    name, symbol, interval, strategy, params, order_notional_usdt: entry, venue: realMoney ? "live" : venue === "live" ? "paper" : venue,
    ...(riskPct.trim() && strategy !== "consensus" ? { risk_pct: riskPct.trim() } : {}),
  });
  return <section className="space-y-4 p-4">
    <p className="text-xs text-text-muted">{t("bots.intro")}</p>
    <form className="grid gap-2 md:grid-cols-4" onSubmit={(event) => {
      event.preventDefault();
      if (!createValidation.valid) return;
      void action("/api/paper/bots", "POST", createValidation.request);
    }}>
      <label className="space-y-1 text-xs text-text-muted">{t("bots.name")}
        <Input placeholder={t("bots.namePlaceholder")} value={name} onChange={(e) => setName(e.target.value)} required />
      </label>
      <label className="space-y-1 text-xs text-text-muted">{t("markets.pair")}
        <select className="h-9 w-full rounded border bg-surface px-2 text-sm text-foreground" value={symbol} onChange={(e) => setSymbol(e.target.value)}>
          {SYMBOLS.map((value) => <option key={value}>{value}</option>)}
        </select>
      </label>
      <label className="space-y-1 text-xs text-text-muted">{t("common.interval")}
        <select className="h-9 w-full rounded border bg-surface px-2 text-sm text-foreground" value={interval} onChange={(e) => setInterval(e.target.value)}>
          {["15m", "1h", "4h", "1d"].map((value) => <option key={value}>{value}</option>)}
        </select>
      </label>
      <label className="space-y-1 text-xs text-text-muted">{t("common.strategy")}
        <select className="h-9 w-full rounded border bg-surface px-2 text-sm text-foreground" value={strategy} onChange={(e) => setStrategy(e.target.value)}>
          <option value="sma_cross">{t("strategy.sma_cross")}</option><option value="rsi_reversion">{t("strategy.rsi_reversion")}</option><option value="ma_deviation">{t("strategy.ma_deviation")}</option><option value="consensus">{t("strategy.consensus")}</option>
        </select>
      </label>
      {strategy === "sma_cross" ? <>
        <label className="space-y-1 text-xs text-text-muted">{t("common.fastSma")}
          <Input inputMode="numeric" value={fast} onChange={(e) => setFast(e.target.value)} />
        </label>
        <label className="space-y-1 text-xs text-text-muted">{t("common.slowSma")}
          <Input inputMode="numeric" value={slow} onChange={(e) => setSlow(e.target.value)} />
        </label>
      </> : strategy === "consensus" ? <>
        {([["consensus.tier1", "tier1_pct"], ["consensus.tier2", "tier2_pct"], ["consensus.tier3", "tier3_pct"],
          ["consensus.stop", "stop_loss_pct"], ["consensus.btcDrop", "btc_drop_bps"]] as const).map(([label, key]) =>
          <label key={key} className="flex flex-col justify-between gap-1 text-xs text-text-muted">{t(label)}
            <Input inputMode="numeric" value={desk[key]} onChange={(e) => setDesk({ ...desk, [key]: e.target.value })} />
          </label>)}
      </> : strategy === "ma_deviation" ? <>
        {([["common.maPeriod", maPeriod, setMaPeriod], ["common.entryPct", entryPct, setEntryPct],
          ["common.exitPct", exitPct, setExitPct], ["common.stopPct", stopPct, setStopPct]] as const).map(([key, value, set]) =>
          <label key={key} className="space-y-1 text-xs text-text-muted">{t(key)}
            <Input inputMode="numeric" value={value} onChange={(e) => set(e.target.value)} />
          </label>)}
      </> : <>
        <label className="space-y-1 text-xs text-text-muted">{t("common.period")}
          <Input inputMode="numeric" value={period} onChange={(e) => setPeriod(e.target.value)} />
        </label>
        <label className="space-y-1 text-xs text-text-muted">{t("common.oversold")}
          <Input inputMode="numeric" value={oversold} onChange={(e) => setOversold(e.target.value)} />
        </label>
        <label className="space-y-1 text-xs text-text-muted">{t("common.overbought")}
          <Input inputMode="numeric" value={overbought} onChange={(e) => setOverbought(e.target.value)} />
        </label>
      </>}
      <label className="space-y-1 text-xs text-text-muted">{t(strategy === "consensus" ? "bots.maxEntry" : "bots.orderSize")}
        <Input inputMode="decimal" value={entry} disabled={realMoney} onChange={(e) => setNotional(e.target.value)} />
        <span className="block text-[10px] text-text-muted">{t("bots.minimum")}</span>
      </label>
      {strategy === "consensus" ? null : <label className="space-y-1 text-xs text-text-muted">{t("sizing.riskPct")}
        <Input inputMode="decimal" value={riskPct} onChange={(e) => setRiskPct(e.target.value)} placeholder={t("sizing.off")} data-testid="bot-risk-pct" />
        {riskPct.trim() && !validRiskPct(riskPct.trim())
          ? <span className="block text-[10px] text-[var(--negative)]" role="alert">{t("srv.riskRange")}</span>
          : <span className="block text-[10px] text-text-muted">{t("sizing.hint")}</span>}
      </label>}
      <label className="space-y-1 text-xs text-text-muted">{t("bots.venue")}
        <select className="h-9 w-full rounded border bg-surface px-2 text-sm text-foreground" value={venue} onChange={(e) => setVenue(e.target.value)}>
          <option value="paper">{t("bots.venuePaper")}</option><option value="exchange">{t("bots.venueExchange")}</option>
          {strategy === "consensus" && <option value="live">{t("bots.venueLive")}</option>}
        </select>
        {realMoney && <span className="block text-[10px] text-negative">{t("bots.liveWarning", { entry: LIVE_BOT_ENTRY_NOTIONAL_USDT, total: LIVE_BOT_CAPITAL_USDT })}</span>}
      </label>
      <Button type="submit" disabled={busy || !createValidation.valid}>{t("bots.create")}</Button>
    </form>
    {error && <p role="alert" className="text-sm text-negative">{error}</p>}
    <div className="space-y-2">
      {bots.map((bot) => {
        const paramsSummary = bot.strategy === "sma_cross"
          ? `SMA ${bot.params.fast}/${bot.params.slow}`
          : bot.strategy === "consensus"
          ? `${bot.params.tier1_pct}/${bot.params.tier2_pct}/${bot.params.tier3_pct}% · −${bot.params.stop_loss_pct}% · BTC −${bot.params.btc_drop_bps / 100}%`
          : bot.strategy === "ma_deviation"
          ? `MA ${bot.params.period} · −${bot.params.entry_pct}% / −${bot.params.exit_pct}% / −${bot.params.stop_pct}%`
          : `RSI ${bot.params.period} · ${bot.params.oversold}/${bot.params.overbought}`;
        const baseAsset = bot.symbol.replace(/USDT$/, "");
        return <div key={bot.id} className="rounded border p-3">
        <button type="button" className="flex w-full items-center justify-between text-left" onClick={() => setSelected(selected === bot.id ? null : bot.id)}>
          <span><b>{bot.name}</b>{bot.venue === "exchange" && <Badge className="ml-2">{t("bots.sandboxBadge")}</Badge>}{bot.venue === "live" && <Badge className="ml-2" variant="negative">{t("bots.liveBadge")}</Badge>} · {bot.symbol} · {bot.interval} · {paramsSummary}{bot.risk_pct ? ` · ${t("sizing.badge", { pct: bot.risk_pct })}` : ""}</span>
          <span><Badge variant={bot.status === "running" ? "positive" : "default"}>{tStatus(t, bot.status)}</Badge> <span className="ml-2 font-mono">{t("bots.summary", { qty: formatQty(bot.position_qty), asset: baseAsset, count: bot.orders_count })}</span></span>
        </button>
        <div className="mt-2 flex gap-2">
          {bot.status === "running" ? <Button size="sm" variant="outline" disabled={busy} onClick={() => void action(`/api/paper/bots/${bot.id}/stop`, "POST")}>{t("bots.stop")}</Button> : <Button size="sm" variant="outline" disabled={busy} onClick={() => void action(`/api/paper/bots/${bot.id}/start`, "POST")}>{t("bots.start")}</Button>}
          <Button size="sm" variant="outline" disabled={busy || bot.status === "running"} onClick={() => void action(`/api/paper/bots/${bot.id}`, "DELETE")}>{t("common.delete")}</Button>
        </div>
        {selected === bot.id && <div className="mt-3 border-t pt-2 text-xs">
          {events.map((event) => <p key={event.id}>{formatDateTime(event.created_at, locale)} · <b className={event.action === "BUY" ? "text-[var(--positive)]" : event.action === "SELL" ? "text-[var(--negative)]" : "text-[var(--bar-muted)]"}>{event.action}</b>{event.action !== "REJECTED" ? (event.detail === "exchange" ? ` · ${t("bots.exchangeOrder")}` : event.detail === "stop_loss" || event.detail === "btc_guard" ? ` · ${t(`bots.event.${event.detail}`)}` : "") : event.detail ? ` · ${paperOrderError(event.detail === "price_unavailable" ? 503 : event.detail === "min_notional" ? 422 : 409, event.detail, t)}` : ""}</p>)}
          {!events.length && <p className="text-text-muted">{t("bots.noEvents")}</p>}
        </div>}
        </div>;
      })}
    </div>
  </section>;
}
