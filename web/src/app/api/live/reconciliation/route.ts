import { proxyLive } from "@/lib/live-route";

export function GET(request: Request) {
  return proxyLive(request, "/live/reconciliation", "result");
}
