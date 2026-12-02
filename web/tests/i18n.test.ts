import { describe, expect, it } from "vitest";
import { DEFAULT_LOCALE, LOCALES, resolveLocale } from "@/lib/i18n/locales";
import { MESSAGES, translate, translator, tStatus } from "@/lib/i18n/translate";
import { paperOrderError } from "@/lib/paper-order-errors";

const placeholders = (text: string) => [...text.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort();

describe("i18n", () => {
  it("has every key, non-empty, with matching placeholders in each locale", () => {
    const keys = Object.keys(MESSAGES.en).sort();
    for (const locale of LOCALES) {
      expect(Object.keys(MESSAGES[locale]).sort()).toEqual(keys);
      for (const key of keys as (keyof typeof MESSAGES.en)[]) {
        expect(MESSAGES[locale][key].trim(), `${locale}:${key}`).not.toBe("");
        expect(placeholders(MESSAGES[locale][key]), `${locale}:${key}`).toEqual(
          placeholders(MESSAGES.en[key]),
        );
      }
    }
  });

  it("interpolates parameters and keeps unknown placeholders", () => {
    expect(translate("vi", "login.tooMany", { seconds: 30 })).toBe(
      "Đăng nhập sai quá nhiều lần. Thử lại sau 30 giây.",
    );
    expect(translate("en", "login.tooMany")).toContain("{seconds}");
    expect(translate("zh", "nav.trade")).toBe("交易");
  });

  it("falls back to the default locale for unknown cookie values", () => {
    expect(resolveLocale("zh")).toBe("zh");
    expect(resolveLocale("fr")).toBe(DEFAULT_LOCALE);
    expect(resolveLocale(undefined)).toBe(DEFAULT_LOCALE);
  });

  it("translates known statuses and passes unknown ones through", () => {
    expect(tStatus(translator("vi"), "filled")).toBe("đã khớp");
    expect(tStatus(translator("zh"), "something_new")).toBe("something_new");
  });

  it("localizes paper order errors and keeps English by default", () => {
    expect(paperOrderError(409, "risk_halted")).toMatch(/halted/i);
    expect(paperOrderError(409, "risk_halted", translator("vi"))).toContain("Giao dịch đang bị dừng");
    expect(paperOrderError(500, null, translator("zh"))).toBe("请求失败（500）。");
  });
});
