import type { PaperSide } from "@/lib/types";

export function quantityFromBalancePercentage(
  side: PaperSide,
  availableBalance: string | number,
  referencePrice: string | number,
  percentage: number,
): string {
  const balance = Number(availableBalance) * percentage / 100;
  const price = Number(referencePrice);
  if (!Number.isFinite(balance) || balance <= 0) return "";

  let quantity = side === "BUY"
    ? Number.isFinite(price) && price > 0 ? balance / (price * 1.001) : 0
    : balance;
  if (!Number.isFinite(quantity) || quantity <= 0) return "";

  quantity = Math.floor(quantity * 1e8) / 1e8;
  if (side === "BUY" && quantity * price * 1.001 > balance) {
    quantity = Math.max(0, quantity - 1e-8);
  }
  if (quantity <= 0) return "";

  return quantity.toFixed(8).replace(/0+$/, "").replace(/\.$/, "");
}
