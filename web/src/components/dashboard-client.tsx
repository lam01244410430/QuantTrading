"use client";

import * as React from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  Activity,
  Clock,
  LogOut,
  Play,
  RefreshCw,
  RotateCcw,
  ShieldCheck,
} from "lucide-react";
import type {
  AuthUser,
  BacktestRequest,
  BacktestDetail,
  BacktestStrategy,
  BacktestStrategyOption,
  BacktestRun,
  Candle,
  ContractIssue,
  ExecutionCosts,
  Interval,
  RunStatus,
} from "@/lib/types";
import {
  CONTRACT_VERSION,
  DEFAULT_BACKTEST_REQUEST,
  formatDrawdownPercent,
  validateBacktestRequest,
} from "@/lib/contract";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { TradingCharts } from "@/components/trading-charts";
import { isTrendStrategy, TREND_STRATEGIES, trendDefaults } from "@/lib/trend-strategies";
import {
  WalkForwardCard, WalkForwardFields, walkForwardForm, walkForwardRequest, type WalkForwardForm,
} from "@/components/walk-forward";
import { RobustnessCard } from "@/components/robustness";
import { PortfolioCard, PortfolioFields, portfolioForm, portfolioRequest } from "@/components/portfolio";
import {
  CompositeCard,
  CompositeScoreFields,
  compositeStrategyForm,
  compositeStrategyRequest,
  compositeWalkForwardForm,
} from "@/components/composite";
import {
  LogisticCard,
  LogisticFields,
  logisticStrategyForm,
  logisticStrategyRequest,
  logisticWalkForwardForm,
} from "@/components/logistic";
import {
  RotationCard,
  RotationFields,
  rotationForm,
  rotationForSymbol,
  rotationRequest,
  rotationWalkForwardForm,
} from "@/components/rotation";
import { coverageText, DateRangeFields, dateRangeForm, dateRangeRequest } from "@/components/backtest-range";
import { PaperTradingDesk } from "@/components/paper-trading-desk";
import { KnowledgePanel } from "@/components/knowledge-panel";
import { SignalResearch } from "@/components/signal-research";
import { ExchangePanel } from "@/components/exchange-panel";
import { OpsAlertsPanel } from "@/components/ops-alerts-panel";
import { StreamHealthPanel } from "@/components/stream-health-panel";
import {
  formatFee,
  formatMoney,
  formatPrice,
  formatQty,
  formatUtcSeconds,
} from "@/lib/format";
import { runCandleQuery } from "@/lib/run-candles";
import { LanguageSwitcher } from "@/components/language-switcher";
import { tStatus, type MessageKey, type Translate } from "@/lib/i18n/translate";
import { useI18n } from "@/components/locale-provider";
import { tError } from "@/lib/i18n/translate";

interface DashboardClientProps {
  user: AuthUser;
  initialRuns: BacktestRun[];
  initialDetail: BacktestDetail | null;
  initialCandles: Candle[];
  backendUnavailable?: boolean;
}

const POLL_INITIAL_DELAY_MS = 400;
const POLL_MAX_DELAY_MS = 2000;
const POLL_MAX_ATTEMPTS = 15;
const POLL_MAX_ELAPSED_MS = 20_000;

function formatSigned(value: string): string {
  if (!value) return value;
  const formatted = formatMoney(value);
  if (value.startsWith("-") || Number(value) === 0) return formatted;
  return `+${formatted}`;
}

function statusBadgeVariant(status: RunStatus): "default" | "positive" | "negative" | "warning" {
  switch (status) {
    case "succeeded":
      return "positive";
    case "failed":
      return "negative";
    case "queued":
    case "running":
      return "warning";
    default:
      return "default";
  }
}

function sleep(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal.aborted) {
      reject(new DOMException("Aborted", "AbortError"));
      return;
    }
    const timer = setTimeout(resolve, ms);
    signal.addEventListener(
      "abort",
      () => {
        clearTimeout(timer);
        reject(new DOMException("Aborted", "AbortError"));
      },
      { once: true }
    );
  });
}

function readableBacktestError(error: string | null | undefined, t: Translate) {
  if (error === "insufficient_data") return t("backtest.err.insufficientData");
  if (error === "data_gap") return t("backtest.err.dataGap");
  if (error === "job_timeout") return t("backtest.err.jobTimeout");
  if (error === "job_expired") return t("backtest.err.jobExpired");
  if (error === "queue_unavailable") return t("backtest.err.queueUnavailable");
  return error ?? t("backtest.err.failed");
}

