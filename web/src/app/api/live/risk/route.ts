import { validateLiveRisk } from "@/lib/live-contract";
import { liveError, proxyLive, readJson } from "@/lib/live-route";

export function GET(request: Request) {
  return proxyLive(request, "/live/risk", "risk");
}

export async function PUT(request: Request) {
  const parsed = await readJson(request);
  if (!parsed.ok) return liveError("Invalid exchange risk settings");
  const validated = validateLiveRisk(parsed.body);
  if (!validated.valid) return liveError(validated.error, 422);
  return proxyLive(request, "/live/risk", "risk", "PUT", validated.request);
}
