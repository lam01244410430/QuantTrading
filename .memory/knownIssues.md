# Known issues and gotchas

| Symptom / risk | Current handling |
| --- | --- |
| Historical candles are missing inside a selected backtest range | Non-SYNTH runs whose loaded coverage contains gaps fail with `data_gap`; no-range single-coin runs use the newest contiguous segment. Research approval rejects known gaps, and bots use only the newest contiguous segment of up to 500 closed candles. Flat consensus bots skip segments shorter than the 26-bar warmup without clearing stopped state; open positions still evaluate available exit voters. Current production Binance series have no holes; the SYNTH 1d gap is exempt. |
| Consensus bots cannot run on exchange/live venue | Consensus has no walk-forward parameters to link; these venue requests intentionally return `research_required` until research supports the strategy. Paper consensus is unaffected. |
| Missing backtest inputs or unsafe validation details | BFF run creation now applies canonical defaults for omitted parameters (`ad8aa6d`) and never echoes unknown parameter names (`01f714e`). Keep missing-field and invalid-field tests distinct. |
| Logins share one IP limit if the BFF is not trusted | Align `QT_WEB_BFF_IP` with FastAPI's `QT_TRUSTED_PROXY_CIDRS`; Compose now derives the default CIDR from the BFF IP (`9601deb`). Use the custom Node server for peer-aware hosting; keep Uvicorn proxy-header rewriting disabled. |
| Redis interruption causes sign-in failure or missed paper events | Login fails closed with 503. The outbox relay retries events that were neither processed nor quarantined (`05f370a`); allow the 30-second idle period before reclaiming interrupted strategy entries. |
| Custom Compose subnet or dynamic allocation collides with static addresses | Set `QT_BFF_IP_RANGE` to a subrange within the custom subnet that excludes static BFF/Caddy IPs; otherwise the custom subnet is the fallback allocation range (`fd5f63d`). See the [deploy guide](../docs/deploy-aws.md). |
| Older rollout notes still mention Vercel | Use the [hosting ADR](../.adr/004-aws-single-ec2-caddy.md) and [AWS guide](../docs/deploy-aws.md) for the current decision. Configuration does not imply that an app is running on AWS. |
| Binance WebSocket API rejects request IDs outside `^[a-zA-Z0-9-_]{1,36}$` with `-1135` and `id: null` | `backend/user_stream.py` uses `uuid4().hex` and fails the call on a null-ID error reply. |
