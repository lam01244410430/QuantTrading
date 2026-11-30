import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

let mockedCookieValue: string | undefined;

vi.mock("next/headers", () => ({
  cookies: vi.fn(async () => ({
    get: (name: string) => name === "qt_session" && mockedCookieValue
      ? { name, value: mockedCookieValue }
      : undefined,
  })),
}));

import { GET as depthGet } from "@/app/api/markets/[symbol]/depth/route";
import { GET as tradesGet } from "@/app/api/markets/[symbol]/trades/route";
import { GET as tickerGet } from "@/app/api/markets/[symbol]/ticker/route";

describe("public market BFF routes", () => {
  const originalFetch = globalThis.fetch;
  beforeEach(() => {
    mockedCookieValue = "session-token";
    vi.stubEnv("QUANTTRADING_API_URL", "http://127.0.0.1:8000");
  });
  afterEach(() => {
    globalThis.fetch = originalFetch;
    vi.unstubAllEnvs();
    vi.restoreAllMocks();
  });

  it.each([
    ["depth", depthGet, { symbol: "BTCUSDT", last_update_id: 10, bids: [["1", "2"]], asks: [] }],
    ["trades", tradesGet, { symbol: "BTCUSDT", trades: [] }],
    ["ticker", tickerGet, { symbol: "BTCUSDT", last_price: "1" }],
  ])("proxies %s with session auth and no-store", async (kind, handler, payload) => {
    let seenUrl = "";
    let seenAuth = "";
    globalThis.fetch = vi.fn(async (url: string | URL | Request, init?: RequestInit) => {
      seenUrl = String(url);
      seenAuth = new Headers(init?.headers).get("authorization") ?? "";
      return new Response(JSON.stringify(payload), { status: 200 });
    }) as unknown as typeof fetch;
    const request = new Request(`https://app.example.com/api/markets/BTCUSDT/${kind}?limit=20`);
    const response = await handler(request, { params: Promise.resolve({ symbol: "BTCUSDT" }) });
    expect(response.status).toBe(200);
    expect(response.headers.get("cache-control")).toBe("no-store");
    expect(seenAuth).toBe("Bearer session-token");
    expect(seenUrl).toContain(`/api/v1/markets/BTCUSDT/${kind}`);
  });

  it("rejects unsupported symbols without contacting the backend", async () => {
    globalThis.fetch = vi.fn() as unknown as typeof fetch;
    const response = await depthGet(
      new Request("https://app.example.com/api/markets/FAKEUSDT/depth"),
      { params: Promise.resolve({ symbol: "FAKEUSDT" }) }
    );
    expect(response.status).toBe(404);
    expect(globalThis.fetch).not.toHaveBeenCalled();
  });

  it("requires a session cookie before contacting the backend", async () => {
    mockedCookieValue = undefined;
    globalThis.fetch = vi.fn() as unknown as typeof fetch;
    const response = await tradesGet(
      new Request("https://app.example.com/api/markets/BTCUSDT/trades"),
      { params: Promise.resolve({ symbol: "BTCUSDT" }) }
    );
    expect(response.status).toBe(401);
    expect(response.headers.get("cache-control")).toBe("no-store");
    expect(globalThis.fetch).not.toHaveBeenCalled();
  });

  it("clears the session cookie when the backend rejects the session", async () => {
    globalThis.fetch = vi.fn(
      async () => new Response('{"detail":"Invalid credentials"}', { status: 401 })
    ) as unknown as typeof fetch;
    const response = await tickerGet(
      new Request("https://app.example.com/api/markets/BTCUSDT/ticker", {
        headers: { host: "app.example.com", "x-forwarded-proto": "https" },
      }),
      { params: Promise.resolve({ symbol: "BTCUSDT" }) }
    );
    expect(response.status).toBe(401);
    expect(response.headers.get("set-cookie")).toContain("Max-Age=0");
  });
});
