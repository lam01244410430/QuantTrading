"use client";

import * as React from "react";
import type { PaperOrderType, PaperSide } from "@/lib/types";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { formatPrice, formatQty } from "@/lib/format";
import { quantityFromBalancePercentage } from "@/lib/order-quantity";
import { useI18n } from "@/components/locale-provider";

export function OrderForm({
  type, quantity, limitPrice, stopPrice, baseAsset, usdtAvailable, baseAvailable, marketPrice,
  submitting, disabled, refreshError, orderError, orderErrorSide, notice,
  onType, onQuantity, onLimitPrice, onStopPrice, onSideSelect, onSubmit,
}: {
  type: PaperOrderType; quantity: string; limitPrice: string; stopPrice: string;
  baseAsset: string; usdtAvailable: string; baseAvailable: string; marketPrice: string;
  submitting: boolean; disabled: boolean; refreshError: string | null; orderError: string | null;
  orderErrorSide?: PaperSide | null;
  notice: string | null; onType: (type: PaperOrderType) => void;
  onSideSelect: (side: PaperSide) => void;
  onQuantity: (value: string) => void; onLimitPrice: (value: string) => void;
  onStopPrice: (value: string) => void;
  onSubmit: (event: React.FormEvent<HTMLFormElement>, side: PaperSide) => void;
}) {
  const referencePrice = type === "MARKET" ? Number(marketPrice) : Number(limitPrice);
  const { t } = useI18n();
  const quantityValue = Number(quantity);
  const hasEstimate = quantity.trim() !== "" && Number.isFinite(quantityValue) &&
    quantityValue > 0 && Number.isFinite(referencePrice) && referencePrice > 0;
  const notional = hasEstimate ? quantityValue * referencePrice : null;
  const fee = notional === null ? null : notional * 0.001;
  const estimatedValue = (side: PaperSide) => {
    if (notional === null || fee === null) return "—";
    const value = side === "BUY" ? notional + fee : notional - fee;
    return `${type === "MARKET" ? "≈ " : ""}${formatPrice(value)} USDT`;
  };
  return <Card>
    <CardHeader><div><CardTitle>{t("order.title")}</CardTitle>
      <CardDescription>{t("order.description")}</CardDescription></div></CardHeader>
    <CardContent>
      <div className="mb-3 grid grid-cols-3 gap-1">
        {(["LIMIT", "MARKET", "STOP_LIMIT"] as const).map((value) => <Button key={value} type="button" size="sm"
          variant={type === value ? "default" : "outline"} onClick={() => onType(value)}>
          {t(`order.type.${value}`)}</Button>)}
      </div>
      <div className="grid grid-cols-2 gap-3">
        {(["BUY", "SELL"] as const).map((side) => {
          const available = side === "BUY" ? usdtAvailable : baseAvailable;
          return <form key={side} className="space-y-3 rounded border border-border p-3"
            onFocus={() => onSideSelect(side)} onSubmit={(event) => onSubmit(event, side)}>
            {type === "STOP_LIMIT" && <label className="block space-y-1 text-xs text-text-muted">
              {t("order.stopUsdt")}
              <Input aria-label={t("order.aria.stop", { side })} value={stopPrice} onChange={(event) => onStopPrice(event.target.value)}
                inputMode="decimal" pattern="[0-9]{1,10}(\.[0-9]{1,8})?" required />
            </label>}
            {type !== "MARKET" && <label className="block space-y-1 text-xs text-text-muted">
              {t("trade.priceUsdt")}
              <Input id={side === "BUY" ? "paper-limit-price" : "paper-limit-price-sell"}
                aria-label={t("order.aria.price", { side })} value={limitPrice}
                onChange={(event) => onLimitPrice(event.target.value)} inputMode="decimal"
                pattern="[0-9]{1,12}(\.[0-9]{1,8})?" placeholder="65000.00" required />
            </label>}
            <label className="block space-y-1 text-xs text-text-muted">
              {t("order.amountAsset", { asset: baseAsset })}
              <Input id={side === "BUY" ? "paper-quantity" : "paper-quantity-sell"}
                aria-label={t("order.aria.amount", { side, asset: baseAsset })} value={quantity}
                onChange={(event) => onQuantity(event.target.value)} inputMode="decimal"
                pattern="[0-9]{1,10}(\.[0-9]{1,8})?" placeholder="0.001" required />
            </label>
            <div className="space-y-1">
              <input aria-label={t("order.aria.percent", { side })} type="range" min="0" max="100" step="25" defaultValue="0"
                className="w-full accent-[var(--accent)]"
                onChange={(event) => {
                  onQuantity(quantityFromBalancePercentage(
                    side,
                    available,
                    referencePrice,
                    Number(event.target.value),
                  ));
                }} />
              <div className="flex justify-between text-[10px] text-text-muted"><span>0%</span><span>25%</span><span>50%</span><span>75%</span><span>100%</span></div>
            </div>
            <div className="space-y-1 border-t border-border pt-2 text-xs">
              <div className="flex justify-between text-text-muted"><span>{t("order.available")}</span><span className="font-mono">{side === "BUY" ? formatPrice(available) : formatQty(available)} {side === "BUY" ? "USDT" : baseAsset}</span></div>
              <div className="flex justify-between"><span>{t("order.total")}</span><span className="font-mono">{estimatedValue(side)}</span></div>
              <div className="flex justify-between text-text-muted"><span>{t("order.feeEstimate")}</span><span className="font-mono">{fee === null ? "—" : `${type === "MARKET" ? "≈ " : ""}${formatPrice(fee)} USDT`}</span></div>
            </div>
            {refreshError && <div role="alert" className="rounded border border-negative/30 bg-negative-bg px-3 py-2 text-xs text-negative">{refreshError}</div>}
            {orderError && (orderErrorSide == null || orderErrorSide === side) &&
              <div role="alert" className="rounded border border-negative/30 bg-negative-bg px-3 py-2 text-xs text-negative">{orderError}</div>}
            {notice && <div role="status" className="rounded border border-positive/30 bg-positive-bg px-3 py-2 text-xs text-positive">{notice}</div>}
            <Button type="submit" className={`w-full ${side === "BUY" ? "border-positive bg-positive text-white" : "border-negative bg-negative text-white"}`}
              disabled={submitting || disabled}>{submitting ? t("common.submitting") : t("order.submit", { side: t(`side.${side}`), asset: baseAsset })}</Button>
          </form>;
        })}
      </div>
    </CardContent>
  </Card>;
}
