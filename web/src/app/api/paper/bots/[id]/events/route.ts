import { cookies } from "next/headers";
import { NextResponse } from "next/server";
import { listPaperBotEvents, SESSION_COOKIE_NAME } from "@/lib/backend";
import { isBotId, paperBotUnauthorized } from "@/lib/paper-bots-route";

export async function GET(request: Request, context: { params: Promise<{ id: string }> }) {
  const headers = { "Cache-Control": "no-store" };
  const token = (await cookies()).get(SESSION_COOKIE_NAME)?.value;
  if (!token) return NextResponse.json({ ok: false, error: "Unauthorized" }, { status: 401, headers });
  const { id } = await context.params;
  if (!isBotId(id)) return NextResponse.json({ ok: false, error: "Invalid bot id" }, { status: 400, headers });
  const raw = new URL(request.url).searchParams.get("limit");
  const limit = raw === null ? 50 : Number(raw);
  if (!Number.isInteger(limit) || limit < 1 || limit > 100) return NextResponse.json({ ok: false, error: "Invalid limit" }, { status: 400, headers });
  const result = await listPaperBotEvents(token, id, limit);
  if (result.status === 401) return paperBotUnauthorized(request);
  if (!result.ok || !result.data) return NextResponse.json({ ok: false, error: result.error }, { status: result.status, headers });
  return NextResponse.json({ ok: true, events: result.data.events }, { headers });
}
