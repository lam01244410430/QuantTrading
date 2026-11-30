import { NextResponse } from "next/server";
import { isSecureRequest } from "@/lib/csrf";
import { SESSION_COOKIE_NAME } from "@/lib/backend";

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
export function isBotId(value: string) { return UUID_RE.test(value); }
export function paperBotUnauthorized(request: Request) {
  const response = NextResponse.json({ ok: false, error: "Unauthorized" }, { status: 401, headers: { "Cache-Control": "no-store" } });
  response.cookies.set({ name: SESSION_COOKIE_NAME, value: "", httpOnly: true, sameSite: "lax", secure: isSecureRequest(request), path: "/", maxAge: 0 });
  return response;
}
