import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { SESSION_COOKIE_NAME } from "@/lib/backend";

let cookie: string | undefined;

vi.mock("next/headers", () => ({
  cookies: vi.fn(async () => ({
    get: (name: string) => (name === SESSION_COOKIE_NAME && cookie ? { name, value: cookie } : undefined),
  })),
}));

import { GET } from "@/app/api/paper/bots/capital/route";

const url = "https://app.example.com/api/paper/bots/capital";

describe("paper bot capital route", () => {
  const originalFetch = globalThis.fetch;
  const originalApiUrl = process.env.QUANTTRADING_API_URL;

  beforeEach(() => {
    cookie = undefined;
    process.env.QUANTTRADING_API_URL = "http://127.0.0.1:8000";
  });
  afterEach(() => {
    globalThis.fetch = originalFetch;
    if (originalApiUrl === undefined) delete process.env.QUANTTRADING_API_URL;
    else process.env.QUANTTRADING_API_URL = originalApiUrl;
  });

  it("rejects a request without a session and never calls the backend", async () => {
    const fetchMock = vi.fn();
    globalThis.fetch = fetchMock as unknown as typeof fetch;
    const response = await GET(new Request(url));
    expect(response.status).toBe(401);
    expect(response.headers.get("cache-control")).toBe("no-store");
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("loads the report with the server-side session token", async () => {
    cookie = "session-token";
    const capital = { bots: [], allocated_capital_usdt: "0", unattributed_pnl_usdt: "0" };
    const fetchMock = vi.fn(async () => new Response(JSON.stringify(capital), {
      status: 200, headers: { "content-type": "application/json" },
    }));
    globalThis.fetch = fetchMock as unknown as typeof fetch;
    const response = await GET(new Request(url));
    expect(response.status).toBe(200);
    expect(response.headers.get("cache-control")).toBe("no-store");
    expect(await response.json()).toEqual({ ok: true, capital });
    const [target, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(target).toBe("http://127.0.0.1:8000/api/v1/paper/bots/capital");
    expect((init.headers as Record<string, string>).Authorization).toBe("Bearer session-token");
  });

  it("clears an expired session", async () => {
    cookie = "session-token";
    globalThis.fetch = vi.fn(async () => new Response("{}", { status: 401 })) as unknown as typeof fetch;
    const response = await GET(new Request(url));
    expect(response.status).toBe(401);
    expect(response.headers.get("set-cookie")).toContain(`${SESSION_COOKIE_NAME}=`);
  });
});
