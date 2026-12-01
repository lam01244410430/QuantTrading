import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { SESSION_COOKIE_NAME } from "@/lib/backend";

let cookie: string | undefined;

vi.mock("next/headers", () => ({
  cookies: vi.fn(async () => ({
    get: (name: string) => (name === SESSION_COOKIE_NAME && cookie ? { name, value: cookie } : undefined),
  })),
}));

import { GET } from "@/app/api/events/route";

describe("BFF account event stream", () => {
  const originalFetch = globalThis.fetch;

  beforeEach(() => {
    cookie = undefined;
    process.env.QUANTTRADING_API_URL = "http://127.0.0.1:8000";
  });
  afterEach(() => {
    globalThis.fetch = originalFetch;
  });

  it("rejects a request without a session and never calls the backend", async () => {
    const fetchMock = vi.fn();
    globalThis.fetch = fetchMock as unknown as typeof fetch;
    const response = await GET(new Request("https://app.example.com/api/events"));
    expect(response.status).toBe(401);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("streams backend events with the session token kept server-side", async () => {
    cookie = "session-token";
    const fetchMock = vi.fn(async () => new Response("id: 0\nevent: ready\ndata: {}\n\n", {
      status: 200, headers: { "content-type": "text/event-stream" },
    }));
    globalThis.fetch = fetchMock as unknown as typeof fetch;
    const response = await GET(new Request("https://app.example.com/api/events"));
    expect(response.status).toBe(200);
    expect(response.headers.get("content-type")).toContain("text/event-stream");
    expect(response.headers.get("cache-control")).toContain("no-store");
    expect(await response.text()).toContain("event: ready");
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://127.0.0.1:8000/api/v1/events");
    expect((init.headers as Record<string, string>).Authorization).toBe("Bearer session-token");
  });

  it("maps an expired session to 401 and other failures to 502/503", async () => {
    cookie = "session-token";
    globalThis.fetch = vi.fn(async () => new Response("{}", { status: 401 })) as unknown as typeof fetch;
    expect((await GET(new Request("https://app.example.com/api/events"))).status).toBe(401);
    globalThis.fetch = vi.fn(async () => new Response("{}", { status: 500 })) as unknown as typeof fetch;
    expect((await GET(new Request("https://app.example.com/api/events"))).status).toBe(502);
    globalThis.fetch = vi.fn(async () => { throw new Error("down"); }) as unknown as typeof fetch;
    expect((await GET(new Request("https://app.example.com/api/events"))).status).toBe(503);
  });
});
