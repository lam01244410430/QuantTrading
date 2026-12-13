import { cookies } from "next/headers";
import { NextResponse } from "next/server";
import { fetchPaperExecutionCosts, SESSION_COOKIE_NAME } from "@/lib/backend";
import { paperBotUnauthorized } from "@/lib/paper-bots-route";

const headers = { "Cache-Control": "no-store" };

export async function GET(request: Request) {
  const rawLookback = new URL(request.url).searchParams.get("lookback_days");
  const lookbackDays = rawLookback === null ? 90 : Number(rawLookback);
  if (!Number.isInteger(lookbackDays) || lookbackDays < 1 || lookbackDays > 365) {
    return NextResponse.json({ ok: false, error: "Invalid lookback_days" }, { status: 400, headers });
  }

  const token = (await cookies()).get(SESSION_COOKIE_NAME)?.value;
  if (!token) return NextResponse.json({ ok: false, error: "Unauthorized" }, { status: 401, headers });
  const result = await fetchPaperExecutionCosts(token, lookbackDays);
  if (result.status === 401) return paperBotUnauthorized(request);
  if (!result.ok || !result.data) return NextResponse.json(
    { ok: false, error: result.error ?? "Failed to load execution costs" },
    { status: result.status, headers },
  );
  return NextResponse.json({ ok: true, costs: result.data }, { headers });
}
