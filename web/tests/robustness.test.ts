import { describe, expect, it } from "vitest";
import { robustnessVerdict } from "@/components/robustness";
import type { Robustness } from "@/lib/types";

const report = (sharpe_low: string, sharpe_high: string) => ({ sharpe_low, sharpe_high }) as Robustness;

describe("robustness verdict", () => {
  it.each([
    ["0.2100", "1.9000", "good"],
    ["-0.4000", "1.2000", "unclear"],
    ["0.0000", "1.2000", "unclear"],
    ["-2.0000", "-0.1000", "bad"],
  ])("%s to %s is %s", (low, high, verdict) => {
    expect(robustnessVerdict(report(low, high))).toBe(verdict);
  });
});
