import { cookies } from "next/headers";
import { NextResponse } from "next/server";
import { cancelPaperOrder, SESSION_COOKIE_NAME } from "@/lib/backend";
import { isSecureRequest, verifySameOrigin } from "@/lib/csrf";

const NO_STORE_HEADERS = { "Cache-Control": "no-store" };
const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

function unauthorizedResponse(request: Request) {
  const response = NextResponse.json(
    { ok: false, error: "Unauthorized" },
    { status: 401, headers: NO_STORE_HEADERS }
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

export async function POST(
  request: Request,
  context: { params: Promise<{ id: string }> }
) {
  const csrf = verifySameOrigin(request);
  if (!csrf.ok) {
    return NextResponse.json(
      { ok: false, error: csrf.reason },
      { status: 403, headers: NO_STORE_HEADERS }
    );
  }
  const cookieStore = await cookies();
  const token = cookieStore.get(SESSION_COOKIE_NAME)?.value;
  if (!token) {
    return NextResponse.json(
      { ok: false, error: "Unauthorized" },
      { status: 401, headers: NO_STORE_HEADERS }
    );
  }
  const { id } = await context.params;
  if (!UUID_RE.test(id)) {
    return NextResponse.json(
      { ok: false, error: "Invalid order id" },
      { status: 400, headers: NO_STORE_HEADERS }
    );
  }
  const result = await cancelPaperOrder(token, id);
  if (result.status === 401) return unauthorizedResponse(request);
  if (!result.ok || !result.data) {
    return NextResponse.json(
      { ok: false, error: result.error ?? "Paper order not found" },
      { status: result.status, headers: NO_STORE_HEADERS }
    );
  }
  return NextResponse.json(
    { ok: true, order: result.data },
    { status: 200, headers: NO_STORE_HEADERS }
  );
}
