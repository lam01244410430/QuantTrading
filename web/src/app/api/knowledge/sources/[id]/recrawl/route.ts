import { knowledgeError, proxyKnowledge } from "@/lib/knowledge-route";
import { isKnowledgeSourceId } from "@/lib/knowledge-contract";

export async function POST(request: Request, context: { params: Promise<{ id: string }> }) {
  const { id } = await context.params;
  if (!isKnowledgeSourceId(id)) return knowledgeError("Invalid source id", 400);
  return proxyKnowledge(request, `/api/v1/knowledge/sources/${id}/recrawl`, "POST");
}
