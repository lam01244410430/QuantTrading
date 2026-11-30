import { readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";

describe("paper desk order refresh", () => {
  it("loads all open orders separately from recent order history", () => {
    const component = readFileSync(
      path.join(__dirname, "../src/components/paper-trading-desk.tsx"),
      "utf8"
    );
    expect(component).toContain('fetch("/api/paper/orders?status=open&limit=100"');
    expect(component).toContain('fetch("/api/paper/orders?limit=50"');
  });
});
