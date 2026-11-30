import { describe, expect, it } from "vitest";
import { cn } from "../src/lib/utils";

describe("cn", () => {
  it("keeps design-system font sizes next to text colours", () => {
    expect(cn("text-meta text-text-muted")).toBe("text-meta text-text-muted");
    expect(cn("text-figure", "text-positive")).toBe("text-figure text-positive");
  });

  it("lets a design-system font size override another font size", () => {
    expect(cn("text-sm", "text-meta")).toBe("text-meta");
  });
});
