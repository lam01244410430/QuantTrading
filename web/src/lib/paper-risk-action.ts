import { cookies } from "next/headers";
import { NextResponse } from "next/server";
import { haltPaperTrading, resumePaperTrading, SESSION_COOKIE_NAME } from "./backend";
import { isSecureRequest, verifySameOrigin } from "./csrf";

export async function paperRiskAction(request: Request, action: "halt" | "resume") {
  const csrf = verifySameOrigin(request);
  const noStore = { "Cache-Control": "no-store" };
  if (!csrf.ok) return NextResponse.json({ ok: false, error: csrf.reason }, { status: 403, headers: noStore });
  const token = (await cookies()).get(SESSION_COOKIE_NAME)?.value;
  if (!token) return NextResponse.json({ ok: false, error: "Unauthorized" }, { status: 401, headers: noStore });
  const result = action === "halt" ? await haltPaperTrading(token) : await resumePaperTrading(token);
  if (result.status === 401) {
    const response = NextResponse.json({ ok: false, error: "Unauthorized" }, { status: 401, headers: noStore });
    response.cookies.set({
      name: SESSION_COOKIE_NAME, value: "", httpOnly: true, sameSite: "lax",
      secure: isSecureRequest(request), path: "/", maxAge: 0,
    });
    return response;
  }
  if (!result.ok || !result.data) return NextResponse.json(
    { ok: false, error: result.error ?? "Risk action failed" }, { status: result.status, headers: noStore },
  );
  return NextResponse.json({ ok: true, risk: result.data }, { headers: noStore });
}
