import { describe, expect, it } from "vitest";
import { formatCompact, formatPct, formatPrice, formatQty } from "@/lib/format";

describe("trade number formatting", () => {
  it("formats prices with scale-aware decimals and grouping", () => {
    expect(formatPrice("59474.00000000")).toBe("59,474.00");
    expect(formatPrice("0.93630000")).toBe("0.9363");
    expect(formatPrice("1.2")).toBe("1.20");
    expect(formatPrice("12.34567")).toBe("12.3457");
  });

  it("trims quantity zeros while retaining up to eight decimal places", () => {
    expect(formatQty("1000.50000000")).toBe("1,000.5");
    expect(formatQty("0.00000001")).toBe("0.00000001");
  });

  it("formats percentages to two signed decimals", () => {
    expect(formatPct("-0.85070099")).toBe("-0.85%");
    expect(formatPct("0.4")).toBe("+0.40%");
  });

  it("compacts large volumes", () => {
    expect(formatCompact("1109276490.68")).toBe("1.11B");
    expect(formatCompact("18556.1")).toBe("18.56K");
  });
});
