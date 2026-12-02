import { knowledgeError, proxyKnowledge } from "@/lib/knowledge-route";

type Method = "GET" | "POST" | "PUT" | "DELETE";

export const liveError = knowledgeError;

export function proxyLive(request: Request, path: string, key: string, method: Method = "GET", body?: unknown) {
  return proxyKnowledge(request, `/api/v1${path}`, method, body, key);
}

export async function readJson(request: Request): Promise<{ ok: true; body: unknown } | { ok: false }> {
  try {
    return { ok: true, body: await request.json() };
  } catch {
    return { ok: false };
  }
}
