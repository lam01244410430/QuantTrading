import { cookies } from "next/headers";
import { getApiBaseUrl, SESSION_COOKIE_NAME } from "@/lib/backend";

export const dynamic = "force-dynamic";

const HEADERS = { "Cache-Control": "no-store" };

// Proxies the account event stream; the browser never talks to FastAPI directly.
export async function GET(request: Request) {
  const token = (await cookies()).get(SESSION_COOKIE_NAME)?.value;
  if (!token) return Response.json({ ok: false, error: "Unauthorized" }, { status: 401, headers: HEADERS });
  let upstream: Response;
  try {
    upstream = await fetch(`${getApiBaseUrl()}/api/v1/events`, {
      headers: { Accept: "text/event-stream", Authorization: `Bearer ${token}` },
      cache: "no-store",
      signal: request.signal,
    });
  } catch {
    return Response.json({ ok: false, error: "Private backend service is unavailable" }, { status: 503, headers: HEADERS });
  }
  if (!upstream.ok || !upstream.body) {
    const status = upstream.status === 401 ? 401 : 502;
    return Response.json({ ok: false, error: status === 401 ? "Unauthorized" : "Event stream unavailable" }, { status, headers: HEADERS });
  }
  return new Response(upstream.body, {
    status: 200,
    headers: {
      "Content-Type": "text/event-stream; charset=utf-8",
      "Cache-Control": "no-store, no-transform",
      "X-Accel-Buffering": "no",
    },
  });
}
