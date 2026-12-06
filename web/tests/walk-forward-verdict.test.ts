import { describe, expect, it } from "vitest";
import { walkForwardVerdict } from "@/components/walk-forward";
import { translator } from "@/lib/i18n/translate";
import type { WalkForwardReport } from "@/lib/types";

function report(inSample: string, efficiency: string | null): WalkForwardReport {
  return {
    in_sample_sharpe: inSample,
    out_of_sample_sharpe: "0.8",
    efficiency,
    profitable_folds: 2,
    folds: [{}, {}],
  } as WalkForwardReport;
}

describe("walk-forward verdict messaging", () => {
  it("does not call a weak run overfitted without positive in-sample Sharpe", () => {
    const result = walkForwardVerdict(report("0", null));

    expect(result.outcome).toBe("weak");
    expect(result.message).toBe("wf.verdict.weakNoInSample");
    expect(translator("en")(result.message)).not.toContain("overfitted");
  });

  it("keeps the overfit warning when positive in-sample results are much stronger", () => {
    const result = walkForwardVerdict(report("1", "0.2"));

    expect(result.outcome).toBe("weak");
    expect(result.message).toBe("wf.verdict.weak");
    expect(translator("en")(result.message)).toContain("overfitted");
  });
});
