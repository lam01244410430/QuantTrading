import { proxyLive } from "@/lib/live-route";

export function POST(request: Request) {
  return proxyLive(request, "/ops/trading-halt", "controls", "POST");
}