export function DashboardClient({
  user,
  initialRuns,
  initialDetail,
  initialCandles,
  backendUnavailable = false,
}: DashboardClientProps) {
  const router = useRouter();
  const { t } = useI18n();
  const [symbol, setSymbol] = React.useState<BacktestRequest["symbol"]>(
    initialDetail?.request.symbol ?? "SYNTH"
  );
  const [interval, setInterval] = React.useState<Interval>(
    initialDetail?.request.interval ?? DEFAULT_BACKTEST_REQUEST.interval
  );
  const [strategy, setStrategy] = React.useState<BacktestStrategyOption>(
    initialDetail?.request.logistic
      ? "logistic"
      : initialDetail?.request.composite
      ? "composite"
      : initialDetail?.request.strategy ?? "sma_cross"
  );
  const [composite, setComposite] = React.useState(() => compositeStrategyForm(initialDetail?.request.composite));
  const [logistic, setLogistic] = React.useState(() => logisticStrategyForm(initialDetail?.request.logistic));
  const [rotationEnabled, setRotationEnabled] = React.useState(Boolean(initialDetail?.request.rotation));
  const [rotation, setRotation] = React.useState(() => rotationForm(
    initialDetail?.request,
    initialDetail?.request.symbol === "SYNTH" ? "BTCUSDT" : initialDetail?.request.symbol,
  ));
  const initialParams = initialDetail?.request.params ?? {};
  const [fast, setFast] = React.useState(String(initialParams.fast ?? 7));
  const [slow, setSlow] = React.useState(String(initialParams.slow ?? 25));
  const initialMa = initialDetail?.request.strategy === "ma_deviation" ? initialParams : {};
  const [maPeriod, setMaPeriod] = React.useState(String(initialMa.period ?? 25));
  const [entryPct, setEntryPct] = React.useState(String(initialMa.entry_pct ?? 5));
  const [exitPct, setExitPct] = React.useState(String(initialMa.exit_pct ?? 0));
  const [stopPct, setStopPct] = React.useState(String(initialMa.stop_pct ?? 10));
  const [trend, setTrend] = React.useState<Record<string, string>>(() => isTrendStrategy(initialDetail?.request.strategy)
    ? Object.fromEntries(Object.entries(initialParams).map(([name, value]) => [name, String(value)])) : {});
  const trendValue = (name: string) =>
    trend[name] ?? String(trendDefaults(strategy === "composite" || strategy === "logistic" ? "sma_cross" : strategy)[name]);
  const [period, setPeriod] = React.useState(String(initialDetail?.request.strategy === "rsi_reversion" ? initialParams.period ?? 14 : 14));
  const [oversold, setOversold] = React.useState(String(initialParams.oversold ?? 30));
  const [overbought, setOverbought] = React.useState(String(initialParams.overbought ?? 70));
  const [riskPct, setRiskPct] = React.useState(initialDetail?.request.risk_pct ?? "");
  const [portfolio, setPortfolio] = React.useState(() => portfolioForm(initialDetail?.request));
  const [allocationPct, setAllocationPct] = React.useState(
    initialDetail?.request.allocation_pct ?? "100"
  );
  const [range, setRange] = React.useState(() => dateRangeForm(initialDetail?.request));
  const [walk, setWalk] = React.useState<WalkForwardForm>(() =>
    initialDetail?.request.rotation
      ? rotationWalkForwardForm(initialDetail.request.walk_forward, initialDetail.request.rotation.feature)
      : initialDetail?.request.logistic
      ? logisticWalkForwardForm(initialDetail.request.walk_forward)
      : initialDetail?.request.composite
      ? compositeWalkForwardForm(initialDetail.request.walk_forward)
      : walkForwardForm(initialDetail?.request.strategy ?? "sma_cross", initialDetail?.request.walk_forward)
  );
  const [startingCapital, setStartingCapital] = React.useState(
    initialDetail?.request.starting_capital ?? DEFAULT_BACKTEST_REQUEST.starting_capital
  );
  const [positionSize, setPositionSize] = React.useState(
    initialDetail?.request.position_size ?? DEFAULT_BACKTEST_REQUEST.position_size
  );
  const [feeRate, setFeeRate] = React.useState(
    initialDetail?.request.fee_rate ?? DEFAULT_BACKTEST_REQUEST.fee_rate
  );
  const [slippageBps, setSlippageBps] = React.useState(
    initialDetail?.request.slippage_bps ?? (symbol === "SYNTH" ? "0" : "5")
  );
  const [executionCosts, setExecutionCosts] = React.useState<ExecutionCosts | null>(null);

  const [runs, setRuns] = React.useState<BacktestRun[]>(initialRuns);
  const [activeRun, setActiveRun] = React.useState<BacktestDetail | null>(initialDetail);
  const [candles, setCandles] = React.useState<Candle[]>(initialCandles);
  const [activeTab, setActiveTab] = React.useState<"fills" | "equity" | "meta">("fills");
  const [activeView, setActiveView] = React.useState<"trade" | "backtest" | "research" | "knowledge">("trade");
  const [running, setRunning] = React.useState(false);
  const [pollingRunId, setPollingRunId] = React.useState<string | null>(null);
  const [loggingOut, setLoggingOut] = React.useState(false);
  const [errorMessage, setErrorMessage] = React.useState<string | null>(
    backendUnavailable
      ? t("backtest.err.backendDown")
      : initialDetail?.status === "failed"
      ? readableBacktestError(initialDetail.error, t)
      : null
  );
  const [fieldIssues, setFieldIssues] = React.useState<ContractIssue[]>([]);

  const pollAbortRef = React.useRef<AbortController | null>(null);

  React.useEffect(() => {
    return () => {
      pollAbortRef.current?.abort();
    };
  }, []);

  React.useEffect(() => {
    if (symbol === "SYNTH") {
      setExecutionCosts(null);
      return;
    }
    let active = true;
    fetch("/api/paper/execution-costs?lookback_days=90", { cache: "no-store" })
      .then(async (response) => {
        if (!response.ok) return null;
        return (await response.json().catch(() => null)) as {
          ok?: boolean;
          costs?: ExecutionCosts;
        } | null;
      })
      .then((payload) => {
        if (active) setExecutionCosts(payload?.ok && payload.costs ? payload.costs : null);
      })
      .catch(() => {
        if (active) setExecutionCosts(null);
      });
    return () => {
      active = false;
    };
  }, [symbol]);

  const loadCandlesForRun = React.useCallback(
    async (run: BacktestDetail, signal?: AbortSignal) => {
      const wanted = runCandleQuery(run);
      if (!wanted) return;
      const query = new URLSearchParams(
        Object.entries(wanted).map(([name, value]) => [name, String(value)])
      );
      const res = await fetch(`/api/candles?${query.toString()}`, {
        cache: "no-store",
        signal,
      });
      if (res.status === 401) {
        router.refresh();
        return;
      }
      if (!res.ok) return;
      const payload = (await res.json().catch(() => ({}))) as {
        ok?: boolean;
        candles?: Candle[];
      };
      if (payload.ok && Array.isArray(payload.candles)) {
        setCandles(payload.candles);
      }
    },
    [router]
  );

  const refreshRunsList = React.useCallback(
    async (signal?: AbortSignal) => {
      const res = await fetch("/api/runs?limit=20", { cache: "no-store", signal });
      if (res.status === 401) {
        router.refresh();
        return;
      }
      if (!res.ok) return;
      const payload = (await res.json().catch(() => ({}))) as {
        ok?: boolean;
        runs?: BacktestRun[];
      };
      if (payload.ok && Array.isArray(payload.runs)) {
        setRuns(payload.runs);
      }
    },
    [router]
  );

  const pollRunUntilTerminal = React.useCallback(
    async (runId: string) => {
      pollAbortRef.current?.abort();
      const controller = new AbortController();
      pollAbortRef.current = controller;
      setPollingRunId(runId);

      const startedAt = Date.now();
      let delayMs = POLL_INITIAL_DELAY_MS;

      try {
        for (let attempt = 1; attempt <= POLL_MAX_ATTEMPTS; attempt += 1) {
          if (Date.now() - startedAt > POLL_MAX_ELAPSED_MS) {
            setErrorMessage(
              t("backtest.err.stillRunning")
            );
            return;
          }

          await sleep(delayMs, controller.signal);
          delayMs = Math.min(POLL_MAX_DELAY_MS, Math.round(delayMs * 1.5));

          const res = await fetch(`/api/runs/${encodeURIComponent(runId)}`, {
            cache: "no-store",
            signal: controller.signal,
          });
          if (res.status === 401) {
            router.refresh();
            return;
          }
          const payload = (await res.json().catch(() => ({}))) as {
            ok?: boolean;
            run?: BacktestDetail;
            error?: string;
          };
          if (!res.ok || !payload.ok || !payload.run) {
            setErrorMessage(payload.error ? tError(t, payload.error) : t("backtest.err.statusFetch"));
            return;
          }

          const detail = payload.run;
          setActiveRun(detail);
          setRuns((prev) =>
            prev.map((r) => (r.id === detail.id ? { ...r, status: detail.status } : r))
          );

          if (detail.status === "succeeded") {
            await Promise.all([
              loadCandlesForRun(detail, controller.signal),
              refreshRunsList(controller.signal),
            ]);
            return;
          }
          if (detail.status === "failed") {
            setCandles([]);
            setErrorMessage(readableBacktestError(detail.error, t));
            await refreshRunsList(controller.signal);
            return;
          }
        }

        setErrorMessage(
          t("backtest.err.pollLimit")
        );
      } catch (err) {
        if (err instanceof DOMException && err.name === "AbortError") {
          return;
        }
        setErrorMessage(t("backtest.err.pollNetwork"));
      } finally {
        if (pollAbortRef.current === controller) {
          setPollingRunId(null);
        }
      }
    },
    [loadCandlesForRun, refreshRunsList, router]
  );

  async function handleRunBacktest(e: React.FormEvent) {
    e.preventDefault();
    setErrorMessage(null);
    setFieldIssues([]);

    const check = validateBacktestRequest({
      symbol,
      interval,
      starting_capital: startingCapital.trim(),
      position_size: positionSize.trim(),
      fee_rate: feeRate.trim(),
      ...(symbol !== "SYNTH" ? { slippage_bps: slippageBps.trim() } : {}),
      ...(symbol === "SYNTH" ? {} : {
        ...(rotationEnabled ? {
          allocation_pct: allocationPct.trim(),
          rotation: rotationRequest(rotation, symbol),
          ...(walk.enabled ? { walk_forward: walkForwardRequest(walk) } : {}),
        } : strategy === "logistic" ? {
          allocation_pct: allocationPct.trim(),
          logistic: logisticStrategyRequest(logistic),
          walk_forward: walkForwardRequest({ ...walk, enabled: true }),
        } : strategy === "composite" ? {
          allocation_pct: allocationPct.trim(),
          composite: compositeStrategyRequest(composite),
          ...(walk.enabled ? { walk_forward: walkForwardRequest(walk) } : {}),
        } : {
          strategy,
          params: strategy === "sma_cross"
            ? { fast: Number(fast), slow: Number(slow) }
            : strategy === "consensus"
            ? {}
            : strategy === "ma_deviation"
            ? { period: Number(maPeriod), entry_pct: Number(entryPct), exit_pct: Number(exitPct), stop_pct: Number(stopPct) }
            : isTrendStrategy(strategy)
            ? Object.fromEntries(TREND_STRATEGIES[strategy].map((field) => [field.name, Number(trendValue(field.name))]))
            : {
                period: Number(period),
                oversold: Number(oversold),
                overbought: Number(overbought),
              },
          allocation_pct: allocationPct.trim(),
          ...(riskPct.trim() && strategy !== "consensus" ? { risk_pct: riskPct.trim() } : {}),
          ...(walk.enabled && strategy !== "consensus" ? { walk_forward: walkForwardRequest(walk) } : {}),
          ...(strategy !== "consensus"
            ? portfolioRequest(riskPct.trim() ? { ...portfolio, rebalanceBars: "" } : portfolio, symbol)
            : {}),
        }),
        ...(range.enabled ? dateRangeRequest(range) : {}),
      }),
    });
    if (!check.valid || !check.request) {
      setFieldIssues(check.issues);
      return;
    }

    pollAbortRef.current?.abort();
    setRunning(true);
    try {
      const response = await fetch("/api/runs", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(check.request),
      });

      if (response.status === 401) {
        router.refresh();
        return;
      }

      const payload = (await response.json().catch(() => ({}))) as {
        ok?: boolean;
        run?: BacktestRun;
        error?: string;
        errors?: ContractIssue[];
      };

      if (!response.ok || !payload.ok || !payload.run) {
        if (payload.errors) {
          setFieldIssues(payload.errors);
        }
        setErrorMessage(payload.error ? tError(t, payload.error) : t("backtest.err.submit"));
        return;
      }

      const created = payload.run;
      const stubDetail: BacktestDetail = {
        ...created,
        result: null,
        error: null,
      };
      setActiveRun(stubDetail);
      setCandles([]);
      setRuns((prev) => [created, ...prev.filter((r) => r.id !== created.id)].slice(0, 20));

      if (created.status === "queued" || created.status === "running") {
        void pollRunUntilTerminal(created.id);
      } else {
        await handleSelectRun(created.id);
      }
    } catch {
      setErrorMessage(t("backtest.err.submitNetwork"));
    } finally {
      setRunning(false);
    }
  }

  async function handleSelectRun(runId: string) {
    setErrorMessage(null);
    pollAbortRef.current?.abort();

    try {
      const response = await fetch(`/api/runs/${encodeURIComponent(runId)}`, {
        cache: "no-store",
      });
      if (response.status === 401) {
        router.refresh();
        return;
      }
      const payload = (await response.json().catch(() => ({}))) as {
        ok?: boolean;
        run?: BacktestDetail;
        error?: string;
      };
      if (!response.ok || !payload.ok || !payload.run) {
        setErrorMessage(payload.error ? tError(t, payload.error) : t("backtest.err.loadRun"));
        return;
      }

      const detail = payload.run;
      setActiveRun(detail);
      setSymbol(detail.request.symbol);
      setInterval(detail.request.interval);
      setStrategy(detail.request.logistic
        ? "logistic"
        : detail.request.composite ? "composite" : detail.request.strategy ?? "sma_cross");
      setComposite(compositeStrategyForm(detail.request.composite));
      setLogistic(logisticStrategyForm(detail.request.logistic));
      setRotationEnabled(Boolean(detail.request.rotation));
      setRotation(rotationForm(detail.request, detail.request.symbol));
      setFast(String(detail.request.params?.fast ?? 7));
      setSlow(String(detail.request.params?.slow ?? 25));
      if (detail.request.strategy === "ma_deviation") {
        setMaPeriod(String(detail.request.params?.period ?? 25));
        setEntryPct(String(detail.request.params?.entry_pct ?? 5));
        setExitPct(String(detail.request.params?.exit_pct ?? 0));
        setStopPct(String(detail.request.params?.stop_pct ?? 10));
      } else if (isTrendStrategy(detail.request.strategy)) {
        setTrend(Object.fromEntries(Object.entries(detail.request.params ?? {}).map(([name, value]) => [name, String(value)])));
      } else setPeriod(String(detail.request.params?.period ?? 14));
      setOversold(String(detail.request.params?.oversold ?? 30));
      setOverbought(String(detail.request.params?.overbought ?? 70));
      setAllocationPct(detail.request.allocation_pct ?? "100");
      setRiskPct(detail.request.risk_pct ?? "");
      setPortfolio(portfolioForm(detail.request));
      setWalk(detail.request.rotation
        ? rotationWalkForwardForm(detail.request.walk_forward, detail.request.rotation.feature)
        : detail.request.logistic
        ? logisticWalkForwardForm(detail.request.walk_forward)
        : detail.request.composite
        ? compositeWalkForwardForm(detail.request.walk_forward)
        : walkForwardForm(detail.request.strategy ?? "sma_cross", detail.request.walk_forward));
      setRange(dateRangeForm(detail.request));
      setStartingCapital(detail.request.starting_capital);
      setPositionSize(detail.request.position_size);
      setFeeRate(detail.request.fee_rate);
      setSlippageBps(detail.request.slippage_bps ?? (detail.request.symbol === "SYNTH" ? "0" : "5"));

      if (detail.status === "succeeded") {
        await loadCandlesForRun(detail);
      } else if (detail.status === "queued" || detail.status === "running") {
        setCandles([]);
        void pollRunUntilTerminal(detail.id);
      } else if (detail.status === "failed") {
        setCandles([]);
        setErrorMessage(readableBacktestError(detail.error, t));
      }
    } catch {
      setErrorMessage(t("backtest.err.loadRunNetwork"));
    }
  }

  async function handleLogout() {
    pollAbortRef.current?.abort();
    setLoggingOut(true);
    try {
      await fetch("/api/auth/logout", { method: "POST" });
      router.refresh();
    } finally {
      setLoggingOut(false);
    }
  }

  function handleResetDefaults() {
    setSymbol("SYNTH");
    setSlippageBps("0");
    setInterval(DEFAULT_BACKTEST_REQUEST.interval);
    setStrategy("sma_cross");
    setComposite(compositeStrategyForm());
    setLogistic(logisticStrategyForm());
    setRotationEnabled(false);
    setRotation(rotationForm(null, "BTCUSDT"));
    setWalk(walkForwardForm("sma_cross"));
    setFast("7"); setSlow("25"); setPeriod("14");
    setMaPeriod("25"); setEntryPct("5"); setExitPct("0"); setStopPct("10");
    setOversold("30"); setOverbought("70"); setAllocationPct("100"); setRiskPct("");
    setPortfolio(portfolioForm(null));
    setStartingCapital(DEFAULT_BACKTEST_REQUEST.starting_capital);
    setPositionSize(DEFAULT_BACKTEST_REQUEST.position_size);
    setFeeRate(DEFAULT_BACKTEST_REQUEST.fee_rate);
    setFieldIssues([]);
    setErrorMessage(null);
  }

  const summary = activeRun?.result?.summary ?? null;
  const fills = activeRun?.result?.fills ?? [];
  const equityCurve = activeRun?.result?.equity_curve ?? [];
  const activeSymbol = activeRun?.request.symbol ?? "SYNTH";
  const activeInterval = activeRun?.request.interval ?? interval;
  const activeCapital = activeRun?.request.starting_capital ?? startingCapital;
  const metrics = activeRun?.result?.metrics ?? null;

  const netPnlPositive = summary ? !summary.net_pnl.startsWith("-") : true;

  return (
    <div className="min-h-screen bg-[var(--bg)]">
      <header className="border-b border-[var(--bar)] bg-[var(--bar)] text-[var(--bar-fg)]">
        <div className="mx-auto flex max-w-[1600px] flex-wrap items-center justify-between gap-4 px-6 py-3">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
            <h1 className="font-sans text-xl font-semibold tracking-tight text-white">
              QuantTrading
            </h1>
            <nav className="ml-0 flex items-center gap-1 sm:ml-5" aria-label={t("nav.aria")}>
              {(["trade", "backtest", "research", "knowledge"] as const).map((view) => (
                <button key={view} type="button" onClick={() => setActiveView(view)}
                  className={`border-b-2 px-4 py-2 text-sm font-medium capitalize ${
                    activeView === view ? "border-[var(--accent)] text-white" : "border-transparent text-[var(--bar-muted)] hover:text-white"
                  }`}>
                  {t(`nav.${view}`)}
                </button>
              ))}
              <Link href="/training" className="border-b-2 border-transparent px-4 py-2 text-sm font-medium text-[var(--bar-muted)] hover:text-white">
                Huấn luyện
              </Link>
            </nav>
            <Badge className="border-transparent bg-[var(--accent)] font-bold text-[var(--accent-fg)]">{t("nav.paperBadge")}</Badge>
            <span className="hidden text-[10px] text-[var(--bar-muted)] sm:inline">{CONTRACT_VERSION}</span>
          </div>
          <div className="flex items-center gap-4 text-meta text-[var(--text-muted)]">
            <span className="hidden items-center gap-1.5 font-mono sm:inline-flex">
              <ShieldCheck className="h-3.5 w-3.5 text-[var(--accent)]" />
              {user.username}
            </span>
            <LanguageSwitcher className="text-[var(--bar-fg)]" />
            <Button
              variant="outline"
              size="sm"
              onClick={handleLogout}
              disabled={loggingOut}
            >
              <LogOut className="h-3.5 w-3.5" aria-hidden="true" />
              <span className="sr-only sm:not-sr-only">{t("nav.signOut")}</span>
            </Button>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-[1600px] space-y-6 px-4 py-4">
        {activeView === "trade" ? <><OpsAlertsPanel /><PaperTradingDesk /><ExchangePanel /><StreamHealthPanel /></> : activeView === "research" ? <SignalResearch /> : activeView === "knowledge" ? <KnowledgePanel /> : <>
        <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
        <aside className="space-y-6 lg:col-span-4 xl:col-span-3">
          <Card>
            <CardHeader>
              <CardTitle>{t("backtest.params")}</CardTitle>
              <CardDescription>
                {activeSymbol === "SYNTH"
                  ? t("backtest.descSynth")
                  : t("backtest.descReal")}
              </CardDescription>
            </CardHeader>
            <CardContent>
              <form onSubmit={handleRunBacktest} className="space-y-4">
                <label className="block space-y-1.5 text-meta font-medium uppercase tracking-wider text-[var(--text-muted)]">{t("backtest.symbol")}
                  <select value={symbol} onChange={(e) => {
                    const next = e.target.value as BacktestRequest["symbol"];
                    setSymbol(next);
                    if (next === "SYNTH") setRotationEnabled(false);
                    else setRotation((current) => rotationForSymbol(current, next));
                    if (next === "SYNTH") setSlippageBps("0");
                    else if (symbol === "SYNTH") setSlippageBps("5");
                    if (next === "SYNTH" && interval !== "1d" && interval !== "15m") setInterval("1d");
                  }} className="h-9 w-full rounded border border-[var(--border)] bg-[var(--surface)] px-3 font-mono text-sm normal-case">
                    <option value="SYNTH">{t("backtest.synthOption")}</option>
                    {["BTCUSDT","ETHUSDT","BNBUSDT","SOLUSDT","XRPUSDT","DOGEUSDT","ADAUSDT","TRXUSDT","LINKUSDT","AVAXUSDT"].map((pair) => <option key={pair}>{pair}</option>)}
                  </select>
                </label>
                <div className="space-y-1.5">
                  <label className="block text-meta font-medium uppercase tracking-wider text-[var(--text-muted)]">
                    {t("common.interval")}
                  </label>
                  {symbol === "SYNTH" ? <div className="grid grid-cols-2 gap-1 rounded border border-[var(--border)] bg-surface-subtle p-0.5 text-meta">
                    {(["1d", "15m"] as const).map((iv) => (
                      <button
                        key={iv}
                        type="button"
                        onClick={() => setInterval(iv)}
                        className={`rounded px-2.5 py-1.5 font-mono font-medium transition-colors ${
                          interval === iv
                            ? "bg-[var(--surface)] text-[var(--text)]"
                            : "text-[var(--text-muted)] hover:text-[var(--text)]"
                        }`}
                      >
                        {iv === "1d" ? "1d (fixture)" : "15m (synth)"}
                      </button>
                    ))}
                </div> : <select value={interval} onChange={(e) => setInterval(e.target.value as Interval)} className="h-9 w-full rounded border border-[var(--border)] bg-[var(--surface)] px-3 font-mono text-sm">
                    {(["15m","1h","4h","1d"] as const).map((iv) => <option key={iv}>{iv}</option>)}
                  </select>}
                </div>
                {symbol !== "SYNTH" ? <>
                  <label className="block space-y-1.5 text-meta font-medium uppercase tracking-wider text-[var(--text-muted)]">{t("common.strategy")}
                    <select value={rotationEnabled ? "rotation" : strategy} onChange={(e) => {
                      if (e.target.value === "rotation") {
                        setRotationEnabled(true);
                        setWalk((current) => ({
                          ...rotationWalkForwardForm(undefined, rotation.feature),
                          enabled: current.enabled,
                        }));
                      } else if (e.target.value === "composite") {
                        setRotationEnabled(false);
                        setStrategy("composite");
                        setWalk((current) => ({ ...compositeWalkForwardForm(), enabled: current.enabled }));
                      } else if (e.target.value === "logistic") {
                        setRotationEnabled(false);
                        setStrategy("logistic");
                        setWalk(logisticWalkForwardForm());
                      } else {
                        const next = e.target.value as BacktestStrategy;
                        setRotationEnabled(false);
                        setStrategy(next);
                        setTrend({});
                        setWalk((current) => ({ ...walkForwardForm(next), enabled: current.enabled }));
                      }
                    }} className="h-9 w-full rounded border border-[var(--border)] bg-[var(--surface)] px-3 font-mono text-sm normal-case">
                      <option value="sma_cross">{t("strategy.sma_cross")}</option><option value="rsi_reversion">{t("strategy.rsi_reversion")}</option><option value="ma_deviation">{t("strategy.ma_deviation")}</option><option value="breakout">{t("strategy.breakout")}</option><option value="momentum">{t("strategy.momentum")}</option><option value="consensus">{t("strategy.consensus")}</option>
                      <option value="composite">{t("composite.strategyOption")}</option>
                      <option value="logistic">{t("logistic.strategyOption")}</option>
                      <option value="rotation">{t("rotation.option")}</option>
                    </select>
                  </label>
                  {rotationEnabled ? (
                    <RotationFields
                      form={rotation}
                      onChange={(next) => {
                        setRotation(next);
                        if (next.feature !== rotation.feature) {
                          setWalk((current) => {
                            const defaults = rotationWalkForwardForm(undefined, next.feature);
                            return {
                              ...current,
                              grid: {
                                ...defaults.grid,
                                top_k: current.grid.top_k ?? defaults.grid.top_k,
                                rebalance_bars: current.grid.rebalance_bars ?? defaults.grid.rebalance_bars,
                              },
                            };
                          });
                        }
                      }}
                      symbol={symbol}
                      issues={fieldIssues}
                      walkForwardEnabled={walk.enabled}
                    />
                  ) : strategy === "logistic" ? (
                    <LogisticFields form={logistic} onChange={setLogistic} issues={fieldIssues} />
                  ) : strategy === "composite" ? (
                    <div className="space-y-3">
                      <CompositeScoreFields
                        form={composite}
                        onChange={(score) => setComposite({ ...composite, ...score })}
                        issues={fieldIssues}
                        walkForwardEnabled={walk.enabled}
                        prefix="composite.score"
                      />
                      <div className="grid grid-cols-3 gap-2">
                        <label className="space-y-1 text-meta text-[var(--text-muted)]">
                          {t("composite.zscoreBars")}
                          <Input value={composite.zscoreBars} onChange={(event) => setComposite({ ...composite, zscoreBars: event.target.value })} inputMode="numeric" />
                          {fieldIssues.find((entry) => entry.column === "composite.zscore_bars")
                            ? <span className="block text-[10px] text-[var(--negative)]">{tError(t, fieldIssues.find((entry) => entry.column === "composite.zscore_bars")!.message)}</span>
                            : null}
                        </label>
                        <label className="space-y-1 text-meta text-[var(--text-muted)]">
                          {t("composite.entry")}
                          <Input value={composite.entry} onChange={(event) => setComposite({ ...composite, entry: event.target.value })} inputMode="decimal" />
                          {fieldIssues.find((entry) => entry.column === "composite.entry")
                            ? <span className="block text-[10px] text-[var(--negative)]">{tError(t, fieldIssues.find((entry) => entry.column === "composite.entry")!.message)}</span>
                            : null}
                        </label>
                        <label className="space-y-1 text-meta text-[var(--text-muted)]">
                          {t("composite.exit")}
                          <Input value={composite.exit} onChange={(event) => setComposite({ ...composite, exit: event.target.value })} inputMode="decimal" />
                          {fieldIssues.find((entry) => entry.column === "composite.exit")
                            ? <span className="block text-[10px] text-[var(--negative)]">{tError(t, fieldIssues.find((entry) => entry.column === "composite.exit")!.message)}</span>
                            : null}
                        </label>
                      </div>
                    </div>
                  ) : strategy === "sma_cross" ? <div className="grid grid-cols-2 gap-2">
                    <label className="space-y-1 text-meta text-[var(--text-muted)]">{t("common.fastSma")}<Input value={fast} onChange={(e) => setFast(e.target.value)} inputMode="numeric" /></label>
                    <label className="space-y-1 text-meta text-[var(--text-muted)]">{t("common.slowSma")}<Input value={slow} onChange={(e) => setSlow(e.target.value)} inputMode="numeric" /></label>
                  </div> : strategy === "consensus" ? null : strategy === "ma_deviation" ? <div className="grid grid-cols-2 gap-2">
                    {([["common.maPeriod", maPeriod, setMaPeriod], ["common.entryPct", entryPct, setEntryPct],
                      ["common.exitPct", exitPct, setExitPct], ["common.stopPct", stopPct, setStopPct]] as const).map(([key, value, set]) =>
                      <label key={key} className="space-y-1 text-meta text-[var(--text-muted)]">{t(key)}<Input value={value} onChange={(e) => set(e.target.value)} inputMode="numeric" /></label>)}
                  </div> : isTrendStrategy(strategy) ? <div className="grid grid-cols-2 gap-2">
                    {TREND_STRATEGIES[strategy].map((field) =>
                      <label key={field.name} className="space-y-1 text-meta text-[var(--text-muted)]">{t(field.label)}<Input value={trendValue(field.name)} onChange={(e) => setTrend({ ...trend, [field.name]: e.target.value })} inputMode="numeric" /></label>)}
                  </div> : <div className="grid grid-cols-3 gap-2">
                    <label className="space-y-1 text-meta text-[var(--text-muted)]">{t("common.period")}<Input value={period} onChange={(e) => setPeriod(e.target.value)} inputMode="numeric" /></label>
                    <label className="space-y-1 text-meta text-[var(--text-muted)]">{t("common.oversold")}<Input value={oversold} onChange={(e) => setOversold(e.target.value)} inputMode="numeric" /></label>
                    <label className="space-y-1 text-meta text-[var(--text-muted)]">{t("common.overbought")}<Input value={overbought} onChange={(e) => setOverbought(e.target.value)} inputMode="numeric" /></label>
                  </div>}
                  {rotationEnabled || strategy !== "consensus" ? <label className="block space-y-1.5 text-meta font-medium uppercase tracking-wider text-[var(--text-muted)]">{t("backtest.allocation")}
                    <Input value={allocationPct} onChange={(e) => setAllocationPct(e.target.value)} inputMode="decimal" />
                  </label> : null}
                  {!rotationEnabled && strategy !== "consensus" && strategy !== "composite" && strategy !== "logistic" ? <label className="block space-y-1.5 text-meta font-medium uppercase tracking-wider text-[var(--text-muted)]">{t("sizing.riskPct")}
                    <Input value={riskPct} onChange={(e) => setRiskPct(e.target.value)} inputMode="decimal" placeholder={t("sizing.off")} data-testid="backtest-risk-pct" />
                    <span className="block text-[10px] normal-case tracking-normal">{t("sizing.hint")}</span>
                  </label> : null}
                  <DateRangeFields form={range} onChange={setRange} symbol={symbol} interval={interval} />
                  {!rotationEnabled && strategy !== "consensus" && strategy !== "composite" && strategy !== "logistic"
                    ? <PortfolioFields form={portfolio} onChange={setPortfolio} symbol={symbol} sized={Boolean(riskPct.trim())} />
                    : null}
                  {rotationEnabled
                    ? <WalkForwardFields
                        form={walk}
                        onChange={(next) => {
                          setWalk(next);
                          if (
                            !next.enabled &&
                            rotation.feature === "composite" &&
                            rotation.composite?.weighting === "ic"
                          ) {
                            setRotation({
                              ...rotation,
                              composite: { ...rotation.composite, weighting: "equal" },
                            });
                          }
                          if (!next.enabled && composite.weighting === "ic") {
                            setComposite({ ...composite, weighting: "equal" });
                          }
                        }}
                        parameterLabels={rotation.feature === "composite"
                          ? {
                              top_k: "rotation.topK",
                              rebalance_bars: "rotation.rebalanceBars",
                            }
                          : {
                              period: "common.period",
                              top_k: "rotation.topK",
                              rebalance_bars: "rotation.rebalanceBars",
                            }}
                      />
                    : strategy === "composite"
                    ? <WalkForwardFields
                        form={walk}
                        onChange={(next) => {
                          setWalk(next);
                          if (!next.enabled && composite.weighting === "ic") {
                            setComposite({ ...composite, weighting: "equal" });
                          }
                          if (
                            !next.enabled &&
                            rotation.feature === "composite" &&
                            rotation.composite?.weighting === "ic"
                          ) {
                            setRotation({
                              ...rotation,
                              composite: { ...rotation.composite, weighting: "equal" },
                            });
                          }
                        }}
                        strategy="composite"
                        parameterLabels={{ zscore_bars: "composite.zscoreBars" }}
                      />
                    : strategy === "logistic"
                    ? <WalkForwardFields
                        form={walk}
                        onChange={(next) => setWalk({ ...next, enabled: true })}
                        strategy="logistic"
                        parameterLabels={{ zscore_bars: "logistic.zscoreBars" }}
                        forceEnabled
                      />
                    : strategy !== "consensus"
                    ? <WalkForwardFields form={walk} onChange={setWalk} strategy={strategy} />
                    : null}
                </> : null}

                <div className="space-y-1.5">
                  <label
                    htmlFor="starting_capital"
                    className="block text-meta font-medium uppercase tracking-wider text-[var(--text-muted)]"
                  >
                    {t("backtest.startingCapital")}
                  </label>
                  <Input
                    id="starting_capital"
                    value={startingCapital}
                    onChange={(e) => setStartingCapital(e.target.value)}
                    className="font-mono"
                    inputMode="decimal"
                    required
                  />
                  <p className="text-meta text-[var(--text-muted)]">
                    {t("backtest.capitalHint")}
                  </p>
                </div>

                {symbol === "SYNTH" ? <div className="space-y-1.5">
                  <label
                    htmlFor="position_size"
                    className="block text-meta font-medium uppercase tracking-wider text-[var(--text-muted)]"
                  >
                    {t("backtest.positionSize")}
                  </label>
                  <Input
                    id="position_size"
                    value={positionSize}
                    onChange={(e) => setPositionSize(e.target.value)}
                    className="font-mono"
                    inputMode="numeric"
                    required
                  />
                  <p className="text-meta text-[var(--text-muted)]">
                    {t("backtest.positionHint")}
                  </p>
                </div> : null}

                <div className="space-y-1.5">
                  <label
                    htmlFor="fee_rate"
                    className="block text-meta font-medium uppercase tracking-wider text-[var(--text-muted)]"
                  >
                    {t("backtest.feeRate")}
                  </label>
                  <Input
                    id="fee_rate"
                    value={feeRate}
                    onChange={(e) => setFeeRate(e.target.value)}
                    className="font-mono"
                    inputMode="decimal"
                    required
                  />
                  <p className="text-meta text-[var(--text-muted)]">
                    {t("backtest.feeHint")}
                  </p>
                </div>
                {symbol !== "SYNTH" && <div className="space-y-1.5">
                  <label htmlFor="slippage_bps" className="block text-meta font-medium uppercase tracking-wider text-[var(--text-muted)]">
                    {t("backtest.slippage")}
                  </label>
                  <Input id="slippage_bps" value={slippageBps} onChange={(e) => setSlippageBps(e.target.value)}
                    className="font-mono" inputMode="decimal" required />
                  <p className="text-meta text-[var(--text-muted)]">{t("backtest.slippageHint")}</p>
                </div>}
                {symbol !== "SYNTH" && executionCosts && (
                  <div className="flex flex-wrap items-center gap-2 text-meta text-[var(--text-muted)]">
                    {executionCosts.overall.fills >= executionCosts.min_fills
                      && executionCosts.suggested_fee_rate !== null
                      && executionCosts.suggested_slippage_bps !== null
                      && executionCosts.overall.slippage_bps_mean !== null
                      && executionCosts.overall.slippage_bps_p90 !== null ? (
                        <>
                          <span>
                            {t("backtest.executionCostMeasured", {
                              fills: executionCosts.overall.fills,
                              days: executionCosts.lookback_days,
                              fee: executionCosts.suggested_fee_rate,
                              mean: executionCosts.overall.slippage_bps_mean,
                              p90: executionCosts.overall.slippage_bps_p90,
                            })}
                          </span>
                          <Button
                            type="button"
                            size="sm"
                            variant="outline"
                            onClick={() => {
                              setFeeRate(executionCosts.suggested_fee_rate!);
                              setSlippageBps(executionCosts.suggested_slippage_bps!);
                            }}
                          >
                            {t("backtest.executionCostApply")}
                          </Button>
                        </>
                      ) : (
                        <span>
                          {t("backtest.executionCostInsufficient", {
                            fills: executionCosts.overall.fills,
                            min: executionCosts.min_fills,
                          })}
                        </span>
                      )}
                  </div>
                )}

                {fieldIssues.length > 0 ? (
                  <div
                    role="alert"
                    className="space-y-1 rounded border border-[var(--negative)] bg-[var(--negative-bg)] px-3 py-2 text-meta text-[var(--negative)]"
                  >
                    {fieldIssues.map((issue, idx) => (
                      <div key={`${issue.column}-${idx}`}>
                        <span className="font-mono font-semibold">{issue.column}</span>:{" "}
                        {issue.column.startsWith("rotation.composite")
                          ? tError(t, issue.message)
                          : issue.column === "rotation" || issue.column.startsWith("rotation.")
                          ? t(`rotation.validation.${issue.column.split(".")[1] ?? "request"}` as MessageKey)
                          : tError(t, issue.message)}
                      </div>
                    ))}
                  </div>
                ) : null}

                {errorMessage ? (
                  <div
                    role="alert"
                    className="rounded border border-[var(--negative)] bg-[var(--negative-bg)] px-3 py-2 text-meta text-[var(--negative)]"
                  >
                    {errorMessage}
                  </div>
                ) : null}

                <div className="flex items-center gap-2 pt-1">
                  <Button type="submit" className="flex-1" disabled={running}>
                    <Play className="mr-1.5 h-3.5 w-3.5" />
                    {running ? t("common.submitting") : t("backtest.run")}
                  </Button>
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    onClick={handleResetDefaults}
                    title={t("backtest.reset")}
                  >
                    <RotateCcw className="h-3.5 w-3.5" />
                  </Button>
                </div>
              </form>
            </CardContent>
          </Card>

          <Card>
            <CardHeader className="pb-3">
              <div className="flex w-full items-center justify-between gap-2">
                <CardTitle>{t("backtest.recentRuns")}</CardTitle>
                <span className="font-mono text-meta text-[var(--text-muted)]">
                  {runs.length}
                </span>
              </div>
              <CardDescription>
                {t("backtest.persisted")}
              </CardDescription>
            </CardHeader>
            <CardContent className="p-0">
              {runs.length === 0 ? (
                <div className="px-5 py-6 text-center text-meta text-[var(--text-muted)]">
                  {t("backtest.noRuns")}
                </div>
              ) : (
                <ul className="divide-y divide-[var(--border)]">
                  {runs.map((run) => {
                    const selected = activeRun?.id === run.id;
                    return (
                      <li key={run.id}>
                        <button
                          type="button"
                          onClick={() => handleSelectRun(run.id)}
                          className={`w-full px-5 py-3 text-left transition-colors hover:bg-surface-subtle ${
                            selected ? "bg-surface-subtle" : ""
                          }`}
                        >
                          <div className="flex items-center justify-between gap-2">
                            <span className="font-mono text-meta font-medium text-[var(--text)]">
                              {run.request.symbol} · {run.request.interval} · {
                                run.request.rotation
                                  ? run.request.rotation.feature === "composite"
                                    ? t("rotation.compositeRunLabel", {
                                        rotation: t("rotation.option"),
                                        feature: t("rotation.compositeLabel"),
                                        count: run.request.rotation.composite?.components.length ?? 0,
                                        topK: run.request.rotation.top_k,
                                        rebalanceBars: run.request.rotation.rebalance_bars,
                                      })
                                    : t("rotation.runLabel", {
                                        rotation: t("rotation.option"),
                                        feature: t(`rotation.feature.${run.request.rotation.feature}` as MessageKey),
                                        period: run.request.rotation.period ?? "—",
                                        topK: run.request.rotation.top_k,
                                        rebalanceBars: run.request.rotation.rebalance_bars,
                                      })
                                  : run.request.logistic
                                  ? t("logistic.runLabel", {
                                      logistic: t("logistic.strategyOption"),
                                      count: run.request.logistic.features.length,
                                    })
                                  : run.request.composite
                                  ? t("composite.runLabel", {
                                      composite: t("composite.strategyOption"),
                                      count: run.request.composite.score.components.length,
                                      weighting: t(`composite.weighting.${run.request.composite.score.weighting}` as MessageKey),
                                    })
                                  : run.request.strategy ?? "SYNTH"
                              } ·{" "}
                              {run.request.starting_capital}
                            </span>
                            <Badge variant={statusBadgeVariant(run.status)}>
                              {tStatus(t, run.status)}
                            </Badge>
                          </div>
                          <div className="mt-1 flex items-center justify-between text-meta text-[var(--text-muted)]">
                            <span className="font-mono">
                              {t("backtest.runQtyFee", { qty: run.request.position_size, fee: run.request.fee_rate })}
                            </span>
                            <span className="inline-flex items-center gap-1 font-mono">
                              <Clock className="h-3 w-3" />
                              {run.created_at.slice(0, 19).replace("T", " ")}
                            </span>
                          </div>
                        </button>
                      </li>
                    );
                  })}
                </ul>
              )}
            </CardContent>
          </Card>
        </aside>

        <section className="space-y-6 lg:col-span-8 xl:col-span-9">
          {activeRun && (activeRun.status === "queued" || activeRun.status === "running") ? (
            <div className="flex items-center justify-between rounded border border-[var(--warning)] bg-[var(--warning-bg)] px-4 py-3 text-meta text-[var(--warning)]">
              <span className="inline-flex items-center gap-2 font-medium">
                <RefreshCw className="h-3.5 w-3.5 animate-spin" />
                {t("backtest.progress", { id: activeRun.id.slice(0, 8), status: tStatus(t, activeRun.status) })}
                {pollingRunId === activeRun.id ? t("backtest.polling") : "."}
              </span>
              <Button
                variant="outline"
                size="sm"
                onClick={() => handleSelectRun(activeRun.id)}
              >
                {t("backtest.refreshNow")}
              </Button>
            </div>
          ) : null}

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <Card>
              <CardContent className="pt-4">
                <div className="text-meta font-medium uppercase tracking-wider text-[var(--text-muted)]">
                  {t("backtest.finalEquity")}
                </div>
                <div className="mt-1 break-all font-mono text-figure font-semibold text-[var(--text)]">
                  {summary ? formatMoney(summary.final_equity) : "—"}
                </div>
                <div className="mt-0.5 font-mono text-meta text-[var(--text-muted)]">
                  {t("backtest.start", { amount: activeCapital })}
                </div>
              </CardContent>
            </Card>

            <Card>
              <CardContent className="pt-4">
                <div className="text-meta font-medium uppercase tracking-wider text-[var(--text-muted)]">
                  {t("common.netPnl")}
                </div>
                <div
                  className={`mt-1 break-all font-mono text-figure font-semibold ${
                    summary
                      ? netPnlPositive
                        ? "text-[var(--positive)]"
                        : "text-[var(--negative)]"
                      : "text-[var(--text)]"
                  }`}
                >
                  {summary ? formatSigned(summary.net_pnl) : "—"}
                </div>
                <div className="mt-0.5 font-mono text-meta text-[var(--text-muted)]">
                  {t("backtest.gross")} {summary ? formatSigned(summary.gross_pnl) : "—"}
                </div>
              </CardContent>
            </Card>

            <Card>
              <CardContent className="pt-4">
                <div className="text-meta font-medium uppercase tracking-wider text-[var(--text-muted)]">
                  {t("backtest.totalFees")}
                </div>
                <div className="mt-1 font-mono text-xl font-semibold text-[var(--text)]">
                  {summary ? formatMoney(summary.total_fees) : "—"}
                </div>
                <div className="mt-0.5 font-mono text-meta text-[var(--text-muted)]">
                  {summary ? t("backtest.simFills", { count: summary.fills }) : t("backtest.noFills")}
                </div>
              </CardContent>
            </Card>

            <Card>
              <CardContent className="pt-4">
                <div className="text-meta font-medium uppercase tracking-wider text-[var(--text-muted)]">
                  {activeSymbol === "SYNTH" ? t("backtest.maxDrawdown") : t("backtest.maxDrawdownUsdt")}
                </div>
                <div
                  className="mt-1 font-mono text-xl font-semibold text-[var(--text)]"
                  title={summary
                    ? `${activeSymbol === "SYNTH" ? t("backtest.rawFraction") : t("backtest.absoluteAmount")}: ${
                        activeSymbol === "SYNTH"
                          ? summary.max_drawdown
                          : formatMoney(summary.max_drawdown)
                      }`
                    : undefined}
                >
                  {summary
                    ? activeSymbol === "SYNTH"
                      ? formatDrawdownPercent(summary.max_drawdown)
                      : formatMoney(summary.max_drawdown)
                    : "—"}
                </div>
                <div className="mt-0.5 font-mono text-meta text-[var(--text-muted)]">
                  {summary ? t("backtest.bars", { count: summary.bars }) : "—"}
                </div>
              </CardContent>
            </Card>
          </div>

          <div className="grid grid-cols-2 gap-2 sm:grid-cols-4 xl:grid-cols-7">
            {[
              [t("metric.return"), metrics?.return_pct, true],
              [t("metric.buyHold"), metrics?.buy_hold_return_pct, true],
              [t("metric.sharpe"), metrics?.sharpe, false],
              [t("metric.sortino"), metrics?.sortino, false],
              [t("metric.maxDd"), metrics?.max_drawdown_pct, true],
              [t("metric.winRate"), metrics?.win_rate, true],
              [t("metric.roundTrips"), metrics?.round_trips, false],
              [t("metric.exposure"), metrics?.exposure_pct, true],
            ].map(([label, value, percent]) => (
              <Card key={label as string}><CardContent className="pt-3">
                <div className="text-meta uppercase text-[var(--text-muted)]">{label}</div>
                <div className="mt-1 font-mono text-lg font-semibold">
                  {typeof value === "number"
                    ? value.toLocaleString("en-US")
                    : typeof value === "string"
                      ? `${value}${percent ? "%" : ""}`
                      : "—"}
                </div>
              </CardContent></Card>
            ))}
          </div>
          {activeRun?.status === "succeeded" && activeRun.result?.history ? (
            <p className="text-meta text-[var(--text-muted)]" data-testid="run-history">
              {t("range.used")} {coverageText(activeRun.result.history, t)}
            </p>
          ) : null}
          {activeRun?.status === "succeeded" && activeRun.result?.walk_forward ? (
            <WalkForwardCard report={activeRun.result.walk_forward} />
          ) : null}
          {activeRun?.status === "succeeded" && activeRun.result?.composite ? (
            <CompositeCard report={activeRun.result.composite} />
          ) : null}
          {activeRun?.status === "succeeded" && activeRun.result?.logistic ? (
            <LogisticCard report={activeRun.result.logistic} />
          ) : null}
          {activeRun?.status === "succeeded" && activeRun.result?.robustness ? (
            <RobustnessCard report={activeRun.result.robustness} />
          ) : null}
          {activeRun?.status === "succeeded" && activeRun.result?.portfolio && activeRun.result.portfolio.symbols.length > 1 ? (
            <>
              <PortfolioCard report={activeRun.result.portfolio} />
              <p className="text-meta text-[var(--text-muted)]">{t("pf.chartNote", { symbol: activeSymbol })}</p>
            </>
          ) : null}
          {activeRun?.status === "succeeded" && activeRun.result?.rotation && activeRun.request.rotation ? (
            <RotationCard report={activeRun.result.rotation} request={activeRun.request.rotation} />
          ) : null}
          <TradingCharts
            candles={activeRun?.status === "succeeded" ? candles : []}
            symbol={activeSymbol}
            interval={activeInterval}
            fills={fills.filter((fill) => !fill.symbol || fill.symbol === activeSymbol)}
            equityCurve={equityCurve}
            startingCapital={activeCapital}
          />

          <Card>
            <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-3 pb-3">
              <div className="flex items-center gap-2">
                <Activity className="h-4 w-4 text-[var(--accent)]" />
                <CardTitle>{t("ledger.title")}</CardTitle>
              </div>
              <div className="flex items-center gap-1 rounded border border-[var(--border)] bg-surface-subtle p-0.5 text-meta">
                {(["fills", "equity", "meta"] as const).map((tab) => (
                  <button
                    key={tab}
                    type="button"
                    onClick={() => setActiveTab(tab)}
                    className={`rounded px-2.5 py-1 font-medium capitalize transition-colors ${
                      activeTab === tab
                        ? "bg-[var(--surface)] text-[var(--text)]"
                        : "text-[var(--text-muted)] hover:text-[var(--text)]"
                    }`}
                  >
                    {tab === "meta"
                      ? t("ledger.metadata")
                      : tab === "fills"
                      ? t("ledger.fills", { count: fills.length })
                      : t("ledger.equity", { count: equityCurve.length })}
                  </button>
                ))}
              </div>
            </CardHeader>
            <CardContent className="p-0">
              {activeTab === "fills" ? (
                fills.length === 0 ? (
                  <div className="px-5 py-8 text-center text-meta text-[var(--text-muted)]">
                    {t("ledger.noFills")}
                  </div>
                ) : (
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>#</TableHead>
                        <TableHead>{t("ledger.signalTime")}</TableHead>
                        <TableHead>{t("ledger.fillTime")}</TableHead>
                        <TableHead>{t("common.side")}</TableHead>
                        <TableHead className="text-right">{t("ledger.units")}</TableHead>
                        <TableHead className="text-right">{t("common.price")}</TableHead>
                        <TableHead className="text-right">{t("ledger.notional")}</TableHead>
                        <TableHead className="text-right">{t("common.fee")}</TableHead>
                        <TableHead className="text-right">{t("ledger.cashAfter")}</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {fills.map((fill) => (
                        <TableRow key={fill.id}>
                          <TableCell className="font-mono">{fill.id}</TableCell>
                          <TableCell className="font-mono">
                            {formatUtcSeconds(fill.signal_time, activeInterval)}
                          </TableCell>
                          <TableCell className="font-mono">
                            {formatUtcSeconds(fill.fill_time, activeInterval)}
                          </TableCell>
                          <TableCell>
                            <Badge variant={fill.side === "BUY" ? "positive" : "negative"}>
                              {fill.side}
                            </Badge>
                            {fill.symbol ? <span className="ml-1.5 font-mono text-meta">{fill.symbol.replace("USDT", "")}</span> : null}
                            {fill.kind === "rebalance" ? <span className="ml-1.5 text-meta text-[var(--text-muted)]">{t("pf.rebalanceTag")}</span> : null}
                          </TableCell>
                          <TableCell className="text-right font-mono">
                            {formatQty(fill.units)}
                          </TableCell>
                          <TableCell className="text-right font-mono">
                            {formatPrice(fill.price)}
                          </TableCell>
                          <TableCell className="text-right font-mono">
                            {formatMoney(fill.notional)}
                          </TableCell>
                          <TableCell className="text-right font-mono">
                            {formatFee(fill.fee)}
                          </TableCell>
                          <TableCell className="text-right font-mono">
                            {formatMoney(fill.cash_after)}
                          </TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                )
              ) : activeTab === "equity" ? (
                equityCurve.length === 0 ? (
                  <div className="px-5 py-8 text-center text-meta text-[var(--text-muted)]">
                    {t("ledger.noEquity")}
                  </div>
                ) : (
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>{t("ledger.time")}</TableHead>
                        <TableHead className="text-right">{t("ledger.close")}</TableHead>
                        <TableHead className="text-right">{t("ledger.position")}</TableHead>
                        <TableHead className="text-right">{t("ledger.cash")}</TableHead>
                        <TableHead className="text-right">{t("common.equity")}</TableHead>
                        <TableHead className="text-right">{t("ledger.peak")}</TableHead>
                        <TableHead className="text-right">{t("ledger.drawdown")}</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {equityCurve.map((row) => (
                        <TableRow key={row.time}>
                          <TableCell className="font-mono">
                            {formatUtcSeconds(row.time, activeInterval)}
                          </TableCell>
                          <TableCell className="text-right font-mono">
                            {formatPrice(row.close)}
                          </TableCell>
                          <TableCell className="text-right font-mono">
                            {formatQty(row.position_units)}
                          </TableCell>
                          <TableCell className="text-right font-mono">
                            {formatMoney(row.cash)}
                          </TableCell>
                          <TableCell className="text-right font-mono font-semibold">
                            {formatMoney(row.equity)}
                          </TableCell>
                          <TableCell className="text-right font-mono">
                            {formatMoney(row.peak)}
                          </TableCell>
                          <TableCell
                            className="text-right font-mono"
                            title={activeSymbol === "SYNTH"
                              ? `${t("backtest.rawFraction")}: ${row.drawdown}`
                              : `${t("backtest.absoluteAmount")}: ${formatMoney(row.drawdown)}`}
                          >
                            {activeSymbol === "SYNTH"
                              ? formatDrawdownPercent(row.drawdown)
                              : formatMoney(row.drawdown)}
                          </TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                )
              ) : (
                <div className="grid grid-cols-1 gap-3 px-5 py-4 text-meta sm:grid-cols-2">
                  <div>
                    <div className="text-[var(--text-muted)]">{t("ledger.contract")}</div>
                    <div className="font-mono">{summary?.contract_id ?? CONTRACT_VERSION}</div>
                  </div>
                  <div>
                    <div className="text-[var(--text-muted)]">{t("ledger.runId")}</div>
                    <div className="font-mono">{activeRun?.id ?? "—"}</div>
                  </div>
                  <div>
                    <div className="text-[var(--text-muted)]">{t("ledger.inputFile")}</div>
                    <div className="font-mono">{summary?.input_file ?? "—"}</div>
                  </div>
                  <div>
                    <div className="text-[var(--text-muted)]">{t("ledger.inputSha")}</div>
                    <div className="break-all font-mono">{summary?.input_sha256 ?? "—"}</div>
                  </div>
                  <div>
                    <div className="text-[var(--text-muted)]">{t("ledger.finalPosition")}</div>
                    <div className="font-mono">
                      {summary ? formatQty(summary.final_position_units) : "—"}
                    </div>
                  </div>
                  <div>
                    <div className="text-[var(--text-muted)]">{t("ledger.ddPeakTrough")}</div>
                    <div className="font-mono">
                      {formatUtcSeconds(summary?.max_drawdown_peak_time, activeInterval)}{" "}
                      →{" "}
                      {formatUtcSeconds(
                        summary?.max_drawdown_trough_time,
                        activeInterval
                      )}
                    </div>
                  </div>
                  <div className="sm:col-span-2">
                    <div className="text-[var(--text-muted)]">{t("ledger.disclaimer")}</div>
                    <div>
                      {summary?.disclaimer ??
                        t("ledger.disclaimerText")}
                    </div>
                  </div>
                </div>
              )}
            </CardContent>
          </Card>
        </section>
        </div>
        </>}
      </main>
    </div>
  );
}
