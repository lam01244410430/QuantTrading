import { cookies } from "next/headers";
import { NextResponse } from "next/server";
import {
  createPaperOrder,
  listPaperOrders,
  SESSION_COOKIE_NAME,
} from "@/lib/backend";
import { isSecureRequest, verifySameOrigin } from "@/lib/csrf";
import { PAPER_SYMBOLS, validatePaperOrder } from "@/lib/paper-contract";
import type { PaperOrderStatus } from "@/lib/types";

const NO_STORE_HEADERS = { "Cache-Control": "no-store" };
const ORDER_STATUSES: ReadonlySet<string> = new Set(["open", "partially_filled", "filled", "cancelled"]);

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
  const url = new URL(request.url);
  const rawStatus = url.searchParams.get("status");
  const symbol = url.searchParams.get("symbol");
  const rawLimit = url.searchParams.get("limit");
  const limit = rawLimit === null ? 50 : Number(rawLimit);
  if (
    (rawStatus !== null && !ORDER_STATUSES.has(rawStatus)) ||
    (symbol !== null && !PAPER_SYMBOLS.some((allowed) => allowed === symbol)) ||
    !Number.isInteger(limit) ||
    limit < 1 ||
    limit > 100
  ) {
    return NextResponse.json(
      { ok: false, error: "Invalid order query" },
      { status: 400, headers: NO_STORE_HEADERS }
    );
  }
  const result = await listPaperOrders(token, {
    status: rawStatus as PaperOrderStatus | undefined,
    symbol: symbol ?? undefined,
    limit,
  });
  if (result.status === 401) return unauthorizedResponse(request);
  if (!result.ok || !result.data) {
    return NextResponse.json(
      { ok: false, error: result.error ?? "Failed to load paper orders" },
      { status: result.status, headers: NO_STORE_HEADERS }
    );
  }
  return NextResponse.json(
    { ok: true, orders: result.data.orders ?? [] },
    { status: 200, headers: NO_STORE_HEADERS }
  );
}

export async function POST(request: Request) {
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
  let body: unknown;
  try {
    body = await request.json();
  } catch {
    return NextResponse.json(
      { ok: false, error: "Request body must be valid JSON" },
      { status: 400, headers: NO_STORE_HEADERS }
    );
  }
  const validation = validatePaperOrder(body);
  if (!validation.valid) {
    return NextResponse.json(
      { ok: false, error: validation.error },
      { status: 422, headers: NO_STORE_HEADERS }
    );
  }
  const result = await createPaperOrder(token, validation.request);
  if (result.status === 401) return unauthorizedResponse(request);
  if (!result.ok || !result.data) {
    return NextResponse.json(
      { ok: false, error: result.error ?? "Paper order failed" },
      { status: result.status, headers: NO_STORE_HEADERS }
    );
  }
  return NextResponse.json(
    { ok: true, order: result.data },
    { status: result.status, headers: NO_STORE_HEADERS }
  );
}
