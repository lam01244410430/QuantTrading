"use client";

import { isTrendStrategy, TREND_STRATEGIES, trendDefaults } from "@/lib/trend-strategies";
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
import type {
  BacktestDetail, BacktestRun, BotMonitor, CompositeSignalSpec, PaperBot, PaperBotEvent, PaperBotStrategy,
} from "@/lib/types";
import { tStatus } from "@/lib/i18n/translate";
import { useI18n } from "@/components/locale-provider";

// A long grid is shown as its range and size so the option fits the picker.
const gridLabel = (values: number[]) => values.length > 4
  ? `${Math.min(...values)}–${Math.max(...values)} (${values.length})` : values.join("/");
const formatRatio = (value: string | null) => value === null ? "—" : Number(value).toFixed(2);
const SYMBOLS = ["BTCUSDT", "ETHUSDT", "BNBUSDT", "SOLUSDT", "XRPUSDT", "DOGEUSDT", "ADAUSDT", "TRXUSDT", "LINKUSDT", "AVAXUSDT"];
export function BotsPanel({ pollMs }: { pollMs: number }) {
  const [bots, setBots] = React.useState<PaperBot[]>([]);
  const [events, setEvents] = React.useState<PaperBotEvent[]>([]);
  const [monitors, setMonitors] = React.useState<Record<string, BotMonitor>>({});
  const [monitorLoading, setMonitorLoading] = React.useState<Record<string, boolean>>({});
  const [monitorErrors, setMonitorErrors] = React.useState<Record<string, string>>({});
  const [selected, setSelected] = React.useState<string | null>(null);
  const [name, setName] = React.useState("");
  const [symbol, setSymbol] = React.useState(SYMBOLS[0]);
  const [interval, setInterval] = React.useState("15m");
  const [strategy, setStrategy] = React.useState<PaperBotStrategy>("sma_cross");
  const [fast, setFast] = React.useState("7");
  const [slow, setSlow] = React.useState("25");
  const [period, setPeriod] = React.useState("14");
  const [oversold, setOversold] = React.useState("30");
  const [overbought, setOverbought] = React.useState("70");
  const [maPeriod, setMaPeriod] = React.useState("25");
  const [entryPct, setEntryPct] = React.useState("5");
  const [exitPct, setExitPct] = React.useState("0");
  const [stopPct, setStopPct] = React.useState("10");
  const [trend, setTrend] = React.useState<Record<string, string>>({});
  const trendValue = (name: string) => trend[name] ?? String(
    isTrendStrategy(strategy) ? trendDefaults(strategy)[name] : "",
  );
  const [desk, setDesk] = React.useState<Record<keyof typeof CONSENSUS_DEFAULTS, string>>(
    { tier1_pct: "5", tier2_pct: "8", tier3_pct: "40", stop_loss_pct: "20", btc_drop_bps: "250" },
  );
  const [notional, setNotional] = React.useState("100");
  const [riskPct, setRiskPct] = React.useState("");
  const [venue, setVenue] = React.useState("paper");
  const [botPassword, setBotPassword] = React.useState("");
  const [startResearchRuns, setStartResearchRuns] = React.useState<Record<string, string>>({});
  const [runs, setRuns] = React.useState<BacktestRun[]>([]);
  // The walk-forward run chosen in the form, with the parameters and sizing it stands for.
  const [research, setResearch] = React.useState<{
    id: string;
    params: Record<string, number>;
    riskPct: string;
    signalSpec?: CompositeSignalSpec;
  } | null>(null);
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

  const loadRuns = React.useCallback(async () => {
    const response = await fetch("/api/runs?limit=100", { cache: "no-store" });
    const data = await response.json().catch(() => ({})) as { runs?: BacktestRun[] };
    if (response.ok) setRuns(data.runs ?? []);
  }, []);
  React.useEffect(() => { void loadRuns(); }, [loadRuns]);

  async function loadMonitor(id: string) {
    setMonitorLoading((current) => ({ ...current, [id]: true }));
    setMonitorErrors((current) => ({ ...current, [id]: "" }));
    try {
      const response = await fetch(`/api/paper/bots/${id}/monitor`, { cache: "no-store" });
      const data = await response.json().catch(() => ({})) as { monitor?: BotMonitor };
      if (!response.ok || !data.monitor) {
        setMonitorErrors((current) => ({ ...current, [id]: t("bots.monitor.error") }));
        return;
      }
      setMonitors((current) => ({ ...current, [id]: data.monitor! }));
    } catch {
      setMonitorErrors((current) => ({ ...current, [id]: t("bots.monitor.error") }));
    } finally {
      setMonitorLoading((current) => ({ ...current, [id]: false }));
    }
  }

  async function pickResearch(id: string) {
    setError("");
    if (!id) { setResearch(null); return; }
    // The form cannot be submitted with the old parameters while the run loads.
    setBusy(true);
    let response: Response | null = null;
    let data: { run?: BacktestDetail } = {};
    try {
      response = await fetch(`/api/runs/${id}`, { cache: "no-store" });
      data = await response.json().catch(() => ({})) as { run?: BacktestDetail };
    } catch { /* reported below */ } finally { setBusy(false); }
    const chosen = data.run?.result?.walk_forward?.folds.at(-1)?.params;
    if (!response?.ok || !chosen) { setError(t("research.err.notFound")); void loadRuns(); return; }
    if (strategy === "composite") {
      const composite = data.run?.request.composite;
      const weights = data.run?.result?.composite?.weights;
      const zscore = chosen.zscore_bars;
      if (!composite || !weights?.length || typeof zscore !== "number") {
        setError(t("research.err.notFound")); void loadRuns(); return;
      }
      setResearch({
        id,
        params: {},
        riskPct: "",
        signalSpec: {
          components: composite.score.components,
          weights,
          zscore_bars: zscore,
          entry: composite.entry,
          exit: composite.exit,
        },
      });
      return;
    }
    const text = (key: string) => String(chosen[key]);
    if (strategy === "sma_cross") { setFast(text("fast")); setSlow(text("slow")); }
    else if (strategy === "ma_deviation") { setMaPeriod(text("period")); setEntryPct(text("entry_pct")); setExitPct(text("exit_pct")); setStopPct(text("stop_pct")); }
    else if (isTrendStrategy(strategy)) setTrend(Object.fromEntries(Object.keys(chosen).map((key) => [key, text(key)])));
    else { setPeriod(text("period")); setOversold(text("oversold")); setOverbought(text("overbought")); }
    const sizing = data.run?.request.risk_pct ?? "";
    setRiskPct(sizing);
    setResearch({ id, params: chosen, riskPct: sizing });
  }

  async function action(url: string, method: string, body?: unknown) {
    setBusy(true); setError("");
    if (body && typeof body === "object" && "password" in body) setBotPassword("");
    try {
      const response = await fetch(url, { method, headers: body ? { "Content-Type": "application/json" } : undefined, body: body ? JSON.stringify(body) : undefined });
      const data = await response.json().catch(() => ({})) as { error?: string };
      if (!response.ok) { setError(paperOrderError(response.status, data.error, t)); return; }
      await refresh();
    } catch { setError(t("bots.err.network")); } finally { setBusy(false); }
  }
  const params = strategy === "composite" ? undefined
    : strategy === "sma_cross"
    ? { fast: Number(fast), slow: Number(slow) }
    : strategy === "consensus"
    ? Object.fromEntries(Object.entries(desk).map(([key, value]) => [key, Number(value)]))
    : strategy === "ma_deviation"
    ? { period: Number(maPeriod), entry_pct: Number(entryPct), exit_pct: Number(exitPct), stop_pct: Number(stopPct) }
    : isTrendStrategy(strategy)
    ? Object.fromEntries(TREND_STRATEGIES[strategy].map((field) => [field.name, Number(trendValue(field.name))]))
    : { period: Number(period), oversold: Number(oversold), overbought: Number(overbought) };
  const compositeBot = strategy === "composite";
  const createVenue = compositeBot ? "paper" : venue;
  const realMoney = createVenue === "live";
  const entry = realMoney ? String(LIVE_BOT_ENTRY_NOTIONAL_USDT) : notional;
  const candidates = strategy === "consensus" ? [] : runs.filter((run) => run.status === "succeeded" && run.request.walk_forward
    && run.request.symbol === symbol && run.request.interval === interval
    && (compositeBot
      ? Boolean(run.request.composite) && !run.request.rotation && !run.request.logistic && !run.request.portfolio
      : run.request.strategy === strategy)
    && (!realMoney || !run.request.risk_pct));
  const picked = research && candidates.some((run) => run.id === research.id) ? research : null;
  const linked = picked !== null && (compositeBot
    ? picked.signalSpec !== undefined
    : Number(picked.riskPct || 0) === Number(realMoney ? 0 : riskPct.trim() || 0)
      && Object.keys(params ?? {}).length === Object.keys(picked.params).length
      && Object.entries(params ?? {}).every(([key, value]) => picked.params[key] === value));
  const requiresResearch = compositeBot || createVenue === "exchange" || createVenue === "live";
  const missingResearch = requiresResearch && !linked;
  const createValidation = validatePaperBot({
    name, symbol, interval, strategy, ...(params ? { params } : {}),
    order_notional_usdt: entry, venue: createVenue,
    ...(riskPct.trim() && strategy !== "consensus" && !compositeBot && !realMoney ? { risk_pct: riskPct.trim() } : {}),
    ...(linked ? { research_run_id: picked.id } : {}),
    ...(realMoney && botPassword ? { password: botPassword } : {}),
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
        <select className="h-9 w-full rounded border bg-surface px-2 text-sm text-foreground" value={symbol} onChange={(e) => { setSymbol(e.target.value); setResearch(null); }}>
          {SYMBOLS.map((value) => <option key={value}>{value}</option>)}
        </select>
      </label>
      <label className="space-y-1 text-xs text-text-muted">{t("common.interval")}
        <select className="h-9 w-full rounded border bg-surface px-2 text-sm text-foreground" value={interval} onChange={(e) => { setInterval(e.target.value); setResearch(null); }}>
          {["1m", "15m", "1h", "4h", "1d"].map((value) => <option key={value}>{value}</option>)}
        </select>
      </label>
      <label className="space-y-1 text-xs text-text-muted">{t("common.strategy")}
        <select className="h-9 w-full rounded border bg-surface px-2 text-sm text-foreground" value={strategy} onChange={(e) => {
          const selectedStrategy = e.target.value as PaperBotStrategy;
          setStrategy(selectedStrategy); setTrend({}); setResearch(null);
          if (selectedStrategy === "composite") setVenue("paper");
        }}>
          <option value="sma_cross">{t("strategy.sma_cross")}</option><option value="rsi_reversion">{t("strategy.rsi_reversion")}</option><option value="ma_deviation">{t("strategy.ma_deviation")}</option><option value="breakout">{t("strategy.breakout")}</option><option value="momentum">{t("strategy.momentum")}</option><option value="consensus">{t("strategy.consensus")}</option>
          <option value="composite">{t("strategy.composite")}</option>
        </select>
      </label>
      {strategy === "composite" ? null : strategy === "sma_cross" ? <>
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
      </> : isTrendStrategy(strategy) ? <>
        {TREND_STRATEGIES[strategy].map((field) =>
          <label key={field.name} className="space-y-1 text-xs text-text-muted">{t(field.label)}
            <Input inputMode="numeric" value={trendValue(field.name)} onChange={(e) => setTrend({ ...trend, [field.name]: e.target.value })} />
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
      <label className="space-y-1 text-xs text-text-muted">{t(realMoney || strategy === "consensus" ? "bots.maxEntry" : "bots.orderSize")}
        <Input inputMode="decimal" value={entry} disabled={realMoney} onChange={(e) => setNotional(e.target.value)} />
        <span className="block text-[10px] text-text-muted">{t("bots.minimum")}</span>
      </label>
      {strategy === "consensus" || compositeBot || realMoney ? null : <label className="space-y-1 text-xs text-text-muted">{t("sizing.riskPct")}
        <Input inputMode="decimal" value={riskPct} onChange={(e) => setRiskPct(e.target.value)} placeholder={t("sizing.off")} data-testid="bot-risk-pct" />
        {riskPct.trim() && !validRiskPct(riskPct.trim())
          ? <span className="block text-[10px] text-[var(--negative)]" role="alert">{t("srv.riskRange")}</span>
          : <span className="block text-[10px] text-text-muted">{t("sizing.hint")}</span>}
      </label>}
      {strategy === "consensus" ? null : <label className="space-y-1 text-xs text-text-muted md:col-span-2">{t("research.label")}
        <select className="h-9 w-full rounded border bg-surface px-2 text-sm text-foreground" value={picked?.id ?? ""} disabled={busy} onChange={(e) => void pickResearch(e.target.value)} data-testid="bot-research-run">
          <option value="">{t("research.none")}</option>
          {candidates.map((run) => <option key={run.id} value={run.id}>
            {formatDateTime(run.created_at, locale)} · {Object.entries(run.request.walk_forward?.grid ?? {}).map(([key, values]) => `${key} ${gridLabel(values)}`).join(" · ")}
          </option>)}
        </select>
        {picked
          ? <span className={`block text-[10px] ${linked ? "text-text-muted" : "text-[var(--warning)]"}`} role={linked ? undefined : "alert"} data-testid="bot-research-note">{t(linked ? "research.linked" : "research.changed")}</span>
          : <span className="block text-[10px] text-text-muted">{t(compositeBot
            ? candidates.length ? "research.compositeHint" : "research.compositeEmpty"
            : candidates.length ? "research.hint" : "research.empty")}</span>}
        {compositeBot && picked?.signalSpec && <div className="space-y-1 rounded border p-2 text-[10px]" data-testid="bot-composite-signal-spec">
          <p className="font-medium text-foreground">{t("bots.compositeFrozen")}</p>
          <p>{t("bots.compositeComponents")}: {picked.signalSpec.components.map((component) =>
            `${component.feature}/${component.period}/${component.direction}`).join(" · ")}</p>
          <p>{t("bots.compositeWeights")}: {picked.signalSpec.weights.join(" / ")}</p>
          <p>{t("bots.compositeZscore")}: {picked.signalSpec.zscore_bars}</p>
          <p>{t("bots.compositeThresholds")}: {picked.signalSpec.entry} / {picked.signalSpec.exit}</p>
        </div>}
      </label>}
      <label className="space-y-1 text-xs text-text-muted">{t("bots.venue")}
        <select className="h-9 w-full rounded border bg-surface px-2 text-sm text-foreground" value={createVenue} disabled={compositeBot} onChange={(e) => setVenue(e.target.value)}>
        <option value="paper">{t("bots.venuePaper")}</option>
        {!compositeBot && <><option value="exchange">{t("bots.venueExchange")}</option>
        <option value="live">{t("bots.venueLive")}</option></>}
        </select>
        {realMoney && <span className="block text-[10px] text-negative">{t("bots.liveWarning", { entry: LIVE_BOT_ENTRY_NOTIONAL_USDT, total: LIVE_BOT_CAPITAL_USDT })}</span>}
        {missingResearch && <span className="block text-[10px] text-[var(--warning)]" role="alert">
          {t(strategy === "consensus" ? "bots.researchConsensus" : compositeBot ? "bots.compositeResearchRequired" : "bots.researchRequired")}
        </span>}
      </label>
      {realMoney && <label className="space-y-1 text-xs text-text-muted">{t("bots.livePassword")}
        <Input type="password" autoComplete="current-password" value={botPassword} required maxLength={1024}
          onChange={(event) => setBotPassword(event.target.value)} />
      </label>}
      <Button type="submit" disabled={busy || !createValidation.valid || missingResearch}>{t("bots.create")}</Button>
    </form>
    {error && <p role="alert" className="text-sm text-negative">{error}</p>}
    <div className="space-y-2">
      {bots.map((bot) => {
        const paramsSummary = bot.strategy === "composite"
          ? bot.signal_spec
            ? `${bot.signal_spec.components.map((component) => `${component.feature}/${component.period}`).join(" ")} · ${bot.signal_spec.weights.join("/")} · Z${bot.signal_spec.zscore_bars} · ${bot.signal_spec.entry}/${bot.signal_spec.exit}`
            : "Composite"
          : bot.strategy === "sma_cross"
          ? `SMA ${bot.params.fast}/${bot.params.slow}`
          : bot.strategy === "consensus"
          ? `${bot.params.tier1_pct}/${bot.params.tier2_pct}/${bot.params.tier3_pct}% · −${bot.params.stop_loss_pct}% · BTC −${bot.params.btc_drop_bps / 100}%`
          : bot.strategy === "ma_deviation"
          ? `MA ${bot.params.period} · −${bot.params.entry_pct}% / −${bot.params.exit_pct}% / −${bot.params.stop_pct}%`
          : bot.strategy === "breakout"
          ? `${bot.params.period}/${bot.params.exit_period}`
          : bot.strategy === "momentum"
          ? `${bot.params.period} · +${bot.params.entry_pct}% / −${bot.params.exit_pct}%`
          : `RSI ${bot.params.period} · ${bot.params.oversold}/${bot.params.overbought}`;
        const baseAsset = bot.symbol.replace(/USDT$/, "");
        const needsResearch = (bot.venue === "exchange" || bot.venue === "live") && !bot.research?.approved;
        const startResearchRunId = startResearchRuns[bot.id] ?? "";
        const startResearchCandidates = runs.filter((run) => run.status === "succeeded" && run.request.walk_forward
          && run.request.symbol === bot.symbol && run.request.interval === bot.interval
          && run.request.strategy === bot.strategy
          && (bot.venue !== "live" || !run.request.risk_pct));
        const startBody = {
          ...(bot.venue === "live" ? { password: botPassword } : {}),
          ...(needsResearch && startResearchRunId ? { research_run_id: startResearchRunId } : {}),
        };
        const monitor = monitors[bot.id];
        const monitorBadge = monitor?.status === "ok" ? "positive"
          : monitor?.status === "decay" ? "warning" : "default";
        return <div key={bot.id} className="rounded border p-3">
        <button type="button" className="flex w-full items-center justify-between text-left" onClick={() => setSelected(selected === bot.id ? null : bot.id)}>
          <span><b>{bot.name}</b>{bot.venue === "exchange" && <Badge className="ml-2">{t("bots.sandboxBadge")}</Badge>}{bot.venue === "live" && <Badge className="ml-2" variant="negative">{t("bots.liveBadge")}</Badge>} · {bot.symbol} · {bot.interval} · {paramsSummary}{bot.risk_pct ? ` · ${t("sizing.badge", { pct: bot.risk_pct })}` : ""}
            <Badge className="ml-2" variant={bot.research?.verdict === "good" ? "positive" : bot.research?.verdict === "bad" ? "negative" : "warning"} data-testid="bot-research-badge">{t(`research.badge.${bot.research?.verdict ?? "none"}`)}</Badge></span>
            {bot.research && <Badge className="ml-2" variant={bot.research.approved ? "positive" : "warning"} data-testid="bot-research-approval">
              {bot.research.approved ? t("research.approval.approved") : t("research.approval.rejected", {
                reason: paperOrderError(409, bot.research.approval_reason ?? "research_not_approved", t),
              })}
            </Badge>}
          <span><Badge variant={bot.status === "running" ? "positive" : "default"}>{tStatus(t, bot.status)}</Badge> <span className="ml-2 font-mono">{t("bots.summary", { qty: formatQty(bot.position_qty), asset: baseAsset, count: bot.orders_count })}</span></span>
        </button>
        <div className="mt-2 flex flex-wrap items-end gap-2">
          {bot.status !== "running" && needsResearch && <label className="space-y-1 text-xs text-text-muted">
            {t("research.relinkRun")}
            <select className="h-9 w-full rounded border bg-surface px-2 text-sm text-foreground"
              value={startResearchRunId}
              onChange={(event) => setStartResearchRuns((current) => ({ ...current, [bot.id]: event.target.value }))}
              data-testid="bot-research-relink">
              <option value="">{t("research.none")}</option>
              {startResearchCandidates.map((run) => <option key={run.id} value={run.id}>
                {formatDateTime(run.created_at, locale)} · {Object.entries(run.request.walk_forward?.grid ?? {}).map(([key, values]) => `${key} ${gridLabel(values)}`).join(" · ")}
              </option>)}
            </select>
            <span className="block text-[10px] text-text-muted">{t("research.relinkHint")}</span>
          </label>}
          {bot.venue === "live" && bot.status !== "running" && <label className="space-y-1 text-xs text-text-muted">{t("bots.startPassword")}
            <Input type="password" autoComplete="current-password" value={botPassword} required maxLength={1024}
              onChange={(event) => setBotPassword(event.target.value)} />
          </label>}
          {bot.status === "running" ? <Button size="sm" variant="outline" disabled={busy} onClick={() => void action(`/api/paper/bots/${bot.id}/stop`, "POST")}>{t("bots.stop")}</Button> : <Button size="sm" variant="outline" disabled={busy || (bot.venue === "live" && !botPassword) || (needsResearch && !startResearchRunId)} onClick={() => void action(`/api/paper/bots/${bot.id}/start`, "POST", Object.keys(startBody).length ? startBody : undefined)}>{t("bots.start")}</Button>}
          <Button size="sm" variant="outline" disabled={busy || bot.status === "running"} onClick={() => void action(`/api/paper/bots/${bot.id}`, "DELETE")}>{t("common.delete")}</Button>
          <Button size="sm" variant="outline" disabled={monitorLoading[bot.id]} onClick={() => void loadMonitor(bot.id)} data-testid="bot-monitor-load">
            {monitorLoading[bot.id] ? t("bots.monitor.loading") : t("bots.monitor.button")}
          </Button>
        </div>
        {monitorErrors[bot.id] && <p className="mt-2 text-xs text-negative" role="alert">{monitorErrors[bot.id]}</p>}
        {monitor && <div className="mt-2 max-w-full rounded border p-2 text-xs" data-testid="bot-monitor">
          <div className="flex flex-wrap items-center gap-2">
            <Badge variant={monitorBadge} data-testid="bot-monitor-status">{t(`bots.monitor.status.${monitor.status}`)}</Badge>
            {monitor.reasons.map((reason) => <Badge key={reason} variant="warning">{t(`bots.monitor.reason.${reason}`)}</Badge>)}
            {monitor.gap !== null && <Badge variant={monitor.gap ? "warning" : "default"}>
              {t(monitor.gap ? "bots.monitor.gap" : "bots.monitor.noGap")}
            </Badge>}
          </div>
          <div className="mt-2 grid grid-cols-2 gap-x-3 gap-y-1 sm:grid-cols-3 xl:grid-cols-4">
            <p className="min-w-0 break-words">{t("bots.monitor.liveStart")}: <span className="font-mono">{formatDateTime(monitor.live_start === null ? null : monitor.live_start * 1000, locale)}</span></p>
            <p>{t("bots.monitor.liveBars")}: <span className="font-mono">{monitor.live_bars ?? "—"}</span></p>
            <p>{t("bots.monitor.liveReturn")}: <span className="font-mono">{monitor.live_return_pct ?? "—"}</span></p>
            <p>{t("bots.monitor.liveFills")}: <span className="font-mono">{monitor.live_fills ?? "—"}</span></p>
            <p>{t("bots.monitor.liveSharpe")}: <span className="font-mono">{monitor.live_sharpe ?? "—"}</span></p>
            <p>{t("bots.monitor.researchSharpe")}: <span className="font-mono">{monitor.research_sharpe ?? "—"}</span></p>
            <p>{t("bots.monitor.sharpeZ")}: <span className="font-mono">{monitor.sharpe_z ?? "—"}</span></p>
            <p>{t("bots.monitor.liveIc")}: <span className="font-mono">{monitor.live_ic ?? "—"}</span></p>
            <p>{t("bots.monitor.researchIc")}: <span className="font-mono">{monitor.research_ic ?? "—"}</span></p>
            <p>{t("bots.monitor.icZ")}: <span className="font-mono">{monitor.ic_z ?? "—"}</span></p>
            <p>{t("bots.monitor.icPairs")}: <span className="font-mono">{monitor.ic_pairs ?? "—"}</span></p>
            <p>{t("bots.monitor.icHorizon")}: <span className="font-mono">{monitor.ic_horizon ?? "—"}</span></p>
            <p>{t("bots.monitor.matched")}: <span className="font-mono">{monitor.decisions_matched ?? "—"}</span></p>
            <p>{t("bots.monitor.missed")}: <span className="font-mono">{monitor.decisions_missed ?? "—"}</span></p>
            <p>{t("bots.monitor.extra")}: <span className="font-mono">{monitor.decisions_extra ?? "—"}</span></p>
            {monitor.hedge_actions !== null && <p>{t("bots.monitor.hedgeActions")}: <span className="font-mono">{monitor.hedge_actions}</span></p>}
            <p>{t("bots.monitor.riskExits")}: <span className="font-mono">{monitor.risk_exits ?? "—"}</span></p>
          </div>
          {monitor.differences.length > 0 && <div className="mt-2">
            <p className="font-medium">{t("bots.monitor.differences")}</p>
            {monitor.differences.map((difference, index) => <p key={`${difference.time}-${index}`} className="flex flex-wrap items-center gap-1 break-words text-text-muted">
              {formatDateTime(difference.time * 1000, locale)}
              {difference.symbol && <Badge>{difference.symbol}</Badge>}
              {difference.leg === "hedge" && <Badge>{t("bots.monitor.hedge")}</Badge>}
              · {t("bots.monitor.expected")}: {difference.expected ?? "—"} · {t("bots.monitor.actual")}: {difference.actual ?? "—"}
            </p>)}
          </div>}
        </div>}
        {bot.research?.verdict === "good" ? null : <p className="mt-2 text-xs text-[var(--warning)]" role="note" data-testid="bot-research-warning">{t(`research.warn.${bot.research?.verdict ?? "none"}`)}</p>}
        {selected === bot.id && <div className="mt-3 border-t pt-2 text-xs">
          {bot.research && <p className="mb-1 text-text-muted" data-testid="bot-research-detail">{t("research.detail", { sharpe: formatRatio(bot.research.out_of_sample_sharpe), efficiency: formatRatio(bot.research.efficiency), profitable: bot.research.profitable_folds, folds: bot.research.folds })}</p>}
          {events.map((event) => <p key={event.id}>{formatDateTime(event.created_at, locale)} · <b className={event.action === "BUY" ? "text-[var(--positive)]" : event.action === "SELL" ? "text-[var(--negative)]" : "text-[var(--bar-muted)]"}>{event.action}</b>{event.action !== "REJECTED" ? (event.detail === "exchange" ? ` · ${t("bots.exchangeOrder")}` : event.detail === "stop_loss" || event.detail === "btc_guard" ? ` · ${t(`bots.event.${event.detail}`)}` : "") : event.detail ? ` · ${paperOrderError(event.detail === "price_unavailable" ? 503 : event.detail === "min_notional" ? 422 : 409, event.detail, t)}` : ""}</p>)}
          {!events.length && <p className="text-text-muted">{t("bots.noEvents")}</p>}
        </div>}
        </div>;
      })}
    </div>
  </section>;
}
