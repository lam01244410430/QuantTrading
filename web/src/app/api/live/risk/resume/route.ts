import { proxyLive } from "@/lib/live-route";

export function POST(request: Request) {
  return proxyLive(request, "/live/risk/resume", "risk", "POST");
}
