import { proxyMarketData } from "../shared";

export async function GET(
  request: Request,
  context: { params: Promise<{ symbol: string }> }
) {
  const { symbol } = await context.params;
  return proxyMarketData(request, symbol, "trades");
}
