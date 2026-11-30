import { cookies } from "next/headers";
import { NextResponse } from "next/server";
import { fetchPaperAccount, SESSION_COOKIE_NAME } from "@/lib/backend";
import { isSecureRequest } from "@/lib/csrf";

const NO_STORE_HEADERS = { "Cache-Control": "no-store" };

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

export async function GET(request: Request) {
  const cookieStore = await cookies();
  const token = cookieStore.get(SESSION_COOKIE_NAME)?.value;
  if (!token) {
    return NextResponse.json(
      { ok: false, error: "Unauthorized" },
      { status: 401, headers: NO_STORE_HEADERS }
    );
  }
  const result = await fetchPaperAccount(token);
  if (result.status === 401) return unauthorizedResponse(request);
  if (!result.ok || !result.data) {
    return NextResponse.json(
      { ok: false, error: result.error ?? "Failed to load paper account" },
      { status: result.status, headers: NO_STORE_HEADERS }
    );
  }
  return NextResponse.json(
    { ok: true, account: result.data },
    { status: 200, headers: NO_STORE_HEADERS }
  );
}
