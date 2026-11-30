import { cookies } from "next/headers";
import { NextResponse } from "next/server";
import { fetchPaperRisk, SESSION_COOKIE_NAME, updatePaperRisk } from "@/lib/backend";
import { isSecureRequest, verifySameOrigin } from "@/lib/csrf";
import { validatePaperRisk } from "@/lib/paper-risk-contract";

const NO_STORE = { "Cache-Control": "no-store" };

function unauthorized(request: Request) {
  const response = NextResponse.json({ ok: false, error: "Unauthorized" }, { status: 401, headers: NO_STORE });
  response.cookies.set({
    name: SESSION_COOKIE_NAME, value: "", httpOnly: true, sameSite: "lax",
    secure: isSecureRequest(request), path: "/", maxAge: 0,
  });
  return response;
}

export async function GET(request: Request) {
  const token = (await cookies()).get(SESSION_COOKIE_NAME)?.value;
  if (!token) return NextResponse.json({ ok: false, error: "Unauthorized" }, { status: 401, headers: NO_STORE });
  const result = await fetchPaperRisk(token);
  if (result.status === 401) return unauthorized(request);
  if (!result.ok || !result.data) return NextResponse.json(
    { ok: false, error: result.error ?? "Failed to load risk status" },
    { status: result.status, headers: NO_STORE },
  );
  return NextResponse.json({ ok: true, risk: result.data }, { headers: NO_STORE });
}

export async function PUT(request: Request) {
  const csrf = verifySameOrigin(request);
  if (!csrf.ok) return NextResponse.json({ ok: false, error: csrf.reason }, { status: 403, headers: NO_STORE });
  const token = (await cookies()).get(SESSION_COOKIE_NAME)?.value;
  if (!token) return NextResponse.json({ ok: false, error: "Unauthorized" }, { status: 401, headers: NO_STORE });
  let input: unknown;
  try { input = await request.json(); } catch {
    return NextResponse.json({ ok: false, error: "Invalid paper risk settings" }, { status: 400, headers: NO_STORE });
  }
  const validated = validatePaperRisk(input);
  if (!validated.valid) return NextResponse.json(
    { ok: false, error: validated.error }, { status: 422, headers: NO_STORE },
  );
  const result = await updatePaperRisk(token, validated.request);
  if (result.status === 401) return unauthorized(request);
  if (!result.ok || !result.data) return NextResponse.json(
    { ok: false, error: result.error ?? "Failed to update risk settings" },
    { status: result.status, headers: NO_STORE },
  );
  return NextResponse.json({ ok: true, risk: result.data }, { headers: NO_STORE });
}
