import type {
  AuthUser,
  BacktestDetail,
  BacktestRequest,
  BacktestRun,
  CandleList,
  HistoryCoverage,
  Interval,
  MarketDepth,
  MarketQuote,
  MarketTicker,
  MarketTrades,
  MarketInterval,
  PaperAccount,
  ExecutionCosts,
  PaperBotCapitalReport,
  PaperOrderRequest,
  PaperOrderStatus,
  PaperRiskSettingsUpdate,
  PaperRiskStatus,
  PaperTradeOrder,
  PaperBot,
  PaperBotRequest,
  PaperBotEvent,
  BotMonitor,
  StudyDetail,
  StudyRequest,
  StudyRun,
} from "./types";
import { normalizePeerAddress } from "./peer";

export const SESSION_COOKIE_NAME = "qt_session";

const DEFAULT_API_URL = "http://127.0.0.1:8000";
const REQUEST_TIMEOUT_MS = 15_000;

export function getApiBaseUrl(): string {
  const raw =
    process.env.QUANTTRADING_API_URL?.trim() ||
    process.env.BACKEND_INTERNAL_URL?.trim() ||
    DEFAULT_API_URL;
  return raw.replace(/\/+$/, "");
}

export interface BackendResult<T> {
  status: number;
  ok: boolean;
  data?: T;
  error?: string;
  retryAfter?: string | null;
}

export async function backendFetch<T>(
  path: string,
  options: {
    method?: "GET" | "POST" | "PUT" | "DELETE";
    sessionToken?: string | null;
    body?: unknown;
    clientPeerIp?: string | null;
    fetchImpl?: typeof fetch;
    timeoutMs?: number;
  } = {}
): Promise<BackendResult<T>> {
  const fetchFn = options.fetchImpl ?? fetch;
  const url = `${getApiBaseUrl()}${path}`;
  const headers: Record<string, string> = {
    Accept: "application/json",
  };
  if (options.body !== undefined) {
    headers["Content-Type"] = "application/json";
  }
  if (options.sessionToken) {
    headers["Authorization"] = `Bearer ${options.sessionToken}`;
  }
  const normalizedPeer = normalizePeerAddress(options.clientPeerIp);
  if (normalizedPeer) {
    headers["X-Forwarded-For"] = normalizedPeer;
  }

  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), options.timeoutMs ?? REQUEST_TIMEOUT_MS);

  try {
    const response = await fetchFn(url, {
      method: options.method ?? "GET",
      headers,
      body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
      cache: "no-store",
      signal: controller.signal,
    });

    const retryAfter = response.headers.get("retry-after");

    if (response.status === 204) {
      return { status: 204, ok: true, retryAfter };
    }

    let parsed: Record<string, unknown> | null = null;
    try {
      parsed = (await response.json()) as Record<string, unknown>;
    } catch {
      parsed = null;
    }

    if (!response.ok) {
      return {
        status: response.status,
        ok: false,
        error:
          (typeof parsed?.detail === "string" && parsed.detail) ||
          (typeof parsed?.error === "string" && parsed.error) ||
          `Backend request failed (${response.status})`,
        retryAfter,
      };
    }

    return {
      status: response.status,
      ok: true,
      data: parsed as unknown as T,
      retryAfter,
    };
  } catch (err) {
    const isAbort = err instanceof Error && err.name === "AbortError";
    return {
      status: 503,
      ok: false,
      error: isAbort
        ? "Backend request timed out"
        : "Private backend service is unavailable",
    };
  } finally {
    clearTimeout(timer);
  }
}

export async function fetchCurrentAdmin(
  sessionToken: string | null | undefined,
  fetchImpl?: typeof fetch
): Promise<{ user: AuthUser | null; unauthorized: boolean }> {
  if (!sessionToken) return { user: null, unauthorized: false };
  const res = await backendFetch<AuthUser>("/api/v1/auth/me", {
    sessionToken,
    fetchImpl,
  });
  if (res.status === 401) {
    return { user: null, unauthorized: true };
  }
  if (!res.ok || !res.data?.username) {
    return { user: null, unauthorized: false };
  }
  return {
    user: { username: res.data.username, role: res.data.role ?? "admin" },
    unauthorized: false,
  };
}

export async function loginAdmin(
  username: string,
  password: string,
  options?: {
    clientPeerIp?: string | null;
    fetchImpl?: typeof fetch;
  }
): Promise<
  BackendResult<{
    access_token: string;
    token_type: "bearer";
    expires_in: number;
    user: AuthUser;
  }>
> {
  return backendFetch("/api/v1/auth/login", {
    method: "POST",
    body: { username, password },
    clientPeerIp: options?.clientPeerIp,
    fetchImpl: options?.fetchImpl,
  });
}

