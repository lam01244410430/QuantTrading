"use client";

import * as React from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { formatPrice } from "@/lib/format";
import { paperRiskSettingsFromServer, type PaperRiskSettingsValues } from "@/lib/paper-risk-form";
import type { PaperRiskStatus } from "@/lib/types";

export function RiskPanel({ risk, onRisk }: {
  risk: PaperRiskStatus | null;
  onRisk: (value: PaperRiskStatus) => void;
}) {
  const [values, setValues] = React.useState({
    max_order_notional_usdt: risk?.max_order_notional_usdt ?? "5000",
    max_position_pct: risk?.max_position_pct ?? "50",
    daily_loss_limit_usdt: risk?.daily_loss_limit_usdt ?? "500",
  });
  const [dirty, setDirty] = React.useState(false);
  const [confirmHalt, setConfirmHalt] = React.useState(false);
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);
  const maxOrderNotional = risk?.max_order_notional_usdt;
  const maxPosition = risk?.max_position_pct;
  const dailyLossLimit = risk?.daily_loss_limit_usdt;
  React.useEffect(() => {
    if (maxOrderNotional === undefined || maxPosition === undefined || dailyLossLimit === undefined) return;
    const serverValues: PaperRiskSettingsValues = {
      max_order_notional_usdt: maxOrderNotional,
      max_position_pct: maxPosition,
      daily_loss_limit_usdt: dailyLossLimit,
    };
    setValues((current) => paperRiskSettingsFromServer(current, serverValues, dirty));
  }, [maxOrderNotional, maxPosition, dailyLossLimit, dirty]);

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
      if (!response.ok || !payload.risk) { setError(payload.error ?? "Risk settings request failed."); return; }
      onRisk(payload.risk);
      if (method === "PUT") setDirty(false);
      setConfirmHalt(false);
    } catch {
      setError("Network error while updating risk controls.");
    } finally {
      setBusy(false);
    }
  }

  const pnl = Number(risk?.daily_pnl_usdt ?? 0);
  const limit = Number(risk?.daily_loss_limit_usdt ?? 0);
  const used = Math.max(0, -pnl);
  const progress = limit > 0 ? Math.min(100, used / limit * 100) : 0;
  return <section className="space-y-4 p-4" aria-label="Paper trading risk controls">
    {risk?.halted && <div role="status" className="rounded border border-negative bg-negative-bg p-3 text-sm text-negative">
      Trading is halted. Open orders were cancelled.
    </div>}
    <div>
      <div className="mb-1 flex justify-between text-sm">
        <span>Daily PnL</span><span className={pnl < 0 ? "text-negative" : "text-positive"}>
          {formatPrice(risk?.daily_pnl_usdt)} USDT / {formatPrice(risk?.daily_loss_limit_usdt)} USDT loss limit
        </span>
      </div>
      <div className="h-2 overflow-hidden rounded bg-surface-subtle">
        <div className="h-full bg-negative" style={{ width: `${progress}%` }} />
      </div>
      <p className="mt-1 text-xs text-text-muted">Loss remaining: {formatPrice(risk?.daily_loss_remaining_usdt)} USDT</p>
    </div>
    <form className="grid gap-3 sm:grid-cols-3" onSubmit={(event) => {
      event.preventDefault(); void act("/api/paper/risk", "PUT");
    }}>
      {([
        ["max_order_notional_usdt", "Max order (USDT)"],
        ["max_position_pct", "Max position (%)"],
        ["daily_loss_limit_usdt", "Daily loss (USDT)"],
      ] as const).map(([key, label]) => <label key={key} className="space-y-1 text-xs text-text-muted">
        {label}<Input value={values[key]} inputMode="decimal" pattern="[0-9]{1,10}(\.[0-9]{1,8})?"
          onChange={(event) => {
            setDirty(true);
            setValues((old) => ({ ...old, [key]: event.target.value }));
          }} required />
      </label>)}
      <div className="sm:col-span-3"><Button type="submit" disabled={busy}>Save risk limits</Button></div>
    </form>
    {error && <p role="alert" className="text-sm text-negative">{error}</p>}
    <div className="flex flex-wrap gap-2">
      {risk?.halted
        ? <Button type="button" disabled={busy} onClick={() => void act("/api/paper/risk/resume", "POST")}>Tiếp tục giao dịch</Button>
        : confirmHalt
          ? <><Button type="button" variant="destructive" disabled={busy} onClick={() => void act("/api/paper/risk/halt", "POST")}>Xác nhận dừng</Button>
            <Button type="button" variant="outline" onClick={() => setConfirmHalt(false)}>Cancel</Button></>
          : <Button type="button" variant="destructive" onClick={() => setConfirmHalt(true)}>Dừng khẩn cấp</Button>}
    </div>
  </section>;
}
