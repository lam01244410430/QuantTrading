"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";

export type Position = {
  id: string; symbol: string; setup: string; state: string;
  tick_size: string | null; mark_at: string | null; current_price: string | null;
  unrealized_pnl: string | null; unrealized_pct: string | null;
  details: { entry_time?: string; entry_price?: string; remaining?: string; stop?: string; take?: string };
};
export type Order = { id: string; symbol: string; side: "BUY" | "SELL"; quantity: string | null; price: string | null;
  filled_quantity: string | null; created_at: string; state: "pending" | "settled" | "unfilled" };
export type Fill = { order_id: string; symbol: string; side: "BUY" | "SELL"; quantity: string; price: string; filled_at: string };

export function formatAmount(value?: string | null, digits = 8, signed = false, fixed = false) {
  if (value == null) return "—";
  return new Intl.NumberFormat("vi-VN", {
    maximumFractionDigits: digits, minimumFractionDigits: fixed ? digits : 0,
    signDisplay: signed ? "exceptZero" : "auto",
  }).format(Number(value));
}

export function formatTickPrice(value?: string | null, tick?: string | null) {
  if (value == null) return "—";
  if (!tick || Number(tick) <= 0) return formatAmount(value);
  const step = Number(tick);
  const digits = (tick.split(".")[1] ?? "").replace(/0+$/, "").length;
  return formatAmount(String(Math.round(Number(value) / step) * step), digits, false, true);
}

const timestamp = new Intl.DateTimeFormat("vi-VN", { dateStyle: "short", timeStyle: "medium", timeZone: "UTC" });
const pnlTone = (value: string | null) => Number(value) > 0 ? "text-positive" : Number(value) < 0 ? "text-negative" : "";
const numeric = (value?: string | null) => value == null ? null : Number(value);
const entryTime = (row: Position) => row.details.entry_time ? Date.parse(row.details.entry_time) : null;

const columns = [
  ["Cặp", (row: Position) => row.symbol],
  ["Chiến lược", (row: Position) => row.setup],
  ["Số lượng còn", (row: Position) => numeric(row.details.remaining)],
  ["Giá vào", (row: Position) => numeric(row.details.entry_price)],
  ["Giá hiện tại", (row: Position) => numeric(row.current_price)],
  ["PnL chưa chốt (USDT)", (row: Position) => numeric(row.unrealized_pnl)],
  ["PnL (%)", (row: Position) => numeric(row.unrealized_pct)],
  ["Cắt lỗ", (row: Position) => numeric(row.details.stop)],
  ["Chốt lời", (row: Position) => numeric(row.details.take)],
  ["Thời gian giữ", (row: Position) => entryTime(row) == null ? null : -entryTime(row)!],
] as const;

export function orderPositions(rows: Position[], column: number, descending: boolean) {
  const read = columns[column][1];
  return [...rows].sort((left, right) => {
    const a = read(left), b = read(right);
    if (a == null) return b == null ? 0 : 1;
    if (b == null) return -1;
    const comparison = typeof a === "number" && typeof b === "number" ? a - b : String(a).localeCompare(String(b));
    return descending ? -comparison : comparison;
  });
}

export function priceProgress(price?: string | null, stop?: string, take?: string) {
  if (price == null || stop == null || take == null || Number(take) <= Number(stop)) return null;
  return Math.max(0, Math.min(100, (Number(price) - Number(stop)) / (Number(take) - Number(stop)) * 100));
}

export function TrainingRefresh() {
  const router = useRouter();
  useEffect(() => {
    const timer = window.setInterval(() => router.refresh(), 30_000);
    return () => window.clearInterval(timer);
  }, [router]);
  return null;
}

