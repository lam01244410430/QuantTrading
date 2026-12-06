import { validatePasswordConfirmation } from "@/lib/live-contract";
import { liveError, proxyLive, readJson } from "@/lib/live-route";

export async function POST(request: Request) {
  const parsed = await readJson(request);
  const validated = validatePasswordConfirmation(parsed.ok ? parsed.body : {});
  if (!validated.valid) return liveError(validated.error, 422);
  return proxyLive(request, "/ops/trading-resume", "controls", "POST", validated.request);
}
