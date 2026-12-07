import { cookies } from "next/headers";
import Link from "next/link";
import { redirect } from "next/navigation";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { backendFetch, fetchCurrentAdmin, SESSION_COOKIE_NAME } from "@/lib/backend";
import { Activity, PositionTable, TrainingRefresh, type Position, type Order, type Fill } from "./training-tables";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";

type Trade = {
  id: string;
  symbol: string;
  setup: string;
  state: string;
  created_at: string;
  closed_at: string | null;
  details: {
    entry_price?: string; exit_price?: string; remaining?: string; stop?: string; take?: string;
    net_pnl?: string; net_pct?: string; exit_reason?: string; lesson?: string;
    news?: { mode?: string };
  };
};
type Stat = { trades: number; wins: number; net_pnl: string; weight: string };
type Status = {
  sandbox: "demo" | "testnet" | null;
  status: string;
  updated_at: string | null;
  universe: string[];
  positions: Position[];
  total_unrealized_pnl: string | null;
  pending_orders: Order[];
  recent_fills: Fill[];
  by_symbol: Record<string, Stat>;
  by_setup: Record<string, Stat>;
  news: {
    observed_at: string;
    sentiment: {
      available: boolean; market?: number; coins?: Record<string, number>;
      sources?: { title: string; url: string }[];
    };
  } | null;
};

const statuses: Record<string, string> = {
  disabled: "Đã tắt", keys_missing: "Chưa cấu hình khóa sandbox", waiting: "Đang chờ worker",
  running: "Đang chạy", halted: "Tạm dừng bởi kiểm soát rủi ro", exchange_unavailable: "Không kết nối được sàn",
  account_changed: "Đổi tài khoản khi còn vị thế; bot đã tạm dừng",
};
const exits: Record<string, string> = {
  atr_stop: "Cắt lỗ ATR", atr_take_profit: "Chốt lời ATR", max_holding_time: "Hết thời gian giữ",
  dust: "Số dư dưới mức bán tối thiểu",
};
const number = new Intl.NumberFormat("vi-VN", { maximumFractionDigits: 8 });
const time = new Intl.DateTimeFormat("vi-VN", { dateStyle: "short", timeStyle: "short", timeZone: "UTC" });

function amount(value?: string) {
  return value === undefined ? "—" : number.format(Number(value));
}

function date(value: string | null) {
  return value ? time.format(new Date(value)) + " UTC" : "—";
}

function tone(value: string | undefined, baseline = 0) {
  return Number(value) > baseline ? "text-positive" : Number(value) < baseline ? "text-negative" : "";
}

function Head({ labels }: { labels: string[] }) {
  return <TableHeader><TableRow className="hover:bg-transparent">{labels.map((label, i) =>
    <TableHead key={label} scope="col" className={i ? "text-right" : undefined}>{label}</TableHead>)}</TableRow></TableHeader>;
}

function Stats({ label, rows }: { label: string; rows: Record<string, Stat> }) {
  return <Card className="min-w-0"><CardHeader><CardTitle>{label}</CardTitle></CardHeader>
    {Object.keys(rows).length === 0 ? <CardContent>Chưa đủ dữ liệu.</CardContent> : <Table aria-label={label}>
      <Head labels={["Nhóm", "Lệnh thắng / tổng", "PnL ròng (USDT)", "Trọng số"]} />
      <TableBody>{Object.entries(rows).map(([key, stats]) => <TableRow key={key}>
        <TableCell className="font-medium">{key}</TableCell><TableCell className="text-right font-mono">{stats.wins}/{stats.trades}</TableCell>
        <TableCell className={`text-right font-mono ${tone(stats.net_pnl)}`}>{amount(stats.net_pnl)}</TableCell>
        <TableCell className={`text-right font-mono ${tone(stats.weight, 1)}`}>{amount(stats.weight)}</TableCell>
      </TableRow>)}</TableBody>
    </Table>}
  </Card>;
}