export function PositionTable({ rows, total, asOf }: { rows: Position[]; total: string | null; asOf: number }) {
  const [sort, setSort] = useState({ column: 0, descending: false });
  const marked = rows.filter((row) => row.unrealized_pnl != null).length;
  const opened = rows.filter((row) => row.state === "open").length;
  return <Card className="min-w-0">
    <CardHeader><CardTitle>Vị thế đang mở</CardTitle></CardHeader>
    {!rows.length ? <CardContent>Không có vị thế mở.</CardContent> : <Table aria-label="Vị thế đang mở">
      <TableHeader><TableRow className="hover:bg-transparent">{columns.map(([label], i) =>
        <TableHead key={label} scope="col" className={i >= 2 ? "text-right" : undefined}
          aria-sort={sort.column === i ? sort.descending ? "descending" : "ascending" : undefined}>
          <button type="button" className="cursor-pointer hover:underline"
            onClick={() => setSort({ column: i, descending: sort.column === i && !sort.descending })}>
            {label}{sort.column === i && (sort.descending ? " ↓" : " ↑")}
          </button>
        </TableHead>)}</TableRow></TableHeader>
      <TableBody>{orderPositions(rows, sort.column, sort.descending).map((row) => {
        const progress = priceProgress(row.current_price, row.details.stop, row.details.take);
        const entry = entryTime(row);
        const minutes = entry == null ? null : Math.max(0, Math.floor((asOf - entry) / 60_000));
        const price = (value?: string | null) => formatTickPrice(value, row.tick_size);
        return <TableRow key={row.id} className="[&>td:nth-child(n+3)]:text-right [&>td:nth-child(n+3)]:font-mono">
          <TableCell className="font-semibold">{row.symbol}</TableCell>
          <TableCell>{row.setup}{row.state === "opening" && <Badge className="ml-2">Đang đối soát</Badge>}</TableCell>
          <TableCell>{formatAmount(row.details.remaining)}</TableCell><TableCell>{price(row.details.entry_price)}</TableCell>
          <TableCell>
            {row.current_price == null && row.mark_at ? <span title={timestamp.format(new Date(row.mark_at)) + " UTC"}>— (giá cũ)</span> : price(row.current_price)}
            {progress != null && <progress className="ml-auto mt-1 block h-1 w-20 accent-[var(--accent)]"
              aria-label="Vị trí giá giữa cắt lỗ và chốt lời" value={progress} max={100} />}
          </TableCell>
          <TableCell className={pnlTone(row.unrealized_pnl)}>{formatAmount(row.unrealized_pnl, 4, true)}</TableCell>
          <TableCell className={pnlTone(row.unrealized_pct)}>{formatAmount(row.unrealized_pct, 2, true)}</TableCell>
          <TableCell>{price(row.details.stop)}</TableCell><TableCell>{price(row.details.take)}</TableCell>
          <TableCell>{minutes === null ? "—" : `${Math.floor(minutes / 60)}g ${minutes % 60}p`}</TableCell>
        </TableRow>;
      })}</TableBody>
      <tfoot className="border-t bg-surface-subtle font-semibold"><tr>
        <TableCell colSpan={5}>Tổng PnL chưa chốt{marked !== opened ? ` (có giá: ${marked}/${opened})` : ""}</TableCell>
        <TableCell className={`text-right font-mono ${pnlTone(total)}`}>{formatAmount(total, 4, true)}</TableCell>
        <TableCell colSpan={4} />
      </tr></tfoot>
    </Table>}
  </Card>;
}

export function Activity({ orders, fills }: { orders: Order[]; fills: Fill[] }) {
  return <div className="grid gap-5 lg:grid-cols-2">{([
    ["Lệnh chờ", "Chưa có lệnh chờ.", orders.map((row) => ({ ...row, time: row.created_at }))],
    ["Khớp gần đây", "Chưa có dữ liệu khớp lệnh.", fills.map((row) => ({ ...row, id: row.order_id, time: row.filled_at }))],
  ] as const).map(([label, empty, rows]) => <Card key={label} className="min-w-0">
    <CardHeader><CardTitle>{label}</CardTitle></CardHeader>
    {!rows.length ? <CardContent>{empty}</CardContent> : <Table aria-label={label}>
      <TableHeader><TableRow className="hover:bg-transparent">{["Cặp", "Chiều", "Số lượng", "Giá", "Thời điểm (UTC)"].map((value, i) =>
        <TableHead key={value} scope="col" className={i >= 2 ? "text-right" : undefined}>{value}</TableHead>)}</TableRow></TableHeader>
      <TableBody>{rows.map((row, i) => <TableRow key={`${row.id}-${i}`} className="[&>td:nth-child(n+3)]:text-right [&>td:nth-child(n+3)]:font-mono">
        <TableCell className="font-semibold">{row.symbol}</TableCell>
        <TableCell><Badge variant={row.side === "BUY" ? "positive" : "negative"}>{row.side === "BUY" ? "Mua" : "Bán"}</Badge></TableCell>
        <TableCell>{formatAmount(row.quantity)}</TableCell><TableCell>{formatAmount(row.price)}</TableCell>
        <TableCell>{timestamp.format(new Date(row.time))}</TableCell>
      </TableRow>)}</TableBody>
    </Table>}
  </Card>)}</div>;
}
