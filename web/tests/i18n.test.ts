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

  it("localizes every decay monitor status and the monitor action", () => {
    const keys = [
      "bots.monitor.button",
      "bots.monitor.status.ok",
      "bots.monitor.status.decay",
      "bots.monitor.status.insufficient_data",
      "bots.monitor.status.no_research",
      "bots.monitor.status.unsupported",
      "bots.monitor.hedgeActions",
      "bots.monitor.hedge",
    ] as const;
    for (const locale of ["en", "vi", "zh"] as const) {
      for (const key of keys) expect(translate(locale, key)).not.toBe(key);
    }
  });

  it("localizes execution-cost calibration hints and apply action", () => {
    const values = { fills: 42, days: 90, fee: "0.00100000", mean: "5.20", p90: "12.50" };
    expect(translate("vi", "backtest.executionCostMeasured", values)).toBe(
      "Đo từ 42 lệnh paper đã khớp (90 ngày): phí 0.00100000, trượt giá TB 5.20 bps (p90 12.50)",
    );
    expect(translate("vi", "backtest.executionCostInsufficient", { fills: 12, min: 30 })).toBe(
      "Chưa đủ mẫu để hiệu chỉnh (12/30 lệnh paper)",
    );
    for (const locale of ["en", "vi", "zh"] as const) {
      expect(translate(locale, "backtest.executionCostApply")).not.toBe("backtest.executionCostApply");
    }
  });

  it("localizes paper order errors and keeps English by default", () => {
    expect(paperOrderError(409, "risk_halted")).toMatch(/halted/i);
    expect(paperOrderError(409, "risk_halted", translator("vi"))).toContain("Giao dịch đang bị dừng");
    expect(paperOrderError(500, null, translator("zh"))).toBe("请求失败（500）。");
  });

  it("translates all research approval errors in each locale", () => {
    const codes = [
      "research_required", "research_not_approved", "research_too_few_folds",
      "research_too_few_trades", "research_no_costs", "research_stale", "research_data_gap",
    ];
    for (const locale of LOCALES) {
      for (const code of codes) expect(paperOrderError(409, code, translator(locale))).not.toContain(code);
    }
  });
});

describe("server errors, exchange codes and dates", () => {
  it("translates known server texts and passes unknown ones through", async () => {
    const { tError } = await import("@/lib/i18n/translate");
    const { SERVER_ERROR_KEYS } = await import("@/lib/i18n/server-errors");
    const vi = translator("vi");
    expect(tError(vi, "Invalid username or password.")).toBe("Sai tên đăng nhập hoặc mật khẩu.");
    expect(tError(translator("zh"), "Unauthorized")).toBe("未登录或会话已过期。");
    expect(tError(vi, "upstream exploded: 0x1f")).toBe("upstream exploded: 0x1f");
    expect(tError(vi, "toString")).toBe("toString");
    const en = translator("en");
    for (const [text, key] of Object.entries(SERVER_ERROR_KEYS)) expect(en(key)).toBe(text);
    for (const text of [
      "composite: parameters come from the research run",
      "composite: risk_pct is not supported",
      "composite: paper bots only",
      "composite: research run is required",
    ]) expect(SERVER_ERROR_KEYS[text]).toBeDefined();
  });

  it("translates exchange codes and keeps unknown codes visible", async () => {
    const { liveMessage } = await import("@/lib/live-contract");
    const vi = translator("vi");
    expect(liveMessage("exchange_halt", "x", vi)).toBe("Lệnh sàn đang bị dừng vì sàn lỗi nhiều lần liên tiếp.");
    expect(liveMessage("live_order_cap", "x", translator("zh"))).toContain("20 USDT");
    expect(liveMessage("filter_notional", "x", vi)).toBe("Bị từ chối: filter_notional");
    expect(liveMessage("refused", "x", vi)).toBe("Bị từ chối: refused");
    expect(liveMessage("Invalid exchange order", "x", vi)).toBe("Lệnh sàn không hợp lệ.");
    expect(liveMessage(undefined, "dự phòng", vi)).toBe("dự phòng");
  });

  it("translates exchange notices", async () => {
    const { cancelNotice, haltNotice, sandboxLabel } = await import("@/components/exchange-panel");
    const vi = translator("vi");
    expect(sandboxLabel({ mode: "live", sandbox: "testnet" }, vi)).toBe("Binance mainnet · TIỀN THẬT");
    expect(cancelNotice({ status: "filled", filled_quantity: "1", quantity: "1" }, vi)).toMatch(/không được hủy/);
    expect(haltNotice("Đã dừng.", { cancelled_orders: 1, failed_cancels: 2 }, vi))
      .toBe("Đã dừng. Đã hủy 1 lệnh sàn đang mở. 2 lệnh không hủy được và có thể vẫn đang mở trên sàn.");
  });

  it("formats dates in the selected locale", async () => {
    const { formatDateTime, formatTime } = await import("@/lib/format");
    const iso = "2026-12-03T07:34:10Z";
    const expected = (tag: string) => new Date(iso).toLocaleString(tag, { hour12: false });
    expect(formatDateTime(iso, "vi")).toBe(expected("vi-VN"));
    expect(formatDateTime(iso, "zh")).toBe(expected("zh-CN"));
    expect(formatDateTime(iso, "en")).toBe(expected("en-GB"));
    expect(formatDateTime(iso, "vi")).not.toBe(formatDateTime(iso, "zh"));
    expect(formatTime(Date.parse(iso), "en")).toMatch(/^\d{2}:\d{2}:\d{2}$/);
    expect(formatDateTime(null, "vi")).toBe("—");
    expect(formatDateTime("nope", "vi")).toBe("—");
  });
});
