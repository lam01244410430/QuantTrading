import { cookies } from "next/headers";
import { NextResponse } from "next/server";
import { fetchLiveMarketData, SESSION_COOKIE_NAME } from "@/lib/backend";
import { isSecureRequest } from "@/lib/csrf";
import { PAPER_SYMBOLS } from "@/lib/paper-contract";

const NO_STORE_HEADERS = { "Cache-Control": "no-store" };

export async function proxyMarketData(
  request: Request,
  symbol: string,
  kind: "depth" | "trades" | "ticker"
) {
  const cookieStore = await cookies();
  const token = cookieStore.get(SESSION_COOKIE_NAME)?.value;
  if (!token) {
    return NextResponse.json({ ok: false, error: "Unauthorized" }, {
      status: 401, headers: NO_STORE_HEADERS,
    });
  }
  if (!PAPER_SYMBOLS.some((allowed) => allowed === symbol)) {
    return NextResponse.json({ ok: false, error: "Market not found" }, {
      status: 404, headers: NO_STORE_HEADERS,
    });
  }
  const url = new URL(request.url);
  let limit: number | undefined;
  if (kind === "depth") {
    limit = Number(url.searchParams.get("limit") ?? "20");
    if (![5, 10, 20, 50].includes(limit)) {
      return NextResponse.json({ ok: false, error: "Invalid limit" }, {
        status: 400, headers: NO_STORE_HEADERS,
      });
    }
  } else if (kind === "trades") {
    limit = Number(url.searchParams.get("limit") ?? "30");
    if (!Number.isInteger(limit) || limit < 1 || limit > 100) {
      return NextResponse.json({ ok: false, error: "Invalid limit" }, {
        status: 400, headers: NO_STORE_HEADERS,
      });
    }
  }
  const result = await fetchLiveMarketData(token, symbol, kind, limit);
  if (result.status === 401) {
    const response = NextResponse.json({ ok: false, error: "Unauthorized" }, {
      status: 401, headers: NO_STORE_HEADERS,
    });
    response.cookies.set({
      name: SESSION_COOKIE_NAME, value: "", httpOnly: true, sameSite: "lax",
      secure: isSecureRequest(request), path: "/", maxAge: 0,
    });
    return response;
  }
  if (!result.ok || !result.data) {
    return NextResponse.json(
      { ok: false, error: result.error ?? "Market data unavailable" },
      { status: result.status, headers: NO_STORE_HEADERS }
    );
  }
  return NextResponse.json({ ok: true, ...result.data }, {
    status: 200, headers: NO_STORE_HEADERS,
  });
}
