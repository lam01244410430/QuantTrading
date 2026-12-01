import { knowledgeError, proxyKnowledge } from "@/lib/knowledge-route";

export async function GET(request: Request) {
  const rawLimit = new URL(request.url).searchParams.get("limit") ?? "20";
  const limit = Number(rawLimit);
  if (!Number.isInteger(limit) || limit < 1 || limit > 50) {
    return knowledgeError("Limit must be an integer from 1 to 50", 400);
  }
  return proxyKnowledge(request, `/api/v1/knowledge/queries?limit=${limit}`);
}
