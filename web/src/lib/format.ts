type NumericInput = string | number | null | undefined;

function numericValue(value: NumericInput): number | null {
  if (value === null || value === undefined || value === "") return null;
  const number = Number(value);
  return Number.isFinite(number) ? number : null;
}

export function formatPrice(value: NumericInput): string {
  const number = numericValue(value);
  if (number === null) return "—";
  const magnitude = Math.abs(number);
  const maximumFractionDigits = magnitude >= 1000 ? 2 : magnitude >= 1 ? 4 : 6;
  return number.toLocaleString("en-US", {
    minimumFractionDigits: 2,
    maximumFractionDigits,
  });
}

export function formatMoney(value: NumericInput): string {
  const number = numericValue(value);
  if (number === null) return "—";
  return number.toLocaleString("en-US", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
}

export function formatFee(value: NumericInput): string {
  const number = numericValue(value);
  if (number === null) return "—";
  return number.toLocaleString("en-US", { maximumFractionDigits: 8 });
}

export function formatQty(value: NumericInput): string {
  const number = numericValue(value);
  if (number === null) return "—";
  return number.toLocaleString("en-US", { maximumFractionDigits: 8 });
}

export function formatPct(value: NumericInput): string {
  const number = numericValue(value);
  if (number === null) return "—";
  return `${number >= 0 ? "+" : ""}${number.toFixed(2)}%`;
}

export function formatCompact(value: NumericInput): string {
  const number = numericValue(value);
  if (number === null) return "—";
  const magnitude = Math.abs(number);
  const [scale, suffix] = magnitude >= 1_000_000_000
    ? [1_000_000_000, "B"]
    : magnitude >= 1_000_000
      ? [1_000_000, "M"]
      : magnitude >= 1_000
        ? [1_000, "K"]
        : [1, ""];
  if (!suffix) return number.toLocaleString("en-US", { maximumFractionDigits: 2 });
  const scaled = (number / scale).toFixed(2).replace(/\.?0+$/, "");
  return `${scaled}${suffix}`;
}