export default async function TrainingPage({ searchParams }: { searchParams: Promise<{ page?: string }> }) {
  const token = (await cookies()).get(SESSION_COOKIE_NAME)?.value;
  const { user } = await fetchCurrentAdmin(token);
  if (!user || !token) redirect("/");
  const pageInput = (await searchParams).page ?? "";
  const page = /^\d{1,5}$/.test(pageInput) ? Math.max(1, Number(pageInput)) : 1;
  const [status, journal] = await Promise.all([
    backendFetch<Status>("/api/v1/training/status", { sessionToken: token }),
    backendFetch<{ lessons: Trade[] }>(`/api/v1/training/lessons?limit=30&offset=${(page - 1) * 30}`, { sessionToken: token }),
  ]);
  const data = status.data;
  const lessons = journal.data?.lessons ?? [];
  const sentiment = data?.news?.sentiment;
  return <div className="min-h-screen bg-[var(--bg)]">
    <header className="bg-[var(--bar)] text-[var(--bar-fg)]">
      <div className="mx-auto flex max-w-[1600px] items-center gap-6 px-6 py-4">
        <Link href="/" className="font-semibold hover:underline">QuantTrading</Link>
        <span>Huấn luyện</span>
      </div>
    </header>
    <main className="mx-auto max-w-[1600px] space-y-5 px-4 py-5">
      <TrainingRefresh />
      <h1 className="text-2xl font-semibold">Bot huấn luyện sandbox</h1>
      <p className="text-[var(--text-muted)]">Chỉ dùng tiền thử nghiệm. Kết quả không phản ánh lợi nhuận trên thị trường thật.</p>
      {!status.ok || !data ? <p role="alert">Không tải được trạng thái huấn luyện.</p> : <>
        <Card><CardHeader>
          <CardTitle>Trạng thái <Badge className="ml-2">{statuses[data.status] ?? data.status}</Badge></CardTitle>
          <CardDescription>{data.sandbox === "demo" ? "Binance Demo Trading" : data.sandbox === "testnet" ? "Binance Spot Testnet" : "Chưa chọn sandbox"} · Cập nhật: {date(data.updated_at)}</CardDescription>
        </CardHeader><CardContent>
          <details>
            <summary className="cursor-pointer">{data.universe.length} cặp USDT đang theo dõi</summary>
            <div className="mt-2 flex flex-wrap gap-1.5">
              {[...new Set([...data.universe, ...data.positions.map(({ symbol }) => symbol)])].map((symbol) =>
                <Badge key={symbol} className={data.positions.some((row) => row.symbol === symbol)
                  ? "border-positive bg-[var(--positive-bg)]" : undefined}>{symbol}
                  {data.positions.some((row) => row.symbol === symbol) && " · Có vị thế"}
                </Badge>)}
            </div>
          </details>
        </CardContent></Card>
        <PositionTable rows={data.positions} total={data.total_unrealized_pnl} asOf={Date.now()} />
        <Activity orders={data.pending_orders} fills={data.recent_fills} />
        <div className="grid gap-5 lg:grid-cols-2"><Stats label="Theo cặp" rows={data.by_symbol} /><Stats label="Theo chiến lược" rows={data.by_setup} /></div>
        <Card><CardHeader><CardTitle>Tâm lý tin tức</CardTitle>
          <CardDescription>Cập nhật: {date(data.news?.observed_at ?? null)} · Thang điểm −2 đến +2</CardDescription>
        </CardHeader><CardContent className="space-y-2">
          {!sentiment?.available ? <p>Chưa có dữ liệu tin tức; bot dùng PTKT với cỡ lệnh giảm.</p> : <>
            <p>Toàn thị trường: {sentiment.market}</p>
            <p>{Object.entries(sentiment.coins ?? {}).map(([symbol, value]) => `${symbol}: ${value}`).join(" · ")}</p>
            <ul className="list-inside list-disc">{sentiment.sources?.map((source) =>
              <li key={source.url}><a className="underline" href={source.url} rel="noreferrer" target="_blank">{source.title}</a></li>)}</ul>
          </>}
        </CardContent></Card>
      </>}
      <Card><CardHeader><CardTitle>Nhật ký bài học</CardTitle></CardHeader><CardContent>
        {!journal.ok ? <p role="alert">Không tải được nhật ký.</p> : lessons.length === 0 ? <p>Chưa có giao dịch đóng trên trang này.</p> :
          <Table aria-label="Nhật ký bài học">
            <Head labels={["Cặp", "Chiến lược", "Đóng lúc", "PnL ròng (USDT)", "Giá vào / ra", "Lý do", "Bài học"]} />
            <TableBody>{lessons.map((row) => <TableRow key={row.id}>
              <TableCell className="font-semibold">{row.symbol}</TableCell>
              <TableCell>{row.setup}</TableCell>
              <TableCell className="text-right font-mono">{date(row.closed_at)}</TableCell>
              <TableCell className={`text-right font-mono ${tone(row.details.net_pnl)}`}>{amount(row.details.net_pnl)} ({amount(row.details.net_pct)}%)</TableCell>
              <TableCell className="text-right font-mono">{amount(row.details.entry_price)} / {amount(row.details.exit_price)}</TableCell>
              <TableCell>{exits[row.details.exit_reason ?? ""] ?? "—"}</TableCell>
              <TableCell className="min-w-56 whitespace-normal">{row.details.lesson}<br />
                <span className="text-[var(--text-muted)]">{row.details.news?.mode === "ta_only" ? "Chỉ PTKT" : "PTKT + tin tức"}</span>
              </TableCell>
            </TableRow>)}</TableBody>
          </Table>}
        <nav aria-label="Trang nhật ký" className="mt-3 flex items-center gap-4">
          {page > 1 && <Link className="underline" href={`/training?page=${page - 1}`}>Trang trước</Link>}
          <span>Trang {page}</span>
          {lessons.length === 30 && <Link className="underline" href={`/training?page=${page + 1}`}>Trang sau</Link>}
        </nav>
      </CardContent></Card>
    </main>
  </div>;
}
