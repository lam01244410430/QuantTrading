import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { SESSION_COOKIE_NAME } from "@/lib/backend";
import { paperOrderError } from "@/lib/paper-order-errors";

let cookie: string | undefined;
vi.mock("next/headers", () => ({
  cookies: vi.fn(async () => ({
    get: (name: string) => name === SESSION_COOKIE_NAME && cookie ? { name, value: cookie } : undefined,
  })),
}));

import { PUT } from "@/app/api/paper/risk/route";

const headers = {
  host: "app.example.com", origin: "https://app.example.com",
  "x-forwarded-proto": "https", "content-type": "application/json",
};

describe("paper risk BFF contract and order errors", () => {
  const originalFetch = globalThis.fetch;
  beforeEach(() => { cookie = "valid-token"; });
  afterEach(() => { globalThis.fetch = originalFetch; vi.restoreAllMocks(); });

  it("rejects invalid limits and unknown fields before calling the backend", async () => {
    const fetchMock = vi.fn();
    globalThis.fetch = fetchMock as unknown as typeof fetch;
    for (const body of [
      { max_order_notional_usdt: "0", max_position_pct: "50", daily_loss_limit_usdt: "500", max_hedge_margin_pct: "25" },
      { max_order_notional_usdt: "5000", max_position_pct: "101", daily_loss_limit_usdt: "500", max_hedge_margin_pct: "25" },
      { max_order_notional_usdt: "5000", max_position_pct: "50", daily_loss_limit_usdt: "500", max_hedge_margin_pct: "101" },
      { max_order_notional_usdt: "5000", max_position_pct: "50", daily_loss_limit_usdt: "500", max_hedge_margin_pct: "25", extra: "x" },
    ]) {
      const response = await PUT(new Request("https://app.example.com/api/paper/risk", {
        method: "PUT", headers, body: JSON.stringify(body),
      }));
      expect(response.status).toBe(422);
    }
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("forwards valid settings with no-store and session authorization", async () => {
    const body = { max_order_notional_usdt: "6000", max_position_pct: "75", daily_loss_limit_usdt: "700", max_hedge_margin_pct: "25" };
    globalThis.fetch = vi.fn(async (_url: string | URL | Request, init?: RequestInit) => {
      expect(init?.method).toBe("PUT");
      expect(new Headers(init?.headers).get("authorization")).toBe("Bearer valid-token");
      expect(init?.cache).toBe("no-store");
      return new Response(JSON.stringify({ max_order_notional_usdt: "6000" }), { status: 200 });
    }) as unknown as typeof fetch;
    const response = await PUT(new Request("https://app.example.com/api/paper/risk", {
      method: "PUT", headers, body: JSON.stringify(body),
    }));
    expect(response.status).toBe(200);
    expect(response.headers.get("cache-control")).toBe("no-store");
  });

  it("maps all four risk conflict codes to readable order errors", () => {
    expect(paperOrderError(409, "risk_halted")).toMatch(/halted/i);
    expect(paperOrderError(409, "risk_order_notional")).toMatch(/maximum order/i);
    expect(paperOrderError(409, "risk_daily_loss")).toMatch(/loss limit/i);
    expect(paperOrderError(409, "risk_position_limit")).toMatch(/position/i);
  });
});
