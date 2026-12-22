import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { SESSION_COOKIE_NAME } from "@/lib/backend";

let cookie: string | undefined;

vi.mock("next/headers", () => ({
  cookies: vi.fn(async () => ({
    get: (name: string) => (name === SESSION_COOKIE_NAME && cookie ? { name, value: cookie } : undefined),
  })),
}));

import { GET } from "@/app/api/ops/audit-log/route";

const url = "https://app.example.com/api/ops/audit-log";

describe("ops audit log route", () => {
  const originalFetch = globalThis.fetch;
  const originalApiUrl = process.env.QUANTTRADING_API_URL;

  beforeEach(() => {
    cookie = "session-token";
    process.env.QUANTTRADING_API_URL = "http://127.0.0.1:8000";
  });
  afterEach(() => {
    globalThis.fetch = originalFetch;
    if (originalApiUrl === undefined) delete process.env.QUANTTRADING_API_URL;
    else process.env.QUANTTRADING_API_URL = originalApiUrl;
  });

  it("forwards only validated audit filters with the server-side session", async () => {
    const fetchMock = vi.fn(async () => new Response(JSON.stringify({ entries: [] }), {
      status: 200,
      headers: { "content-type": "application/json" },
    }));
    globalThis.fetch = fetchMock as unknown as typeof fetch;

    const response = await GET(new Request(`${url}?limit=25&before_id=40&action=test.audit`));
    expect(response.status).toBe(200);
    expect(await response.json()).toEqual({ ok: true, entries: [] });
    const [target, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(target).toBe("http://127.0.0.1:8000/api/v1/ops/audit-log?limit=25&before_id=40&action=test.audit");
    expect((init.headers as Record<string, string>).Authorization).toBe("Bearer session-token");
  });

  it("rejects malformed filters before calling the backend", async () => {
    const fetchMock = vi.fn();
    globalThis.fetch = fetchMock as unknown as typeof fetch;

    for (const suffix of ["?limit=0", "?before_id=0", "?action=BAD"]) {
      const response = await GET(new Request(`${url}${suffix}`));
      expect(response.status).toBe(400);
    }
    expect(fetchMock).not.toHaveBeenCalled();
  });
});
