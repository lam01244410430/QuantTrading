import { DATE_LOCALE, type Locale } from "@/lib/i18n/locales";

type NumericInput = string | number | null | undefined;

export function formatUtcSeconds(
  ts: number | null | undefined,
  interval: string
): string {
  if (ts === null || ts === undefined) return "-";
  const date = new Date(ts * 1000);
  if (Number.isNaN(date.getTime())) return String(ts);
  const iso = date.toISOString();
  return interval === "1d"
    ? iso.slice(0, 10)
    : `${iso.slice(0, 10)} ${iso.slice(11, 16)}`;
}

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

function toDate(value: string | number | null | undefined): Date | null {
  if (value === null || value === undefined || value === "") return null;
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? null : date;
}

export function formatDateTime(value: string | number | null | undefined, locale: Locale): string {
  return toDate(value)?.toLocaleString(DATE_LOCALE[locale], { hour12: false }) ?? "—";
}

export function formatTime(value: string | number | null | undefined, locale: Locale): string {
  return toDate(value)?.toLocaleTimeString(DATE_LOCALE[locale], { hour12: false }) ?? "—";
}
