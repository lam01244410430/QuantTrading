import { proxyKnowledge } from "@/lib/knowledge-route";

export async function GET(request: Request) {
  return proxyKnowledge(request, "/api/v1/ops/alerts", "GET", undefined, "report");
}
