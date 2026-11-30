import type { PaperSide } from "@/lib/types";

function normalizeQuantity(value: string): string {
  const normalized = value.includes(".")
    ? value.replace(/0+$/, "").replace(/\.$/, "")
    : value;
  return /^0+(?:\.0*)?$/.test(normalized) ? "" : normalized;
}

export function quantityFromBalancePercentage(
  side: PaperSide,
  availableBalance: string | number,
  referencePrice: string | number,
  percentage: number,
): string {
  if (side === "SELL" && percentage === 100) {
    return normalizeQuantity(String(availableBalance));
  }

  const balance = Number(availableBalance) * percentage / 100;
  const price = Number(referencePrice);
  if (!Number.isFinite(balance) || balance <= 0) return "";

  let quantity = side === "BUY"
    ? Number.isFinite(price) && price > 0 ? balance / (price * 1.001) : 0
    : balance;
  if (!Number.isFinite(quantity) || quantity <= 0) return "";

  quantity = Math.floor(quantity * 1e8 + 1e-6) / 1e8;
  if (side === "BUY" && quantity * price * 1.001 > balance) {
    quantity = Math.max(0, quantity - 1e-8);
  }
  if (quantity <= 0) return "";

  return normalizeQuantity(quantity.toFixed(8));
}
