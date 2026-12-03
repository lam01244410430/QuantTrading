import { describe, expect, it } from "vitest";
import { CONSENSUS_DEFAULTS } from "@/lib/consensus";
import { validatePaperBot } from "@/lib/paper-bot-contract";
import { validateBacktestRequest } from "@/lib/contract";

const bot = { name: "Desk", symbol: "ETHUSDT", interval: "1h", strategy: "consensus", order_notional_usdt: "20" };
const backtest = { symbol: "ETHUSDT", interval: "1h", starting_capital: "1000", position_size: "1", fee_rate: "0.001", strategy: "consensus" };

describe("consensus", () => {
  it("fills the bot and backtest defaults", () => {
    const created = validatePaperBot(bot);
    expect(created.valid && created.request.params).toEqual(CONSENSUS_DEFAULTS);
    const run = validateBacktestRequest({ ...backtest, params: { tier1_pct: 4 } });
    expect(run.valid && run.request?.params).toEqual({ ...CONSENSUS_DEFAULTS, tier1_pct: 4 });
  });

  it("rejects decreasing sizes, out-of-range guards and other strategies' parameters", () => {
    for (const params of [{ tier1_pct: 9 }, { stop_loss_pct: 0 }, { btc_drop_bps: 10 }, { period: 25 }, { tier3_pct: 1.5 }]) {
      expect(validatePaperBot({ ...bot, params }).valid).toBe(false);
      expect(validateBacktestRequest({ ...backtest, params }).valid).toBe(false);
    }
  });
});
