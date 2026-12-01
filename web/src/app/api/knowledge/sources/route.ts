import { NextResponse } from "next/server";
import { knowledgeError, proxyKnowledge } from "@/lib/knowledge-route";
import { validateKnowledgeSource } from "@/lib/knowledge-contract";

export async function GET(request: Request) {
  return proxyKnowledge(request, "/api/v1/knowledge/sources");
}

export async function POST(request: Request) {
  let input: unknown;
  try {
    input = await request.json();
  } catch {
    return knowledgeError("Invalid JSON", 400);
  }
  const validated = validateKnowledgeSource(input);
  if (!validated.valid) return knowledgeError(validated.error, 422);
  return proxyKnowledge(
    request,
    "/api/v1/knowledge/sources",
    "POST",
    validated.request,
    "source",
  );
}
