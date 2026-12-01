import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { AnswerWithCitations } from "./knowledge-panel";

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
    expect(markup).toContain('href="#knowledge-citation-1">[1]</a>');
    expect(markup).toContain("&lt;script&gt;alert(&#x27;x&#x27;)&lt;/script&gt;");
    expect(markup).toContain("[2]");
    expect(markup).not.toContain("<script>");
  });
});
