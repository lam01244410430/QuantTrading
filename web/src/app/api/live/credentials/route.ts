import { validateLiveCredentials } from "@/lib/live-contract";
import { liveError, proxyLive, readJson } from "@/lib/live-route";

export async function PUT(request: Request) {
  const parsed = await readJson(request);
  if (!parsed.ok) return liveError("Invalid exchange credentials");
  const validated = validateLiveCredentials(parsed.body);
  if (!validated.valid) return liveError(validated.error, 422);
  return proxyLive(request, "/live/credentials", "status", "PUT", validated.request);
}

export function DELETE(request: Request) {
  return proxyLive(request, "/live/credentials", "status", "DELETE");
}
