import { cookies } from "next/headers";
import { NextResponse } from "next/server";
import { fetchCandleCoverage, SESSION_COOKIE_NAME } from "@/lib/backend";
import { PAPER_SYMBOLS } from "@/lib/paper-contract";
import type { Interval } from "@/lib/types";

const NO_STORE_HEADERS = { "Cache-Control": "no-store" };
const INTERVALS: readonly string[] = ["15m", "1h", "4h", "1d"];

export async function GET(request: Request) {
  const token = (await cookies()).get(SESSION_COOKIE_NAME)?.value;
  if (!token) {
    return NextResponse.json({ ok: false, error: "Unauthorized" }, { status: 401, headers: NO_STORE_HEADERS });
  }
  const url = new URL(request.url);
  const symbol = url.searchParams.get("symbol") ?? "";
  const interval = url.searchParams.get("interval") ?? "";
  if (!PAPER_SYMBOLS.some((allowed) => allowed === symbol) || !INTERVALS.includes(interval)) {
    return NextResponse.json(
      { ok: false, error: "Candle series not found" },
      { status: 404, headers: NO_STORE_HEADERS }
    );
  }
  const result = await fetchCandleCoverage(token, symbol, interval as Interval);
  if (!result.ok || !result.data) {
    return NextResponse.json(
      { ok: false, error: result.status === 401 ? "Unauthorized" : result.error ?? "Failed to load history" },
      { status: result.status, headers: NO_STORE_HEADERS }
    );
  }
  return NextResponse.json({ ok: true, coverage: result.data }, { status: 200, headers: NO_STORE_HEADERS });
}