export async function logoutAdmin(
  sessionToken: string | null | undefined,
  fetchImpl?: typeof fetch
): Promise<BackendResult<void>> {
  if (!sessionToken) return { status: 204, ok: true };
  return backendFetch("/api/v1/auth/logout", {
    method: "POST",
    sessionToken,
    fetchImpl,
  });
}

export async function listBacktestRuns(
  sessionToken: string,
  limit = 20,
  fetchImpl?: typeof fetch
): Promise<BackendResult<{ runs: BacktestRun[] }>> {
  const safeLimit = Math.max(1, Math.min(100, Math.floor(limit)));
  return backendFetch(`/api/v1/backtests?limit=${safeLimit}`, {
    sessionToken,
    fetchImpl,
  });
}

export async function createBacktestRun(
  sessionToken: string,
  req: BacktestRequest,
  fetchImpl?: typeof fetch
): Promise<BackendResult<BacktestRun>> {
  return backendFetch("/api/v1/backtests", {
    method: "POST",
    sessionToken,
    body: req,
    fetchImpl,
  });
}

export async function getBacktestRun(
  sessionToken: string,
  runId: string,
  fetchImpl?: typeof fetch
): Promise<BackendResult<BacktestDetail>> {
  const safeId = encodeURIComponent(runId);
  return backendFetch(`/api/v1/backtests/${safeId}`, { sessionToken, fetchImpl });
}

export async function listStudies(
  sessionToken: string,
  limit = 20,
  fetchImpl?: typeof fetch
): Promise<BackendResult<{ studies: StudyRun[] }>> {
  const safeLimit = Math.max(1, Math.min(100, Math.floor(limit)));
  return backendFetch(`/api/v1/studies?limit=${safeLimit}`, { sessionToken, fetchImpl });
}

export async function createStudy(
  sessionToken: string,
  req: StudyRequest,
  fetchImpl?: typeof fetch
): Promise<BackendResult<StudyRun>> {
  return backendFetch("/api/v1/studies", {
    method: "POST",
    sessionToken,
    body: req,
    fetchImpl,
  });
}

export async function getStudy(
  sessionToken: string,
  studyId: string,
  fetchImpl?: typeof fetch
): Promise<BackendResult<StudyDetail>> {
  const safeId = encodeURIComponent(studyId);
  return backendFetch(`/api/v1/studies/${safeId}`, { sessionToken, fetchImpl });
}

export async function fetchCandles(
  sessionToken: string,
  query: { symbol?: string; interval?: MarketInterval; limit?: number; end?: number; start?: number } = {},
  fetchImpl?: typeof fetch
): Promise<BackendResult<CandleList>> {
  const params = new URLSearchParams();
  if (query.symbol) params.set("symbol", query.symbol);
  if (query.interval) params.set("interval", query.interval);
  if (query.limit) {
    const safeLimit = Math.max(1, Math.min(10000, Math.floor(query.limit)));
    params.set("limit", String(safeLimit));
  }
  if (query.end !== undefined) params.set("end", String(query.end));
  if (query.start !== undefined) params.set("start", String(query.start));
  const qs = params.toString();
  return backendFetch(`/api/v1/candles${qs ? `?${qs}` : ""}`, {
    sessionToken,
    fetchImpl,
  });
}

export async function fetchCandleCoverage(
  sessionToken: string,
  symbol: string,
  interval: Interval,
  fetchImpl?: typeof fetch
): Promise<BackendResult<HistoryCoverage>> {
  const params = new URLSearchParams({ symbol, interval });
  return backendFetch(`/api/v1/candles/coverage?${params.toString()}`, { sessionToken, fetchImpl });
}

export async function fetchLiveMarketData(
  sessionToken: string,
  symbol: string,
  kind: "depth" | "trades" | "ticker",
  limit?: number,
  fetchImpl?: typeof fetch
): Promise<BackendResult<MarketDepth | MarketTrades | MarketTicker>> {
  const params = new URLSearchParams();
  if (limit !== undefined) params.set("limit", String(limit));
  const query = params.size ? `?${params.toString()}` : "";
  return backendFetch(
    `/api/v1/markets/${encodeURIComponent(symbol)}/${kind}${query}`,
    { sessionToken, fetchImpl }
  );
}

export async function listMarkets(
  sessionToken: string,
  fetchImpl?: typeof fetch
): Promise<BackendResult<{ markets: MarketQuote[] }>> {
  return backendFetch("/api/v1/markets", { sessionToken, fetchImpl });
}

export async function fetchPaperAccount(
  sessionToken: string,
  fetchImpl?: typeof fetch
): Promise<BackendResult<PaperAccount>> {
  return backendFetch("/api/v1/paper/account", { sessionToken, fetchImpl });
}

export async function fetchPaperExecutionCosts(
  sessionToken: string,
  lookbackDays = 90,
  fetchImpl?: typeof fetch
): Promise<BackendResult<ExecutionCosts>> {
  const params = new URLSearchParams({ lookback_days: String(lookbackDays) });
  return backendFetch(`/api/v1/paper/execution-costs?${params.toString()}`, {
    sessionToken,
    fetchImpl,
  });
}

