import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { MarketCandleChart } from "./trading-charts";

describe("MarketCandleChart", () => {
  it("shows a loading message while the first candle backfill is pending", () => {
    const markup = renderToStaticMarkup(
      <MarketCandleChart
        candles={[]}
        symbol="BTCUSDT"
        interval="1h"
        orders={[]}
        onIntervalChange={() => {}}
      />,
    );
    expect(markup).toContain("Loading candle history; the first backfill can take a moment.");
  });
});
