import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { OrderForm } from "./order-form";

describe("OrderForm", () => {
  it("shows the daily-loss warning only on the Buy form", () => {
    const markup = renderToStaticMarkup(
      <OrderForm
        type="MARKET"
        quantity=""
        limitPrice=""
        stopPrice=""
        baseAsset="BTC"
        usdtAvailable="100"
        baseAvailable="0"
        marketPrice="100"
        submitting={false}
        disabled={false}
        refreshError={null}
        orderError="Daily loss limit reached."
        orderErrorSide="BUY"
        notice={null}
        onType={() => {}}
        onQuantity={() => {}}
        onLimitPrice={() => {}}
        onStopPrice={() => {}}
        onSideSelect={() => {}}
        onSubmit={() => {}}
      />,
    );
    const [buyForm, sellForm] = markup.split("</form>");
    expect(buyForm).toContain("Daily loss limit reached.");
    expect(sellForm).not.toContain("Daily loss limit reached.");
  });
});
