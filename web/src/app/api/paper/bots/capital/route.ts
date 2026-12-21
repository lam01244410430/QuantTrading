import { cookies } from "next/headers";
import { NextResponse } from "next/server";
import { fetchPaperBotCapital, SESSION_COOKIE_NAME } from "@/lib/backend";
import { paperBotUnauthorized } from "@/lib/paper-bots-route";

const headers = { "Cache-Control": "no-store" };

export async function GET(request: Request) {
  const token = (await cookies()).get(SESSION_COOKIE_NAME)?.value;
  if (!token) return NextResponse.json({ ok: false, error: "Unauthorized" }, { status: 401, headers });
  const result = await fetchPaperBotCapital(token);
  if (result.status === 401) return paperBotUnauthorized(request);
  if (!result.ok || !result.data) return NextResponse.json(
    { ok: false, error: result.error ?? "Failed to load bot capital" },
    { status: result.status, headers },
  );
  return NextResponse.json({ ok: true, capital: result.data }, { headers });
}
