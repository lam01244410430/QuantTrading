"use client";

import * as React from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { formatPrice } from "@/lib/format";
import { paperRiskSettingsFromServer, type PaperRiskSettingsDirty, type PaperRiskSettingsValues } from "@/lib/paper-risk-form";
import type { PaperRiskStatus } from "@/lib/types";
import { useI18n } from "@/components/locale-provider";
import { tError } from "@/lib/i18n/translate";

export function RiskPanel({ risk, onRisk }: {
  risk: PaperRiskStatus | null;
  onRisk: (value: PaperRiskStatus) => void;
}) {
  const [values, setValues] = React.useState({
    max_order_notional_usdt: risk?.max_order_notional_usdt ?? "5000",
    max_position_pct: risk?.max_position_pct ?? "50",
    daily_loss_limit_usdt: risk?.daily_loss_limit_usdt ?? "500",
    max_hedge_margin_pct: risk?.max_hedge_margin_pct ?? "25",
  });
  const [dirty, setDirty] = React.useState<PaperRiskSettingsDirty>({});
  const [confirmHalt, setConfirmHalt] = React.useState(false);
  const [busy, setBusy] = React.useState(false);
  const { t } = useI18n();
  const [error, setError] = React.useState<string | null>(null);
  const maxOrderNotional = risk?.max_order_notional_usdt;
  const maxPosition = risk?.max_position_pct;
  const dailyLossLimit = risk?.daily_loss_limit_usdt;
  const maxHedgeMargin = risk?.max_hedge_margin_pct;
  React.useEffect(() => {
    if (maxOrderNotional === undefined || maxPosition === undefined || dailyLossLimit === undefined || maxHedgeMargin === undefined) return;
    const serverValues: PaperRiskSettingsValues = {
      max_order_notional_usdt: maxOrderNotional,
      max_position_pct: maxPosition,
      daily_loss_limit_usdt: dailyLossLimit,
      max_hedge_margin_pct: maxHedgeMargin,
    };
    setValues((current) => paperRiskSettingsFromServer(current, serverValues, dirty));
  }, [maxOrderNotional, maxPosition, dailyLossLimit, maxHedgeMargin, dirty]);

  async function act(path: string, method: "PUT" | "POST") {
    setBusy(true); setError(null);
    try {
      const response = await fetch(path, {
        method,
        headers: method === "PUT" ? { "Content-Type": "application/json" } : undefined,
        body: method === "PUT" ? JSON.stringify(values) : undefined,
      });
      const payload = await response.json().catch(() => ({})) as { risk?: PaperRiskStatus; error?: string };
      if (response.status === 401) { window.location.reload(); return; }
      if (!response.ok || !payload.risk) { setError(payload.error ? tError(t, payload.error) : t("risk.err.request")); return; }
      onRisk(payload.risk);
      if (method === "PUT") setDirty({});
      setConfirmHalt(false);
    } catch {
      setError(t("risk.err.network"));
    } finally {
      setBusy(false);
    }
  }

  const pnl = Number(risk?.daily_pnl_usdt ?? 0);
  const limit = Number(risk?.daily_loss_limit_usdt ?? 0);
  const used = Math.max(0, -pnl);
  const progress = limit > 0 ? Math.min(100, used / limit * 100) : 0;
  return <section className="space-y-4 p-4" aria-label={t("risk.aria")}>
    {risk?.halted && <div role="status" className="rounded border border-negative bg-negative-bg p-3 text-sm text-negative">
      {t("risk.halted")}
    </div>}
    <div>
      <div className="mb-1 flex justify-between text-sm">
        <span>{t("risk.dailyPnl")}</span><span className={pnl < 0 ? "text-negative" : "text-positive"}>
          {t("risk.pnlVsLimit", { pnl: formatPrice(risk?.daily_pnl_usdt), limit: formatPrice(risk?.daily_loss_limit_usdt) })}
        </span>
      </div>
      <div className="h-2 overflow-hidden rounded bg-surface-subtle">
        <div className="h-full bg-negative" style={{ width: `${progress}%` }} />
      </div>
      <p className="mt-1 text-xs text-text-muted">{t("risk.remaining", { amount: formatPrice(risk?.daily_loss_remaining_usdt) })}</p>
    </div>
    <div className="flex justify-between text-sm">
      <span>{t("risk.hedgeMargin")}</span>
      <span>{formatPrice(risk?.hedge_margin_usdt)} / {formatPrice(risk?.hedge_margin_pct)}%</span>
    </div>
    <form className="grid gap-3 sm:grid-cols-3" onSubmit={(event) => {
      event.preventDefault(); void act("/api/paper/risk", "PUT");
    }}>
      {([
        ["max_order_notional_usdt", t("risk.maxOrder")],
        ["max_position_pct", t("risk.maxPosition")],
        ["daily_loss_limit_usdt", t("risk.dailyLoss")],
        ["max_hedge_margin_pct", t("risk.maxHedgeMargin")],
      ] as [keyof PaperRiskSettingsValues, string][]).map(([key, label]) => <label key={key} className="space-y-1 text-xs text-text-muted">
        {label}<Input value={values[key]} inputMode="decimal" pattern="[0-9]{1,10}(\.[0-9]{1,8})?"
          onChange={(event) => {
            setDirty((old) => ({ ...old, [key]: true }));
            setValues((old) => ({ ...old, [key]: event.target.value }));
          }} required />
      </label>)}
      <div className="sm:col-span-3"><Button type="submit" disabled={busy}>{t("risk.save")}</Button></div>
    </form>
    {error && <p role="alert" className="text-sm text-negative">{error}</p>}
    <div className="flex flex-wrap gap-2">
      {risk?.halted
        ? <Button type="button" disabled={busy} onClick={() => void act("/api/paper/risk/resume", "POST")}>{t("risk.resume")}</Button>
        : confirmHalt
          ? <><Button type="button" variant="destructive" disabled={busy} onClick={() => void act("/api/paper/risk/halt", "POST")}>{t("risk.confirmHalt")}</Button>
            <Button type="button" variant="outline" onClick={() => setConfirmHalt(false)}>{t("common.cancel")}</Button></>
          : <Button type="button" variant="destructive" onClick={() => setConfirmHalt(true)}>{t("risk.halt")}</Button>}
    </div>
  </section>;
}
