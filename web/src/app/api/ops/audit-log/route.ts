import { knowledgeError, proxyKnowledge } from "@/lib/knowledge-route";

function integerParam(value: string | null, name: string, minimum: number, maximum: number) {
  if (value === null) return null;
  const parsed = Number(value);
  if (!Number.isInteger(parsed) || parsed < minimum || parsed > maximum) {
    throw new Error(`${name} must be an integer from ${minimum} to ${maximum}`);
  }
  return parsed;
}

export async function GET(request: Request) {
  const search = new URL(request.url).searchParams;
  let suffix: string;
  try {
    const limit = integerParam(search.get("limit"), "limit", 1, 200);
    const beforeId = integerParam(search.get("before_id"), "before_id", 1, Number.MAX_SAFE_INTEGER);
    const action = search.get("action");
    if (action !== null && !/^[a-z0-9_.-]{1,48}$/.test(action)) {
      throw new Error("Invalid action");
    }
    const query = new URLSearchParams();
    if (limit !== null) query.set("limit", String(limit));
    if (beforeId !== null) query.set("before_id", String(beforeId));
    if (action !== null) query.set("action", action);
    suffix = query.size > 0 ? `?${query}` : "";
  } catch (error) {
    return knowledgeError(error instanceof Error ? error.message : "Invalid audit query", 400);
  }
  return proxyKnowledge(request, `/api/v1/ops/audit-log${suffix}`);
}
