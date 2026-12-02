"use client";

import { Languages } from "lucide-react";

import { useI18n } from "@/components/locale-provider";
import { LOCALES, LOCALE_LABELS, resolveLocale } from "@/lib/i18n/locales";
import { cn } from "@/lib/utils";

export function LanguageSwitcher({ className }: { className?: string }) {
  const { locale, setLocale, t } = useI18n();
  return (
    <label className={cn("inline-flex items-center gap-1.5 text-meta", className)}>
      <Languages className="h-3.5 w-3.5" aria-hidden="true" />
      <span className="sr-only">{t("common.language")}</span>
      <select
        aria-label={t("common.language")}
        value={locale}
        onChange={(event) => setLocale(resolveLocale(event.target.value))}
        className="rounded border border-current/30 bg-transparent px-1.5 py-1 text-meta text-inherit focus:outline-none focus-visible:ring-2 focus-visible:ring-accent"
      >
        {LOCALES.map((code) => (
          <option key={code} value={code} className="text-black">
            {LOCALE_LABELS[code]}
          </option>
        ))}
      </select>
    </label>
  );
}
