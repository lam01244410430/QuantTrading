import { cookies } from "next/headers";
import { NextResponse } from "next/server";
import { fetchCandles, SESSION_COOKIE_NAME } from "@/lib/backend";
import { isSecureRequest } from "@/lib/csrf";
import { PAPER_SYMBOLS } from "@/lib/paper-contract";
import type { MarketInterval } from "@/lib/types";

const NO_STORE_HEADERS = { "Cache-Control": "no-store" };
const MAX_END_SECONDS = 253402300799;

export async function GET(request: Request) {
  const cookieStore = await cookies();
  const token = cookieStore.get(SESSION_COOKIE_NAME)?.value;
  if (!token) {
    return NextResponse.json(
      { ok: false, error: "Unauthorized" },
      { status: 401, headers: NO_STORE_HEADERS }
    );
  }

  const url = new URL(request.url);
  const symbol = url.searchParams.get("symbol") ?? "SYNTH";
  if (symbol !== "SYNTH" && !PAPER_SYMBOLS.some((allowed) => allowed === symbol)) {
    return NextResponse.json(
      { ok: false, error: "Candle series not found" },
      { status: 404, headers: NO_STORE_HEADERS }
    );
  }
  const intervalRaw = url.searchParams.get("interval") ?? "1d";
  const intervals: MarketInterval[] = ["1m", "15m", "1h", "4h", "1d", "1w"];
  if (!intervals.includes(intervalRaw as MarketInterval) ||
    (symbol === "SYNTH" && intervalRaw !== "15m" && intervalRaw !== "1d")) {
    return NextResponse.json(
      { ok: false, error: "Candle series not found" },
      { status: 404, headers: NO_STORE_HEADERS }
    );
  }
  const interval = intervalRaw as MarketInterval;
  const limitRaw = url.searchParams.get("limit");
  const limit = limitRaw ? Number.parseInt(limitRaw, 10) : 200;
  const bounds: { end?: number; start?: number } = {};
  for (const name of ["end", "start"] as const) {
    const raw = url.searchParams.get(name);
    if (raw === null) continue;
    const value = Number(raw);
    if (!/^\d+$/.test(raw) || !Number.isSafeInteger(value) || value > MAX_END_SECONDS) {
      return NextResponse.json(
        { ok: false, error: `Invalid ${name}` },
        { status: 400, headers: NO_STORE_HEADERS }
      );
    }
    bounds[name] = value;
  }

  const result = await fetchCandles(token, {
    symbol,
    interval,
    limit: Number.isFinite(limit) ? limit : 200,
    ...bounds,
  });

  if (result.status === 401) {
    const response = NextResponse.json(
      { ok: false, error: "Unauthorized" },
      { status: 401, headers: NO_STORE_HEADERS }
    );
    response.cookies.set({
      name: SESSION_COOKIE_NAME,
      value: "",
      httpOnly: true,
      sameSite: "lax",
      secure: isSecureRequest(request),
      path: "/",
      maxAge: 0,
    });
    return response;
  }

  if (!result.ok || !result.data) {
    return NextResponse.json(
      { ok: false, error: result.error ?? "Failed to load candles" },
      { status: result.status, headers: NO_STORE_HEADERS }
    );
  }

  return NextResponse.json(
    { ok: true, ...result.data },
    { status: 200, headers: NO_STORE_HEADERS }
  );
}
