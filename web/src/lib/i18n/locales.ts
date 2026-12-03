export const LOCALES = ["en", "vi", "zh"] as const;
export type Locale = (typeof LOCALES)[number];

export const DEFAULT_LOCALE: Locale = "en";
export const LOCALE_COOKIE = "qt_locale";

export const LOCALE_LABELS: Record<Locale, string> = {
  en: "English",
  vi: "Tiếng Việt",
  zh: "中文",
};

export const HTML_LANG: Record<Locale, string> = {
  en: "en",
  vi: "vi",
  zh: "zh-CN",
};

export function isLocale(value: unknown): value is Locale {
  return typeof value === "string" && (LOCALES as readonly string[]).includes(value);
}

export function resolveLocale(value: unknown): Locale {
  return isLocale(value) ? value : DEFAULT_LOCALE;
}

/** Locale tags for dates and times. Numbers stay in the dot-decimal form the inputs accept. */
export const DATE_LOCALE: Record<Locale, string> = {
  en: "en-GB",
  vi: "vi-VN",
  zh: "zh-CN",
};
