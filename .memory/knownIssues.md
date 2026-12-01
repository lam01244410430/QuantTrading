# Known issues and gotchas

| Symptom / risk | Current handling |
| --- | --- |
| Missing backtest inputs or unsafe validation details | BFF run creation now applies canonical defaults for omitted parameters (`ad8aa6d`) and never echoes unknown parameter names (`01f714e`). Keep missing-field and invalid-field tests distinct. |
| Logins share one IP limit if the BFF is not trusted | Align `QT_WEB_BFF_IP` with FastAPI's `QT_TRUSTED_PROXY_CIDRS`; Compose now derives the default CIDR from the BFF IP (`9601deb`). Use the custom Node server for peer-aware hosting; keep Uvicorn proxy-header rewriting disabled. |
| Redis interruption causes sign-in failure or missed paper events | Login fails closed with 503. The outbox relay retries events that were neither processed nor quarantined (`05f370a`); allow the 30-second idle period before reclaiming interrupted strategy entries. |
| Custom Compose subnet or dynamic allocation collides with static addresses | Set `QT_BFF_IP_RANGE` to a subrange within the custom subnet that excludes static BFF/Caddy IPs; otherwise the custom subnet is the fallback allocation range (`fd5f63d`). See the [deploy guide](../docs/deploy-aws.md). |
| Older rollout notes still mention Vercel | Use the [hosting ADR](../.adr/004-aws-single-ec2-caddy.md) and [AWS guide](../docs/deploy-aws.md) for the current decision. Configuration does not imply that an app is running on AWS. |
| Vietnamese retrieval quality with the default `text-embedding-005` model | Google documents this 768-dimensional model as English/code-specialized. Keep the requested default, but consider a compatible multilingual embedding model if Vietnamese retrieval tests show poor results. |