export async function fetchPaperBotCapital(
  sessionToken: string,
  fetchImpl?: typeof fetch
): Promise<BackendResult<PaperBotCapitalReport>> {
  return backendFetch("/api/v1/paper/bots/capital", { sessionToken, fetchImpl });
}

export async function listPaperOrders(
  sessionToken: string,
  query: { status?: PaperOrderStatus; symbol?: string; limit?: number } = {},
  fetchImpl?: typeof fetch
): Promise<BackendResult<{ orders: PaperTradeOrder[] }>> {
  const params = new URLSearchParams();
  if (query.status) params.set("status", query.status);
  if (query.symbol) params.set("symbol", query.symbol);
  if (query.limit) params.set("limit", String(Math.max(1, Math.min(100, Math.floor(query.limit)))));
  const qs = params.toString();
  return backendFetch(`/api/v1/paper/orders${qs ? `?${qs}` : ""}`, {
    sessionToken,
    fetchImpl,
  });
}

export async function createPaperOrder(
  sessionToken: string,
  order: PaperOrderRequest,
  fetchImpl?: typeof fetch
): Promise<BackendResult<PaperTradeOrder>> {
  return backendFetch("/api/v1/paper/orders", {
    method: "POST",
    sessionToken,
    body: order,
    fetchImpl,
  });
}

export async function cancelPaperOrder(
  sessionToken: string,
  orderId: string,
  fetchImpl?: typeof fetch
): Promise<BackendResult<PaperTradeOrder>> {
  return backendFetch(`/api/v1/paper/orders/${encodeURIComponent(orderId)}/cancel`, {
    method: "POST",
    sessionToken,
    fetchImpl,
  });
}

export async function fetchPaperRisk(sessionToken: string, fetchImpl?: typeof fetch) {
  return backendFetch<PaperRiskStatus>("/api/v1/paper/risk", { sessionToken, fetchImpl });
}

export async function updatePaperRisk(
  sessionToken: string, body: PaperRiskSettingsUpdate, fetchImpl?: typeof fetch,
) {
  return backendFetch<PaperRiskStatus>("/api/v1/paper/risk", {
    method: "PUT", sessionToken, body, fetchImpl,
  });
}

export async function haltPaperTrading(sessionToken: string, fetchImpl?: typeof fetch) {
  return backendFetch<PaperRiskStatus & { cancelled_orders: number }>(
    "/api/v1/paper/risk/halt", { method: "POST", sessionToken, fetchImpl },
  );
}

export async function resumePaperTrading(sessionToken: string, fetchImpl?: typeof fetch) {
  return backendFetch<PaperRiskStatus>("/api/v1/paper/risk/resume", {
    method: "POST", sessionToken, fetchImpl,
  });
}

export async function listPaperBots(sessionToken: string, fetchImpl?: typeof fetch) {
  return backendFetch<{ bots: PaperBot[] }>("/api/v1/paper/bots", { sessionToken, fetchImpl });
}

export async function createPaperBot(sessionToken: string, body: PaperBotRequest, fetchImpl?: typeof fetch) {
  return backendFetch<PaperBot>("/api/v1/paper/bots", { method: "POST", sessionToken, body, fetchImpl });
}

export async function setPaperBotStatus(sessionToken: string, id: string, action: "start" | "stop", password?: string, researchRunId?: string, fetchImpl?: typeof fetch) {
  const body = {
    ...(password === undefined ? {} : { password }),
    ...(researchRunId === undefined ? {} : { research_run_id: researchRunId }),
  };
  return backendFetch<PaperBot>(`/api/v1/paper/bots/${encodeURIComponent(id)}/${action}`, {
    method: "POST", sessionToken, body: Object.keys(body).length ? body : undefined, fetchImpl,
  });
}

export async function deletePaperBot(sessionToken: string, id: string, fetchImpl?: typeof fetch) {
  return backendFetch<void>(`/api/v1/paper/bots/${encodeURIComponent(id)}`, {
    method: "DELETE", sessionToken, fetchImpl,
  });
}

export async function listPaperBotEvents(sessionToken: string, id: string, limit = 50, fetchImpl?: typeof fetch) {
  return backendFetch<{ events: PaperBotEvent[] }>(
    `/api/v1/paper/bots/${encodeURIComponent(id)}/events?limit=${Math.max(1, Math.min(100, limit))}`,
    { sessionToken, fetchImpl },
  );
}

export async function getPaperBotMonitor(sessionToken: string, id: string, fetchImpl?: typeof fetch) {
  return backendFetch<BotMonitor>(`/api/v1/paper/bots/${encodeURIComponent(id)}/monitor`, {
    sessionToken, fetchImpl,
  });
}
