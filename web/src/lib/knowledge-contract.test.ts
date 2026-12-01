import { describe, expect, it } from "vitest";
import {
  isKnowledgeSourceId,
  validateKnowledgeAsk,
  validateKnowledgeSource,
} from "./knowledge-contract";

describe("knowledge BFF validators", () => {
  it("normalizes HTTPS sources by removing fragments", () => {
    expect(validateKnowledgeSource({ url: "https://example.com/research#top" })).toEqual({
      valid: true,
      request: { url: "https://example.com/research" },
    });
  });

  it.each([
    { url: "http://example.com" },
    { url: "https://127.0.0.1" },
    { url: "https://[::1]" },
    { url: "https://localhost" },
    { url: "https://private.local" },
    { url: "https://example.com", extra: true },
  ])("rejects unsafe or extra-field source requests", (input) => {
    expect(validateKnowledgeSource(input).valid).toBe(false);
  });

  it("validates and trims bounded questions", () => {
    expect(validateKnowledgeAsk({ question: "  What is risk? " })).toEqual({
      valid: true,
      request: { question: "What is risk?" },
    });
    expect(validateKnowledgeAsk({ question: "ok" }).valid).toBe(false);
    expect(validateKnowledgeAsk({ question: "question", extra: true }).valid).toBe(false);
  });

  it("validates source ids before proxying mutations", () => {
    expect(isKnowledgeSourceId("123e4567-e89b-12d3-a456-426614174000")).toBe(true);
    expect(isKnowledgeSourceId("not-a-uuid")).toBe(false);
  });
});
