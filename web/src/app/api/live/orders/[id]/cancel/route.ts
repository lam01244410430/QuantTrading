import { UUID_RE } from "@/lib/live-contract";
import { liveError, proxyLive } from "@/lib/live-route";

export async function POST(request: Request, context: { params: Promise<{ id: string }> }) {
  const { id } = await context.params;
  if (!UUID_RE.test(id)) return liveError("Invalid order id");
  return proxyLive(request, `/live/orders/${id}/cancel`, "order", "POST");
}
