import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { AnswerWithCitations, knowledgeAnswerText } from "./knowledge-panel";
import { translator } from "@/lib/i18n/translate";

function renderAnswer(answer: string, numbers: number[]) {
  return renderToStaticMarkup(
    <AnswerWithCitations
      answer={answer}
      citations={numbers.map((n) => ({
        n,
        source_id: `source-${n}`,
        url: `https://example.com/${n}`,
        title: `Example ${n}`,
        snippet: "Reference",
      }))}
    />,
  );
}

describe("AnswerWithCitations", () => {
  it("links numbered citations and renders answer text as escaped plain text", () => {
    const markup = renderToStaticMarkup(
      <AnswerWithCitations
        answer={"Read [1]. <script>alert('x')</script> [2]"}
        citations={[
          {
            n: 1,
            source_id: "source-1",
            url: "https://example.com",
            title: "Example",
            snippet: "Reference",
          },
        ]}
      />,
    );
    expect(markup).toMatch(/<a href="#knowledge-citation-1"[^>]*>\[1\]<\/a>/);
    expect(markup).toContain("&lt;script&gt;alert(&#x27;x&#x27;)&lt;/script&gt;");
    expect(markup).toContain("[2]");
    expect(markup).not.toContain("<script>");
  });

  it("links each citation in a spaced group", () => {
    const markup = renderAnswer("[2, 6]", [2, 6]);
    expect(markup.match(/<a\b/g)).toHaveLength(2);
    expect(markup).toMatch(/<a href="#knowledge-citation-2"[^>]*>2<\/a>/);
    expect(markup).toMatch(/<a href="#knowledge-citation-6"[^>]*>6<\/a>/);
    expect(markup.replace(/<[^>]+>/g, "")).toBe("[2, 6]");
  });

  it("links each citation in a compact group", () => {
    const markup = renderAnswer("[1,4,5]", [1, 4, 5]);
    expect(markup.match(/<a\b/g)).toHaveLength(3);
    expect(markup.replace(/<[^>]+>/g, "")).toBe("[1,4,5]");
  });

  it("leaves unmatched numbers in a group as plain text", () => {
    const markup = renderAnswer("[1,4,5]", [1, 4]);
    expect(markup.match(/<a\b/g)).toHaveLength(2);
    expect(markup).not.toContain('href="#knowledge-citation-5"');
    expect(markup.replace(/<[^>]+>/g, "")).toBe("[1,4,5]");
  });

  it.each(["en", "vi", "zh"] as const)("localizes the no-source answer for %s", (locale) => {
    const t = translator(locale);
    expect(knowledgeAnswerText("Chưa có kiến thức phù hợp trong thư viện.", [], t)).toBe(t("kb.noContext"));
  });
});
