import { cookies } from "next/headers";
import { NextResponse } from "next/server";
import { backendFetch, SESSION_COOKIE_NAME } from "@/lib/backend";
import { isSecureRequest, verifySameOrigin } from "@/lib/csrf";

const HEADERS = { "Cache-Control": "no-store" };
type Method = "GET" | "POST" | "PUT" | "DELETE";

function unauthorized(request: Request) {
  const response = NextResponse.json(
    { ok: false, error: "Unauthorized" },
    { status: 401, headers: HEADERS },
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

export function knowledgeError(error: string, status = 400) {
  return NextResponse.json({ ok: false, error }, { status, headers: HEADERS });
}

export async function proxyKnowledge(
  request: Request,
  path: string,
  method: Method = "GET",
  body?: unknown,
  successKey?: string,
  timeoutMs?: number,
) {
  if (method !== "GET") {
    const csrf = verifySameOrigin(request);
    if (!csrf.ok) return knowledgeError(csrf.reason ?? "CSRF validation failed", 403);
  }
  const token = (await cookies()).get(SESSION_COOKIE_NAME)?.value;
  if (!token) return unauthorized(request);
  const result = await backendFetch<Record<string, unknown>>(path, {
    method,
    sessionToken: token,
    body,
    timeoutMs,
  });
  if (result.status === 401) return unauthorized(request);
  if (!result.ok) {
    return NextResponse.json(
      { ok: false, error: result.error ?? "Knowledge request failed", retryAfter: result.retryAfter },
      { status: result.status, headers: HEADERS },
    );
  }
  if (result.status === 204) return new NextResponse(null, { status: 204, headers: HEADERS });
  const payload = successKey ? { [successKey]: result.data } : result.data ?? {};
  return NextResponse.json({ ok: true, ...payload }, { status: result.status, headers: HEADERS });
}
