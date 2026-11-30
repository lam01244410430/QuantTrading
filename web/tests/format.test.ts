import { describe, expect, it } from "vitest";
import {
  formatCompact,
  formatFee,
  formatMoney,
  formatPct,
  formatPrice,
  formatQty,
  formatUtcSeconds,
} from "@/lib/format";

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

  it("formats USDT money to two grouped decimals", () => {
    expect(formatMoney("8844.4638613410942000000")).toBe("8,844.46");
    expect(formatMoney("-1155.5361386589058000000")).toBe("-1,155.54");
    expect(formatMoney("0")).toBe("0.00");
  });

  it("trims per-fill fees to at most eight decimal places", () => {
    expect(formatFee("9.9900095887431000000")).toBe("9.99000959");
    expect(formatFee("0.0000000100")).toBe("0.00000001");
    expect(formatFee("10.00000000")).toBe("10");
  });

  it("shows intraday UTC times but only the date for daily bars", () => {
    const timestamp = Date.UTC(2024, 1, 3, 4, 5) / 1000;
    expect(formatUtcSeconds(timestamp, "1d")).toBe("2024-02-03");
    for (const interval of ["15m", "1h", "4h"]) {
      expect(formatUtcSeconds(timestamp, interval)).toBe("2024-02-03 04:05");
    }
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
