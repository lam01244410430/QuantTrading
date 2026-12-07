import { readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";

describe("paper desk order refresh", () => {
  it("loads open orders and recent order history separately for the chart symbol", () => {
    const component = readFileSync(
      path.join(__dirname, "../src/components/paper-trading-desk.tsx"),
      "utf8"
    );
    expect(component).toContain('fetch(`/api/paper/orders?status=open&limit=100&symbol=${encodeURIComponent(symbol)}`');
    expect(component).toContain('fetch(`/api/paper/orders?limit=50&symbol=${encodeURIComponent(symbol)}`');
  });

  it("keeps order feedback isolated from refresh errors and clears it on edits", () => {
    const component = readFileSync(
      path.join(__dirname, "../src/components/paper-trading-desk.tsx"),
      "utf8"
    );
    const orderForm = readFileSync(
      path.join(__dirname, "../src/components/trade/order-form.tsx"),
      "utf8"
    );
    const refresh = component.match(
      /const refresh = React\.useCallback\([\s\S]*?}, \[interval, router, symbol\]\);/
    )?.[0];

    expect(component).toContain("const [refreshErrorMessage, setRefreshErrorMessage]");
    expect(component).toContain("const [orderErrorMessage, setOrderErrorMessage]");
    expect(refresh).toContain("setRefreshErrorMessage");
    expect(refresh).not.toContain("setOrderErrorMessage");
    expect(refresh).not.toContain("clearOrderFeedback");
    for (const [field, setter] of [
      ["onType", "setOrderType"], ["onQuantity", "setQuantity"],
      ["onLimitPrice", "setLimitPrice"], ["onStopPrice", "setStopPrice"],
    ]) {
      expect(orderForm).toContain(field);
      expect(component).toContain(`clearOrderFeedback(); ${setter}`);
    }
    expect(orderForm).toContain("onFocus={() => onSideSelect(side)}");
    expect(component).toContain("onSideSelect={() => clearOrderFeedback()}");
  });
});
