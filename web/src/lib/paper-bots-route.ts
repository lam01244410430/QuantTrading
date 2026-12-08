import { NextResponse } from "next/server";
import { isSecureRequest } from "@/lib/csrf";
import { SESSION_COOKIE_NAME } from "@/lib/backend";

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
export function isBotId(value: string) { return UUID_RE.test(value); }
export function isResearchRunId(value: string) { return UUID_RE.test(value); }
export type BotStatusInput = {
  valid: true; password?: string; research_run_id?: string;
} | { valid: false };

export async function readBotStatusInput(request: Request): Promise<BotStatusInput> {
  const raw = await request.text();
  if (!raw.trim()) return { valid: true };
  try {
    const input: unknown = JSON.parse(raw);
    if (!input || typeof input !== "object" || Array.isArray(input)) return { valid: false };
    const body = input as Record<string, unknown>;
    if (Object.keys(body).some((key) => key !== "password" && key !== "research_run_id")) return { valid: false };
    if (body.password !== undefined && (typeof body.password !== "string" || !body.password || body.password.length > 1024)) {
      return { valid: false };
    }
    if (body.research_run_id !== undefined
      && (typeof body.research_run_id !== "string" || !isResearchRunId(body.research_run_id))) {
      return { valid: false };
    }
    return {
      valid: true,
      ...(typeof body.password === "string" ? { password: body.password } : {}),
      ...(typeof body.research_run_id === "string" ? { research_run_id: body.research_run_id } : {}),
    };
  } catch {
    return { valid: false };
  }
}
export function paperBotUnauthorized(request: Request) {
  const response = NextResponse.json({ ok: false, error: "Unauthorized" }, { status: 401, headers: { "Cache-Control": "no-store" } });
  response.cookies.set({ name: SESSION_COOKIE_NAME, value: "", httpOnly: true, sameSite: "lax", secure: isSecureRequest(request), path: "/", maxAge: 0 });
  return response;
}
