import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { SESSION_COOKIE_NAME } from "@/lib/backend";
import { liveMessage, validateLiveOrder, withLiveOrderRequestId } from "@/lib/live-contract";
import { cancelNotice, exchangeBlock, haltNotice, sandboxLabel } from "@/components/exchange-panel";
import type { LiveStatus } from "@/lib/types";

let cookie: string | undefined;
vi.mock("next/headers", () => ({
  cookies: vi.fn(async () => ({
    get: (name: string) => name === SESSION_COOKIE_NAME && cookie ? { name, value: cookie } : undefined,
  })),
}));

import { GET as listOrders, POST as placeOrder } from "@/app/api/live/orders/route";
import { POST as cancelOrder } from "@/app/api/live/orders/[id]/cancel/route";
import { PUT as putRisk } from "@/app/api/live/risk/route";
import { DELETE as deleteKey, PUT as putKey } from "@/app/api/live/credentials/route";
import { POST as haltAll } from "@/app/api/ops/trading-halt/route";
import { POST as resumeRisk } from "@/app/api/live/risk/resume/route";
import { POST as resumeTrading } from "@/app/api/ops/trading-resume/route";

const headers = {
  host: "app.example.com", origin: "https://app.example.com",
  "x-forwarded-proto": "https", "content-type": "application/json",
};
const risk = {
  live_enabled: true, max_order_notional_usdt: "50", max_position_notional_usdt: "200",
  max_total_exposure_usdt: "500", max_open_orders: 5, daily_loss_limit_usdt: "25",
};
const post = (path: string, body?: unknown, extra: Record<string, string> = headers, method = "POST") =>
  new Request(`https://app.example.com${path}`, {
    method, headers: extra, body: body === undefined ? undefined : JSON.stringify(body),
  });

