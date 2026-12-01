export interface KnowledgeSourceRequest {
  url: string;
}

export interface KnowledgeAskRequest {
  question: string;
}

type Validation<T> = { valid: true; request: T } | { valid: false; error: string };

function record(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function validateKnowledgeSource(input: unknown): Validation<KnowledgeSourceRequest> {
  if (!record(input) || Object.keys(input).some((key) => key !== "url")) {
    return { valid: false, error: "Invalid source request" };
  }
  if (typeof input.url !== "string" || input.url.length < 1 || input.url.length > 2048) {
    return { valid: false, error: "Enter an HTTPS URL up to 2048 characters" };
  }
  try {
    const url = new URL(input.url);
    const hostname = url.hostname.toLowerCase().replace(/^\[|\]$/g, "").replace(/\.$/, "");
    const ipLiteral =
      hostname.includes(":") || /^\d{1,3}(?:\.\d{1,3}){3}$/.test(hostname);
    if (
      url.protocol !== "https:" ||
      !hostname ||
      ipLiteral ||
      hostname === "localhost" ||
      hostname.endsWith(".local") ||
      url.username ||
      url.password
    ) {
      return { valid: false, error: "Enter a public HTTPS URL" };
    }
    url.hash = "";
    return { valid: true, request: { url: url.toString() } };
  } catch {
    return { valid: false, error: "Enter a valid HTTPS URL" };
  }
}

export function validateKnowledgeAsk(input: unknown): Validation<KnowledgeAskRequest> {
  if (
    !record(input) ||
    Object.keys(input).some((key) => key !== "question") ||
    typeof input.question !== "string" ||
    input.question.trim().length < 3 ||
    input.question.trim().length > 1000
  ) {
    return { valid: false, error: "Question must be 3 to 1000 characters" };
  }
  return { valid: true, request: { question: input.question.trim() } };
}

export function isKnowledgeSourceId(value: string): boolean {
  return /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(value);
}
