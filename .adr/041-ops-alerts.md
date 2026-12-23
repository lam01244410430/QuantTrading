# ADR 041: Collector and worker alerts with stream-health liveness

Date: 2026-12-21

## Status

Accepted

## Context

On 2026-12-21 the production stream-health API reported `collector.connected=false`,
`last_message_age_seconds=null`, zero Redis entries and no consumer groups, while
60/60 series were `live` and paper bots decided on schedule. Code tracing showed:

- API, worker and collector share one PostgreSQL URL and one Redis URL (database 0)
  through the Compose `x-database-env`/`x-worker-env` anchors; the API reads the same
  stats key (`qt:collector:binance:spot`) that the collector writes.
- Any running collector creates the `candle-monitor` consumer group within half a second
  (`deliver` -> `consume_monitor` -> `paper.ensure_group(mkstream=True)`). `groups=[]`
  therefore means no collector has run against that Redis, so `connected=false` was true.
- The misleading values were the healthy-looking ones: `market_series_state.status`
  never expires, so rows written by an earlier collector stayed `live`; candles stayed
  fresh because the worker's one-minute REST sync (`QT_MARKET_SOURCE=rest`) fills them.
- The opposite failure also existed: a collector killed without running its `finally`
  leaves `connected=1`, and the API never consulted the 60-second `:alive` heartbeat that
  the Compose healthcheck uses.

No process alerted when the collector or the worker stopped.

## Decision

- Stream health counts `connected` only while the `:alive` heartbeat key exists, adds
  `alive` and `heartbeat_age_seconds` (collector writes `heartbeat_ms` every 10 s) and
  reports a `live` row whose cursor has stopped advancing as `stale`.
- `backend/ops_health.py` evaluates seven check families and records them in
  `ops_alerts`, one row per key: collector heartbeat, worker heartbeat
  (`qt:worker:heartbeat`, no TTL), backup success heartbeat (`qt:backup:heartbeat`, no TTL)
  when `QT_BACKUP_S3_BUCKET` is configured, closed candles per timeframe, running bots that
  have not decided on a fresh bar, Redis stream consumer lag/pending backlog, and
  unpublished candle-outbox backlog. Stream lag uses the decision-relevant consumer group:
  `paper-bots` when `QT_BOTS_SOURCE=stream`, otherwise `candle-monitor`; detail keeps both
  groups' lag/pending so a monitor backlog remains visible without masquerading as a bot outage.
  A missing consumer group counts as never having consumed the existing entries because groups
  are created at `0-0`. Stream checks include entries, reconnects and backfilling series in their detail.
- Every alert has a kind. A lost collector heartbeat with fresh candles is `telemetry`
  (warning: the stream path is down, no data is missing); with stale candles it is `data`
  (critical). Stale candles are `data`; a dead worker cron is `process`; a bot behind
  fresh candles is `decisions` (or `data` when its series is in `gap`).
- Both survivors sweep: the worker cron every minute at second 25 and the collector
  maintenance loop every minute. An unchanged open alert is refreshed, not reopened. A
  material kind/severity change while it remains open updates `changed_at` so escalation
  (for example collector telemetry becoming critical data loss as candles go stale) is
  forwarded instead of silent. A check that passes resolves the alert; a relapse within
  15 minutes reopens the same incident (`reopen_count`). `GET /api/v1/ops/alerts`
  re-evaluates on read, so the dashboard shows failures even when no sweeper is left,
  and the SSE stream emits `ops.alert` on changes. Stream backlog is `telemetry`/warning
  while bots use REST cron and becomes `process`/critical when `QT_BOTS_SOURCE=stream`
  makes decisions depend on it.

### Thresholds

| Check | Threshold | Reason |
| --- | --- | --- |
| Collector heartbeat | 180 s | Renewed every 10 s with a 60 s TTL; three missed worker sweeps |
| Worker heartbeat | 180 s after the last beat, or warning immediately when no beat exists while cron is enabled | Cron runs each minute; one overrunning `scheduled_market_tick` (130 s timeout) does not fire it. A missing key can also be the first minute after startup or Redis data loss, so it is a warning rather than a critical expired heartbeat |
| Backup heartbeat | 36 h after the last successful backup, or warning while no success exists | The daily timer has a 10 min random delay; 36 h allows one late/missed run without hiding repeated backup failure. Before the first due backup a missing key is only a warning because recovery is unproven rather than known-broken |
| Candles 1m / 15m / 1h / 4h / 1d / 1w | next bar closed for more than 3 / 4 / 5 / 10 / 15 / 60 min | One missed one-minute REST sync or collector reconnect, wider for slow bars; well under one bar |
| Bot decision | newest stored bar closed more than the same grace ago and not processed | The worker decides each minute on the newest stored bar |
| Stream consumer lag / pending | lag > 500 entries or pending > 100 entries | A backlog beyond one relay batch is already operationally significant |
| Stream outbox backlog | unpublished > 100 rows or oldest unpublished older than 5 min | One normal relay batch is 500 rows; 5 min is far beyond the sub-second hot loop |

## Consequences

- Alerts show in the application (dashboard panel, SSE refetch, log lines). Every state
  change (opened, materially changed, reopened, resolved) is also forwarded by the existing
  Telegram tick when its token and chat are configured: `changed_at` (migration `0039`)
  marks the change and the tick's cursor window delivers it once, retrying after a failed
  send. No new secret.
- Deployments without the collector and without market sync raise no collector or
  candle alert. When worker cron is enabled, a completely missing worker heartbeat is a
  warning (startup/Redis-reset ambiguity), while a heartbeat older than the limit is
  critical; `QT_DISABLE_WORKER_CRON=1` suppresses the missing-heartbeat warning because
  no cron is expected in that environment.
- The backup script writes `qt:backup:heartbeat` only after the encrypted S3 upload succeeds
  and only after the plain-text dump contains pg_dump's completion marker. Because `redis-cli` exits zero for some server-side errors, the script requires an exact `OK` reply before reporting success. The key has no TTL:
  an old value is evidence that backups stopped, while absence means no success was proven on
  that Redis. Backup monitoring activates only when the non-secret bucket name is present in
  the backend environment, so test/development deployments without backups stay quiet.
- Thresholds are code constants, not settings, so tests pin them.
