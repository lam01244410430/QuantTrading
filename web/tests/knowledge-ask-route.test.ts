import { beforeEach, describe, expect, it, vi } from "vitest";
import { proxyKnowledge } from "@/lib/knowledge-route";
import { POST } from "@/app/api/knowledge/ask/route";

vi.mock("@/lib/knowledge-route", () => ({
  knowledgeError: vi.fn(),
  proxyKnowledge: vi.fn(),
}));

describe("Knowledge ask route", () => {
  beforeEach(() => {
    vi.mocked(proxyKnowledge).mockResolvedValue(new Response(null, { status: 200 }) as never);
  });

  it("uses a 60-second backend timeout", async () => {
    const request = new Request("http://localhost/api/knowledge/ask", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question: "What does this source explain?" }),
    });
    await POST(request);

    expect(proxyKnowledge).toHaveBeenCalledWith(
      request,
      "/api/v1/knowledge/ask",
      "POST",
      { question: "What does this source explain?" },
      undefined,
      60_000,
    );
  });
});
