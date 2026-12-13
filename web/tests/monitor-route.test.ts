import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { SESSION_COOKIE_NAME } from "@/lib/backend";

let cookie: string | undefined;

vi.mock("next/headers", () => ({
  cookies: vi.fn(async () => ({
    get: (name: string) => (name === SESSION_COOKIE_NAME && cookie ? { name, value: cookie } : undefined),
  })),
}));

import { GET } from "@/app/api/paper/bots/[id]/monitor/route";

const botId = "2ed65a1c-6c97-4796-af64-d7e02d0ec178";
const context = { params: Promise.resolve({ id: botId }) };

describe("paper bot monitor route", () => {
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
    const response = await GET(new Request(`https://app.example.com/api/paper/bots/${botId}/monitor`), context);
    expect(response.status).toBe(401);
    expect(response.headers.get("cache-control")).toBe("no-store");
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("loads the monitor with a server-side session token and no-store caching", async () => {
    cookie = "session-token";
    const monitor = { status: "decay", reasons: ["ic"], live_bars: 120 };
    const fetchMock = vi.fn(async () => new Response(JSON.stringify(monitor), {
      status: 200, headers: { "content-type": "application/json" },
    }));
    globalThis.fetch = fetchMock as unknown as typeof fetch;
    const response = await GET(new Request(`https://app.example.com/api/paper/bots/${botId}/monitor`), context);
    expect(response.status).toBe(200);
    expect(response.headers.get("cache-control")).toBe("no-store");
    expect(await response.json()).toEqual({ ok: true, monitor });
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe(`http://127.0.0.1:8000/api/v1/paper/bots/${botId}/monitor`);
    expect((init.headers as Record<string, string>).Authorization).toBe("Bearer session-token");
    expect(init.cache).toBe("no-store");
  });

  it("validates bot ids and clears an expired session", async () => {
    cookie = "session-token";
    const fetchMock = vi.fn(async () => new Response("{}", { status: 401 }));
    globalThis.fetch = fetchMock as unknown as typeof fetch;
    const invalid = await GET(
      new Request("https://app.example.com/api/paper/bots/invalid/monitor"),
      { params: Promise.resolve({ id: "invalid" }) },
    );
    expect(invalid.status).toBe(400);
    expect(fetchMock).not.toHaveBeenCalled();
    const expired = await GET(new Request(`https://app.example.com/api/paper/bots/${botId}/monitor`), context);
    expect(expired.status).toBe(401);
    expect(expired.headers.get("set-cookie")).toContain(`${SESSION_COOKIE_NAME}=`);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
});
