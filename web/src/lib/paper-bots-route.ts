import { NextResponse } from "next/server";
import { isSecureRequest } from "@/lib/csrf";
import { SESSION_COOKIE_NAME } from "@/lib/backend";

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
export function isBotId(value: string) { return UUID_RE.test(value); }
export async function readBotPassword(request: Request): Promise<{ valid: true; password?: string } | { valid: false }> {
  const raw = await request.text();
  if (!raw.trim()) return { valid: true };
  try {
    const input: unknown = JSON.parse(raw);
    if (!input || typeof input !== "object" || Array.isArray(input)) return { valid: false };
    const body = input as Record<string, unknown>;
    if (Object.keys(body).some((key) => key !== "password")) return { valid: false };
    if (body.password === undefined) return { valid: true };
    if (typeof body.password !== "string" || !body.password || body.password.length > 1024) return { valid: false };
    return { valid: true, password: body.password };
  } catch {
    return { valid: false };
  }
}
export function paperBotUnauthorized(request: Request) {
  const response = NextResponse.json({ ok: false, error: "Unauthorized" }, { status: 401, headers: { "Cache-Control": "no-store" } });
  response.cookies.set({ name: SESSION_COOKIE_NAME, value: "", httpOnly: true, sameSite: "lax", secure: isSecureRequest(request), path: "/", maxAge: 0 });
  return response;
}
