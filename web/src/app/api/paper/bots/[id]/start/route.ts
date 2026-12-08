import { cookies } from "next/headers";
import { NextResponse } from "next/server";
import { setPaperBotStatus, SESSION_COOKIE_NAME } from "@/lib/backend";
import { verifySameOrigin } from "@/lib/csrf";
import { isBotId, paperBotUnauthorized, readBotStatusInput, type BotStatusInput } from "@/lib/paper-bots-route";

export async function POST(request: Request, context: { params: Promise<{ id: string }> }) {
  const headers = { "Cache-Control": "no-store" };
  const csrf = verifySameOrigin(request);
  if (!csrf.ok) return NextResponse.json({ ok: false, error: csrf.reason }, { status: 403, headers });
  const token = (await cookies()).get(SESSION_COOKIE_NAME)?.value;
  if (!token) return NextResponse.json({ ok: false, error: "Unauthorized" }, { status: 401, headers });
  const { id } = await context.params;
  if (!isBotId(id)) return NextResponse.json({ ok: false, error: "Invalid bot id" }, { status: 400, headers });
  const input: BotStatusInput = await readBotStatusInput(request);
  if (!input.valid) return NextResponse.json({ ok: false, error: "Invalid bot start request" }, { status: 422, headers });
  const result = await setPaperBotStatus(token, id, "start", input.password, input.research_run_id);
  if (result.status === 401) return paperBotUnauthorized(request);
  if (!result.ok || !result.data) return NextResponse.json({ ok: false, error: result.error }, { status: result.status, headers });
  return NextResponse.json({ ok: true, bot: result.data }, { headers });
}
