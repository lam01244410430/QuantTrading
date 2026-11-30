import { cookies } from "next/headers";
import { NextResponse } from "next/server";
import { createPaperBot, listPaperBots, SESSION_COOKIE_NAME } from "@/lib/backend";
import { verifySameOrigin } from "@/lib/csrf";
import { validatePaperBot } from "@/lib/paper-bot-contract";
import { paperBotUnauthorized } from "@/lib/paper-bots-route";

const headers = { "Cache-Control": "no-store" };
export async function GET(request: Request) {
  const token = (await cookies()).get(SESSION_COOKIE_NAME)?.value;
  if (!token) return NextResponse.json({ ok: false, error: "Unauthorized" }, { status: 401, headers });
  const result = await listPaperBots(token);
  if (result.status === 401) return paperBotUnauthorized(request);
  if (!result.ok || !result.data) return NextResponse.json({ ok: false, error: result.error }, { status: result.status, headers });
  return NextResponse.json({ ok: true, bots: result.data.bots }, { headers });
}
export async function POST(request: Request) {
  const csrf = verifySameOrigin(request);
  if (!csrf.ok) return NextResponse.json({ ok: false, error: csrf.reason }, { status: 403, headers });
  const token = (await cookies()).get(SESSION_COOKIE_NAME)?.value;
  if (!token) return NextResponse.json({ ok: false, error: "Unauthorized" }, { status: 401, headers });
  let input: unknown;
  try { input = await request.json(); } catch { return NextResponse.json({ ok: false, error: "Invalid JSON" }, { status: 400, headers }); }
  const validation = validatePaperBot(input);
  if (!validation.valid) return NextResponse.json({ ok: false, error: validation.error }, { status: 422, headers });
  const result = await createPaperBot(token, validation.request);
  if (result.status === 401) return paperBotUnauthorized(request);
  if (!result.ok || !result.data) return NextResponse.json({ ok: false, error: result.error }, { status: result.status, headers });
  return NextResponse.json({ ok: true, bot: result.data }, { status: result.status, headers });
}
