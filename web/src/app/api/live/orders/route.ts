import { validateLiveOrder } from "@/lib/live-contract";
import { liveError, proxyLive, readJson } from "@/lib/live-route";

export function GET(request: Request) {
  const raw = new URL(request.url).searchParams.get("limit");
  const limit = raw === null ? 50 : Number(raw);
  if (!Number.isInteger(limit) || limit < 1 || limit > 100) return liveError("Invalid order query");
  return proxyLive(request, `/live/orders?limit=${limit}`, "result");
}

export async function POST(request: Request) {
  const parsed = await readJson(request);
  if (!parsed.ok) return liveError("Invalid exchange order");
  const validated = validateLiveOrder(parsed.body);
  if (!validated.valid) return liveError(validated.error, 422);
  return proxyLive(request, "/live/orders", "order", "POST", validated.request);
}
