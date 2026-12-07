import { liveError, proxyLive } from "@/lib/live-route";

export function GET(request: Request) {
  const symbol = new URL(request.url).searchParams.get("symbol");
  if (!symbol || !/^[A-Z0-9]{2,32}$/.test(symbol)) return liveError("Invalid symbol");
  return proxyLive(request, `/live/activity?symbol=${symbol}`, "result");
}
