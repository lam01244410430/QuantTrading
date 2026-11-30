import { describe, expect, it } from "vitest";
import { askRowsForDisplay } from "@/lib/order-book";

describe("order-book depth rows", () => {
  it("accumulates asks from the best price before reversing them for display", () => {
    const rows = askRowsForDisplay([
      ["100", "2"],
      ["101", "3"],
      ["102", "4"],
    ]);

    expect(rows.map(({ row, cumulative }) => [row[0], cumulative])).toEqual([
      ["102", 9],
      ["101", 5],
      ["100", 2],
    ]);
    expect(rows.at(-1)?.cumulative).toBe(Number(rows.at(-1)?.row[1]));
  });
});
