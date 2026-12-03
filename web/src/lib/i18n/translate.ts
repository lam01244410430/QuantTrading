import { en, type MessageKey } from "./messages/en";
import { vi } from "./messages/vi";
import { zh } from "./messages/zh";
import type { Locale } from "./locales";
import { SERVER_ERROR_KEYS } from "./server-errors";

export type { MessageKey };
export type MessageParams = Record<string, string | number>;
export type Translate = (key: MessageKey, params?: MessageParams) => string;

export const MESSAGES: Record<Locale, Record<MessageKey, string>> = { en, vi, zh };

export function translate(locale: Locale, key: MessageKey, params?: MessageParams): string {
  const template = MESSAGES[locale][key] ?? en[key];
  if (!params) return template;
  return template.replace(/\{(\w+)\}/g, (match, name: string) =>
    name in params ? String(params[name]) : match,
  );
}

export function translator(locale: Locale): Translate {
  return (key, params) => translate(locale, key, params);
}

export function tStatus(t: Translate, value: string): string {
  const key = `status.${value}`;
  return key in en ? t(key as MessageKey) : value;
}

/** Translates an English error text sent by the server; unknown texts pass through. */
export function tError(t: Translate, text: string): string {
  const key = Object.hasOwn(SERVER_ERROR_KEYS, text) ? SERVER_ERROR_KEYS[text] : undefined;
  return key ? t(key) : text;
}
