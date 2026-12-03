// Mirrors `ConsensusParams` in backend/schemas.py; the backend decides bot and backtest orders.
export const CONSENSUS_DEFAULTS = { tier1_pct: 5, tier2_pct: 8, tier3_pct: 40, stop_loss_pct: 20, btc_drop_bps: 250 };
export type ConsensusParams = typeof CONSENSUS_DEFAULTS;

const RANGES: Record<keyof ConsensusParams, [number, number]> = {
  tier1_pct: [1, 100], tier2_pct: [1, 100], tier3_pct: [1, 100], stop_loss_pct: [1, 90], btc_drop_bps: [50, 5000],
};

export function validConsensus(params: Record<string, unknown>): params is ConsensusParams {
  const keys = Object.keys(RANGES) as (keyof ConsensusParams)[];
  return Object.keys(params).length === keys.length && keys.every((key) => {
    const value = params[key];
    return typeof value === "number" && Number.isInteger(value) && value >= RANGES[key][0] && value <= RANGES[key][1];
  }) && (params.tier1_pct as number) <= (params.tier2_pct as number)
    && (params.tier2_pct as number) <= (params.tier3_pct as number);
}
