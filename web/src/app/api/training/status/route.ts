import { knowledgeError, proxyKnowledge } from "@/lib/knowledge-route";

export function GET(request: Request) {
  const symbol = new URL(request.url).searchParams.get("symbol");
  if (!symbol || !/^[A-Z0-9]{2,32}$/.test(symbol)) return knowledgeError("Invalid symbol");
  return proxyKnowledge(request, `/api/v1/training/status?symbol=${symbol}`, "GET", undefined, "status");
}