describe("exchange sandbox BFF routes", () => {
  const originalFetch = globalThis.fetch;
  beforeEach(() => { cookie = "valid-token"; });
  afterEach(() => { globalThis.fetch = originalFetch; vi.restoreAllMocks(); });

  it("rejects invalid orders, risk settings and ids before calling the backend", async () => {
    const fetchMock = vi.fn();
    globalThis.fetch = fetchMock as unknown as typeof fetch;
    for (const body of [
      { symbol: "BTCUSDT", side: "BUY", type: "LIMIT", quantity: "0.001" },
      { symbol: "BTCUSDT", side: "BUY", type: "MARKET", quantity: "0.001", limit_price: "1" },
      { symbol: "BTCUSDT", side: "BUY", type: "STOP_LIMIT", quantity: "0.001", limit_price: "1" },
      { symbol: "SHIBUSDT", side: "BUY", type: "MARKET", quantity: "1" },
      { symbol: "BTCUSDT", side: "BUY", type: "MARKET", quantity: "0" },
      { symbol: "BTCUSDT", side: "BUY", type: "MARKET", quantity: "1", mode: "live" },
    ]) expect((await placeOrder(post("/api/live/orders", body))).status).toBe(422);
    for (const body of [
      { ...risk, max_open_orders: 51 },
      { ...risk, max_order_notional_usdt: "0" },
      { ...risk, live_enabled: "yes" },
      { ...risk, password: "" },
      { ...risk, mode: "live" },
    ]) expect((await putRisk(post("/api/live/risk", body, headers, "PUT"))).status).toBe(422);
    const bad = await cancelOrder(post("/api/live/orders/x/cancel"), { params: Promise.resolve({ id: "../ops" }) });
    expect(bad.status).toBe(400);
    expect((await listOrders(new Request("https://app.example.com/api/live/orders?limit=500"))).status).toBe(400);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("requires same-origin for state changes and a session for everything", async () => {
    const fetchMock = vi.fn();
    globalThis.fetch = fetchMock as unknown as typeof fetch;
    const crossSite = { ...headers, origin: "https://evil.example.com" };
    expect((await haltAll(post("/api/ops/trading-halt", undefined, crossSite))).status).toBe(403);
    expect((await placeOrder(post("/api/live/orders",
      { symbol: "BTCUSDT", side: "BUY", type: "MARKET", quantity: "1" }, crossSite))).status).toBe(403);
    cookie = undefined;
    expect((await haltAll(post("/api/ops/trading-halt"))).status).toBe(401);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("forwards a valid order and password confirmation with the session, and passes backend refusals through", async () => {
    const seen: { url: string; body: unknown; auth: string | null }[] = [];
    globalThis.fetch = vi.fn(async (url: string | URL | Request, init?: RequestInit) => {
      seen.push({
        url: String(url), body: init?.body ? JSON.parse(String(init.body)) : undefined,
        auth: new Headers(init?.headers).get("authorization"),
      });
      if (String(url).endsWith("/live/orders")) {
        return new Response(JSON.stringify({ detail: "exchange_halt" }), { status: 409 });
      }
      return new Response(JSON.stringify({ ...risk, halted: false }), { status: 200 });
    }) as unknown as typeof fetch;
    const order = {
      symbol: "AVAXUSDT", side: "BUY", type: "LIMIT", quantity: "7.41",
      limit_price: "6.474", client_request_id: "e1f7a32e-124a-4de8-9bf0-3aee7f96ff11",
    };
    const refused = await placeOrder(post("/api/live/orders", order));
    expect(refused.status).toBe(409);
    expect(await refused.json()).toMatchObject({ ok: false, error: "exchange_halt" });
    const saved = await putRisk(post("/api/live/risk", { ...risk, password: "pw" }, headers, "PUT"));
    expect(saved.status).toBe(200);
    expect(saved.headers.get("cache-control")).toBe("no-store");
    expect((await saved.json()).risk.live_enabled).toBe(true);
    expect(seen).toEqual([
      { url: expect.stringMatching(/\/api\/v1\/live\/orders$/), body: order, auth: "Bearer valid-token" },
      { url: expect.stringMatching(/\/api\/v1\/live\/risk$/), body: { ...risk, password: "pw" }, auth: "Bearer valid-token" },
    ]);
  });

  it("validates and preserves optional live-order request IDs", () => {
    const id = "e1f7a32e-124a-4de8-9bf0-3aee7f96ff11";
    expect(validateLiveOrder({
      symbol: "BTCUSDT", side: "BUY", type: "MARKET", quantity: "1", client_request_id: id,
    })).toMatchObject({ valid: true, request: { client_request_id: id } });
    expect(validateLiveOrder({
      symbol: "BTCUSDT", side: "BUY", type: "MARKET", quantity: "1", client_request_id: "bad",
    }).valid).toBe(false);
  });

  it("reuses the same client request ID after a network failure", async () => {
    const requestKey = { current: null as string | null };
    const requests: { client_request_id?: string }[] = [];
    let attempts = 0;
    const send = async (body: { client_request_id?: string }) => {
      requests.push(body);
      if (attempts++ === 0) throw new TypeError("network unavailable");
      return { ok: true };
    };
    const body = { symbol: "BTCUSDT", side: "BUY" as const, type: "MARKET" as const, quantity: "1" };
    await expect(withLiveOrderRequestId(requestKey, body, send, () => "e1f7a32e-124a-4de8-9bf0-3aee7f96ff11"))
      .rejects.toThrow("network unavailable");
    await withLiveOrderRequestId(requestKey, body, send, () => "another-id");
    expect(requests[0].client_request_id).toBe(requests[1].client_request_id);
    await expect(withLiveOrderRequestId(
      requestKey, body, async () => { throw Object.assign(new Error("conflict"), { status: 409 }); },
      () => "conflict-id",
    )).rejects.toThrow("conflict");
    expect(requestKey.current).toBeNull();
    await expect(withLiveOrderRequestId(
      requestKey, body, async () => { throw Object.assign(new Error("unavailable"), { status: 503 }); },
      () => "retry-id",
    )).rejects.toThrow("unavailable");
    expect(requestKey.current).toBe("retry-id");
    await expect(withLiveOrderRequestId(
      requestKey, body, async () => { throw Object.assign(new Error("rate limited"), { status: 429 }); },
      () => "new-id",
    )).rejects.toThrow("rate limited");
    expect(requestKey.current).toBe("retry-id");
  });

  it("forwards password confirmation to both resume endpoints", async () => {
    const seen: { url: string; body: unknown }[] = [];
    globalThis.fetch = vi.fn(async (url: string | URL | Request, init?: RequestInit) => {
      seen.push({ url: String(url), body: init?.body ? JSON.parse(String(init.body)) : undefined });
      return new Response(JSON.stringify({}), { status: 200 });
    }) as unknown as typeof fetch;
    await resumeRisk(post("/api/live/risk/resume", { password: "pw" }));
    await resumeTrading(post("/api/ops/trading-resume", { password: "pw" }));
    expect(seen).toEqual([
      { url: expect.stringMatching(/\/api\/v1\/live\/risk\/resume$/), body: { password: "pw" } },
      { url: expect.stringMatching(/\/api\/v1\/ops\/trading-resume$/), body: { password: "pw" } },
    ]);
  });
});

describe("exchange credentials BFF route", () => {
  const originalFetch = globalThis.fetch;
  beforeEach(() => { cookie = "valid-token"; });
  afterEach(() => { globalThis.fetch = originalFetch; vi.restoreAllMocks(); });
  const key = { api_key: "a".repeat(64), api_secret: "b".repeat(64), password: "pw" };

  it("validates the key, needs same origin, and never echoes it back", async () => {
    const seen: { method?: string; body: unknown }[] = [];
    globalThis.fetch = vi.fn(async (_url: string | URL | Request, init?: RequestInit) => {
      seen.push({ method: init?.method, body: init?.body ? JSON.parse(String(init.body)) : undefined });
      return new Response(JSON.stringify({ credentials_source: "user", credentials_key_hint: "aaaa" }), { status: 200 });
    }) as unknown as typeof fetch;
    for (const body of [
      { ...key, api_key: "short" }, { ...key, api_secret: "has space ".repeat(3) },
      { api_key: key.api_key, api_secret: key.api_secret }, { ...key, sandbox: "live" },
    ]) expect((await putKey(post("/api/live/credentials", body, headers, "PUT"))).status).toBe(422);
    const crossSite = { ...headers, origin: "https://evil.example.com" };
    expect((await putKey(post("/api/live/credentials", key, crossSite, "PUT"))).status).toBe(403);
    expect((await deleteKey(post("/api/live/credentials", undefined, crossSite, "DELETE"))).status).toBe(403);
    expect(seen).toEqual([]);
    const saved = await putKey(post("/api/live/credentials", key, headers, "PUT"));
    const text = await saved.text();
    expect(saved.status).toBe(200);
    expect(text).not.toContain(key.api_key);
    expect(text).not.toContain(key.api_secret);
    expect((await deleteKey(post("/api/live/credentials", undefined, headers, "DELETE"))).status).toBe(200);
    expect(seen).toEqual([{ method: "PUT", body: key }, { method: "DELETE", body: undefined }]);
  });
});

describe("exchange panel state", () => {
  const status: LiveStatus = {
    mode: "testnet", sandbox: "demo", credentials_configured: true,
    credentials_source: "shared", credentials_key_hint: null, credentials_storage: true,
    controls: { global_halt: false, exchange_halt: false, reason: null, set_by: null, set_at: null },
    risk: { ...risk, halted: false, halted_at: null, halt_reason: null },
    open_breaks: 0, reconciled_at: null,
  };

  it("names the sandbox and reports the first reason orders are blocked", () => {
    expect(sandboxLabel(status)).toBe("Binance Demo Trading");
    expect(sandboxLabel({ mode: "testnet", sandbox: "testnet" })).toBe("Binance Spot Test Network");
    expect(sandboxLabel({ mode: "paper", sandbox: "testnet" })).toBe("Paper only");
    expect(exchangeBlock(status)).toBeNull();
    expect(exchangeBlock({ ...status, risk: { ...status.risk, live_enabled: false } })).toBe("live_disabled");
    expect(exchangeBlock({ ...status, controls: { ...status.controls, exchange_halt: true } })).toBe("exchange_halt");
    expect(exchangeBlock({
      ...status, credentials_source: "user", controls: { ...status.controls, exchange_halt: true },
    })).toBeNull();
    expect(exchangeBlock({ ...status, mode: "paper" })).toBe("exchange_mode_paper");
  });

  it("does not claim a cancellation the exchange did not confirm", () => {
    expect(cancelNotice({ status: "cancelled", filled_quantity: "0", quantity: "1" })).toBe("Exchange order cancelled.");
    expect(cancelNotice({ status: "cancelled", filled_quantity: "0.4", quantity: "1" })).toMatch(/already filled/);
    expect(cancelNotice({ status: "filled", filled_quantity: "1", quantity: "1" })).toMatch(/not cancelled.*filled/);
    expect(haltNotice("Halted.", { cancelled_orders: 2, failed_cancels: 0 })).toBe("Halted. 2 open exchange order(s) cancelled.");
    expect(haltNotice("Halted.", { cancelled_orders: 1, failed_cancels: 2 })).toMatch(/2 could not be cancelled/);
  });

  it("maps backend codes to messages and keeps unknown codes visible", () => {
    expect(liveMessage("exchange_halt", "x")).toMatch(/halted/);
    expect(liveMessage("filter_notional", "x")).toBe("Refused: filter_notional");
    expect(liveMessage(undefined, "fallback")).toBe("fallback");
  });
});
