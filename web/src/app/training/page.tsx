import { cookies } from "next/headers";
import Link from "next/link";
import { redirect } from "next/navigation";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { backendFetch, fetchCurrentAdmin, SESSION_COOKIE_NAME } from "@/lib/backend";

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
  positions: Trade[];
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

function Stats({ label, rows }: { label: string; rows: Record<string, Stat> }) {
  return <Card><CardHeader><CardTitle>{label}</CardTitle></CardHeader><CardContent className="overflow-x-auto">
    {Object.keys(rows).length === 0 ? <p>Chưa đủ dữ liệu.</p> : <table className="w-full text-left text-sm">
      <thead><tr><th>Nhóm</th><th>Lệnh thắng / tổng</th><th>PnL ròng (USDT)</th><th>Trọng số</th></tr></thead>
      <tbody>{Object.entries(rows).map(([key, stats]) => <tr className="border-t" key={key}>
        <th className="py-2 font-medium">{key}</th><td>{stats.wins}/{stats.trades}</td>
        <td>{amount(stats.net_pnl)}</td><td>{amount(stats.weight)}</td>
      </tr>)}</tbody>
    </table>}
  </CardContent></Card>;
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
      <h1 className="text-2xl font-semibold">Bot huấn luyện sandbox</h1>
      <p className="text-[var(--text-muted)]">Chỉ dùng tiền thử nghiệm. Kết quả không phản ánh lợi nhuận trên thị trường thật.</p>
      {!status.ok || !data ? <p role="alert">Không tải được trạng thái huấn luyện.</p> : <>
        <Card><CardHeader>
          <CardTitle>Trạng thái <Badge className="ml-2">{statuses[data.status] ?? data.status}</Badge></CardTitle>
          <CardDescription>{data.sandbox === "demo" ? "Binance Demo Trading" : data.sandbox === "testnet" ? "Binance Spot Testnet" : "Chưa chọn sandbox"} · Cập nhật: {date(data.updated_at)}</CardDescription>
        </CardHeader><CardContent>
          <p>{data.universe.length} cặp USDT đang theo dõi</p>
          <p className="mt-1 break-words text-sm text-[var(--text-muted)]">{data.universe.join(", ")}</p>
        </CardContent></Card>
        <Card><CardHeader><CardTitle>Vị thế đang mở</CardTitle></CardHeader><CardContent>
          {data.positions.length === 0 ? <p>Không có vị thế mở.</p> : <ul className="space-y-2">
            {data.positions.map((row) => <li key={row.id}>
              <strong>{row.symbol}</strong> · {row.setup} · {row.state === "opening" ? "Đang đối soát lệnh mua" :
                `Còn ${amount(row.details.remaining)} · Giá vào ${amount(row.details.entry_price)} · Cắt lỗ ${amount(row.details.stop)} · Chốt lời ${amount(row.details.take)}`}
            </li>)}
          </ul>}
        </CardContent></Card>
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
          <ul className="divide-y">{lessons.map((row) => <li key={row.id} className="space-y-1 py-3">
            <p><strong>{row.symbol}</strong> · {row.setup} · {date(row.closed_at)} · {exits[row.details.exit_reason ?? ""] ?? "—"}</p>
            <p>Ròng: {amount(row.details.net_pnl)} USDT ({amount(row.details.net_pct)}%) · Giá vào/ra {amount(row.details.entry_price)} / {amount(row.details.exit_price)} · {row.details.news?.mode === "ta_only" ? "Chỉ PTKT" : "PTKT + tin tức"}</p>
            <p className="text-[var(--text-muted)]">{row.details.lesson}</p>
          </li>)}</ul>}
        <nav aria-label="Trang nhật ký" className="mt-3 flex items-center gap-4">
          {page > 1 && <Link className="underline" href={`/training?page=${page - 1}`}>Trang trước</Link>}
          <span>Trang {page}</span>
          {lessons.length === 30 && <Link className="underline" href={`/training?page=${page + 1}`}>Trang sau</Link>}
        </nav>
      </CardContent></Card>
    </main>
  </div>;
}
