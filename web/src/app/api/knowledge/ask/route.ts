import { knowledgeError, proxyKnowledge } from "@/lib/knowledge-route";
import { validateKnowledgeAsk } from "@/lib/knowledge-contract";

export async function POST(request: Request) {
  let input: unknown;
  try {
    input = await request.json();
  } catch {
    return knowledgeError("Invalid JSON", 400);
  }
  const validated = validateKnowledgeAsk(input);
  if (!validated.valid) return knowledgeError(validated.error, 422);
  return proxyKnowledge(request, "/api/v1/knowledge/ask", "POST", validated.request, undefined, 60_000);
}
