# Deploying QuantTrading on AWS (Single-Host Docker Compose + Caddy)

This guide describes a possible future host for the SYNTH and historical coin backtester,
public-data dashboard and virtual paper desk. It is not an approved or
completed deployment.

> **Current scope boundary:** Binance Spot public market data and virtual
> paper execution only. No exchange API keys, signed/private endpoints,
> testnet or live orders, billing, or LLM integration are enabled.

## Why single EC2 + Compose (no RDS, no Vercel)

- **No RDS:** Amazon RDS does not provide the TimescaleDB extension used by
  this stack. TimescaleDB runs inside Docker Compose on an encrypted EBS volume
  with daily `pg_dump` backups to S3 (SSE-KMS).
- **No Vercel:** The Next.js BFF (`web/server.mjs`) relies on the real TCP
  socket peer (and an explicit `QT_WEB_TRUSTED_PROXY_CIDRS` hop from Caddy) so
  FastAPI's Redis login throttle keys on each client IP rather than collapsing
  all users behind one shared proxy IP.

## Network & proxy trust chain

```text
Internet (HTTPS :443 / HTTP :80)
  -> Caddy (172.30.0.11 on Compose `bff` network, auto-TLS for $QT_DOMAIN)
       sets X-Forwarded-For, X-Forwarded-Host, X-Forwarded-Proto
       proxies /api/v1/* straight to api:8000 (the BFF has no /api/v1/* route)
  -> web BFF (172.30.0.10 on `bff`, no host port, COOKIE_SECURE=true)
       QT_WEB_TRUSTED_PROXY_CIDRS=172.30.0.11/32
       resolves rightmost untrusted XFF hop, verifies CSRF Origin against
       X-Forwarded-Host only from Caddy, overwrites upstream X-Forwarded-For
  -> api FastAPI (default + `bff`, no host port, --no-proxy-headers)
       QT_TRUSTED_PROXY_CIDRS=172.30.0.10/32,172.30.0.11/32 (BFF + Caddy,
       because Caddy is also a direct forwarding hop for /api/v1/*)
       enforces per-client + global login throttle in Redis
  -> postgres (TimescaleDB) + redis + worker (internal `default` network only)
```

Only `caddy` publishes host ports (`80` and `443`). `web`, `api`, `postgres`,
and `redis` have no host ports in `docker-compose.prod.yml`.

## 1. AWS infrastructure checklist

No AWS deployment or region has been approved. The current market-data host
is `data-api.binance.vision`; verify its network policy and egress from any
future target rather than assuming that a market-data host has the same
regional limits as a trading endpoint. Do not use an exchange order endpoint.

If hosting is separately approved, select a region only after current
provider/network requirements are verified:

1. **EC2 instance:** Ubuntu 24.04 LTS on `m7i-flex.large` (2 vCPU, 8 GB), the
   owner's host, with an **encrypted gp3 EBS volume** (30+ GB, KMS-encrypted).
2. **Elastic IP:** Associate one Elastic IP with the instance.
3. **DNS A record:** Point your domain (`QT_DOMAIN`, e.g.
   `quant.example.com`) to the Elastic IP so Caddy's ACME HTTP-01/TLS-ALPN-01
   certificate issuance succeeds.
4. **Security Group:** Allow inbound TCP `80` and `443` only (no inbound port
   `22`, `3000`, `8000`, `5432`, or `6379`).
5. **Access via AWS SSM:** Attach `AmazonSSMManagedInstanceCore` to the EC2
   instance role and connect with AWS Systems Manager Session Manager instead
   of opening SSH.
6. **S3 backup bucket + KMS key:** Create a private S3 bucket with default
   encryption (SSE-KMS), Block Public Access enabled, versioning enabled, and a
   lifecycle rule for retention.
7. **IAM instance role policy:** Attach a least-privilege inline policy
   granting access only to the `quanttrading/prod` secret, the backup bucket,
   and the backup KMS key:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "ReadProdSecret",
      "Effect": "Allow",
      "Action": ["secretsmanager:GetSecretValue"],
      "Resource": "arn:aws:secretsmanager:<REGION>:<ACCOUNT_ID>:secret:quanttrading/prod-*"
    },
    {
      "Sid": "WritePostgresBackups",
      "Effect": "Allow",
      "Action": ["s3:PutObject"],
      "Resource": "arn:aws:s3:::<BACKUP_BUCKET>/postgres/*"
    },
    {
      "Sid": "UseBackupAndSecretKmsKey",
      "Effect": "Allow",
      "Action": ["kms:GenerateDataKey", "kms:Encrypt", "kms:Decrypt"],
      "Resource": "arn:aws:kms:<REGION>:<ACCOUNT_ID>:key/<KMS_KEY_ID>"
    }
  ]
}
```

## 2. Create the Secrets Manager secret (`quanttrading/prod`)

Create a JSON secret named `quanttrading/prod` in AWS Secrets Manager with
high-entropy values generated via `openssl rand -base64 32` (never commit these
to git):

```sh
openssl rand -base64 32
```

> **Character restrictions:** Docker Compose `--env-file` interpolates `$`,
> strips quotes, and treats `#` as comments. `deploy/deploy-aws.sh` rejects
> any value containing `$`, `'`, `"`, `` ` ``, `\`, `#`, whitespace, or control
> characters (logging only the key name, never the value). Base64 values from
> `openssl rand -base64 32` are safe for `QT_ADMIN_PASSWORD` and
> `QT_JWT_SECRET` and render byte-identical. For `QT_POSTGRES_PASSWORD` (which
> is embedded in `QT_DATABASE_URL`), use `openssl rand -hex 32` (or URL-safe
> base64 without `@`, `/`, `:`, `?`, `%`).

`QT_REDIS_PASSWORD` is optional in Secrets Manager. If supplied, it must be
64 lowercase hexadecimal characters. If absent, the deploy script creates
`/etc/quanttrading/redis-password` once with owner `root:root` and mode `0600`,
reuses it on later deploys, and writes the selected value into the rendered
mode-0600 environment file. Redis uses this password for both service access
and its authenticated healthcheck.

```json
{
  "QT_DOMAIN": "quant.example.com",
  "QT_POSTGRES_PASSWORD": "<random-32-byte-secret>",
  "QT_ADMIN_USERNAME": "admin",
  "QT_ADMIN_PASSWORD": "<strong-admin-password>",
  "QT_JWT_SECRET": "<random-32-byte-hex-secret>",
  "QT_BACKUP_S3_BUCKET": "<your-backup-bucket>",
  "QT_BACKUP_S3_PREFIX": "postgres",
  "QT_BACKUP_KMS_KEY_ID": "<kms-key-id-or-arn>",
  "AWS_REGION": "ap-southeast-1"
}
```

Optional overrides supported in the same JSON object: `QT_REDIS_PASSWORD`,
`QT_LOGIN_LIMIT`,
`QT_LOGIN_WINDOW_SECONDS`, `QT_TRUSTED_PROXY_CIDRS`,
`QT_WEB_TRUSTED_PROXY_CIDRS`, `QT_BFF_SUBNET`, `QT_BFF_IP_RANGE`,
`QT_WEB_BFF_IP`, `QT_CADDY_BFF_IP`.

**Binance Spot testnet orders (optional, off by default).** Add these three
keys to the same JSON object and redeploy; without them the backend stays in
`paper` mode. Use keys created at <https://testnet.binance.vision>, never
mainnet keys. `QT_EXCHANGE_MODE=live` is real money: it is refused at startup unless the
secret also has `QT_LIVE_TRADING=real-money`, and it reads
`QT_BINANCE_LIVE_API_KEY`/`QT_BINANCE_LIVE_API_SECRET` instead (ADR 013).
Create that key with Spot trading only, withdrawals off, restricted to the
instance IP.
Binance refuses requests from some regions with HTTP 451, so the EC2
instance must be in a region Binance serves.

```json
{
  "QT_EXCHANGE_MODE": "testnet",
  "QT_BINANCE_TESTNET_API_KEY": "<testnet-api-key>",
  "QT_BINANCE_TESTNET_API_SECRET": "<testnet-api-secret>"
}
```

Keys from Binance Demo Trading (<https://demo.binance.com>) are a separate
environment: the Spot testnet answers them with `401 -2015`. For those keys
also add `"QT_BINANCE_SANDBOX": "demo"`, which sends signed requests to
`demo-api.binance.com` instead of `testnet.binance.vision`. Both use test
funds only.

After the deploy, `GET /api/v1/live/status` must report `mode: "testnet"` and
`credentials_configured: true`.

To let users store their own sandbox API key, add `"QT_CREDENTIALS_KEY"` to
the secret: 32 random bytes, base64 (`openssl rand -base64 32`). Stored keys
are encrypted with it, so losing or changing it makes them unreadable and
their owners must save their keys again. Without it, only the shared key
above is used.

Whenever you override `QT_BFF_SUBNET`, also set `QT_BFF_IP_RANGE` to a range
inside it that excludes `QT_WEB_BFF_IP` and `QT_CADDY_BFF_IP`, so dynamically
addressed services (`api`) can never take the static proxy addresses.

## 3. Prepare the EC2 host (via SSM Session Manager)

Install Docker Engine, Docker Compose v2 plugin, AWS CLI v2, and Python 3, then
clone the repository to `/opt/quanttrading`:

```sh
sudo apt-get update
sudo apt-get install -y ca-certificates curl gnupg python3 gzip unzip
# Install Docker Engine + docker-compose-plugin and AWS CLI v2 per official docs
sudo git clone https://github.com/lam01244410430/QuantTrading.git /opt/quanttrading
```

## 4. Deploy with `deploy/deploy-aws.sh`

`deploy/deploy-aws.sh` reads `quanttrading/prod` from AWS Secrets Manager,
writes `/etc/quanttrading/prod.env` atomically with mode `0600` (never echoing
secret values), stores/reuses the Redis password at
`/etc/quanttrading/redis-password` when the secret omits it, and starts the
production Compose stack:

```sh
cd /opt/quanttrading
sudo AWS_REGION=ap-southeast-1 ./deploy/deploy-aws.sh
```

For host-local settings, create `/etc/quanttrading/prod.overrides.env` as a
root-owned regular file with mode `0600` in a root-controlled directory.
`QT_ENV_OVERRIDES_FILE` selects a different path. If the file is absent,
deployment uses Secrets Manager alone. Each `KEY=VALUE` line replaces or adds a
supported deployment key; `-KEY` removes it. Blank lines and full-line comments
starting with `#` are ignored. The effective settings use the same validation
as the secret, and required keys cannot be removed. Removing
`QT_REDIS_PASSWORD` selects the existing host-local Redis password fallback.
The file is parsed as data, not sourced as shell code. An invalid override
leaves the existing `prod.env` untouched.

For example, on an approved Demo Training host whose sandbox keys already
come from Secrets Manager:

```dotenv
QT_EXCHANGE_MODE=testnet
QT_BINANCE_SANDBOX=demo
QT_TRAINING_ENABLED=1
-QT_LIVE_TRADING
```

Both normal deployment and `--render-env-only` apply the override. PostgreSQL
backups read the resulting `prod.env` (or the same `QT_ENV_FILE` if customized);
they do not read the override file directly.

The script starts the stream collector too (`COMPOSE_PROFILES=stream` by
default). REST polling and cron bots stay on unless `QT_MARKET_SOURCE` or
`QT_BOTS_SOURCE` is set to `stream`. To deploy without the collector, pass
`COMPOSE_PROFILES=` and stop a running one with
`docker stop quanttrading-collector-1`. While a series is in `gap`, exchange
orders for that symbol are refused with `stream_gap` until the collector
repairs it.

Verify that only ports `80` and `443` are published and all services are
healthy:

```sh
sudo docker compose -f docker-compose.yml -f docker-compose.prod.yml \
  --env-file /etc/quanttrading/prod.env ps
```

## 5. Enable daily `pg_dump` backups to S3 (SSE-KMS)

Install the systemd service and daily timer:

```sh
sudo cp /opt/quanttrading/deploy/systemd/quanttrading-backup.service /etc/systemd/system/
sudo cp /opt/quanttrading/deploy/systemd/quanttrading-backup.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now quanttrading-backup.timer
sudo systemctl list-timers quanttrading-backup.timer
```

Run an immediate smoke backup and verify the object is encrypted with
`aws:kms`:

```sh
sudo systemctl start quanttrading-backup.service
sudo journalctl -u quanttrading-backup.service -n 20 --no-pager
```

A successful backup writes `qt:backup:heartbeat` in Redis after the encrypted S3 upload.
When `QT_BACKUP_S3_BUCKET` is present in the backend environment, operations alerts warn if
no successful backup has ever been proven and become critical after the newest success is
more than 36 hours old. The backup script also rejects a dump missing pg_dump's completion
marker instead of uploading truncated SQL as if it were restorable evidence. `pg_dump` may
warn about circular foreign keys in TimescaleDB catalog tables; because this is a full
logical dump (not `--data-only`) and the restore procedure below is rehearsed in CI, those
warnings alone are not backup failure evidence. Non-zero dump/upload exit status, missing
completion marker or a failed restore drill remain failures.

### Restore procedure (fresh empty DB / volume only — never restore over a live DB)

TimescaleDB logical restores require an **empty database on the same
TimescaleDB extension version** (`timescale/timescaledb:2.19.3-pg16`) and must
bracket the `psql` load with `timescaledb_pre_restore()` and
`timescaledb_post_restore()`. Backend CI rehearses this procedure in a uniquely
named scratch database with a sentinel hypertable row, migration revision,
hypertable catalog and post-restore checks. That rehearsal validates the logical
dump format and procedure; it is not proof that a particular production S3 object
or replacement host has been restored. Always drill into a fresh database or
volume, never over the live production database:

```sh
# 1. Download the encrypted backup from S3
aws s3 cp s3://<BACKUP_BUCKET>/postgres/quanttrading-<TIMESTAMP>.sql.gz /tmp/restore.sql.gz

# 2. Start a fresh TimescaleDB container on the same image version (or recreate an empty DB)
#    and prepare it for restore:
docker exec -i <fresh-postgres-container> sh -ec \
  'PGPASSWORD="$POSTGRES_PASSWORD" psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "CREATE EXTENSION IF NOT EXISTS timescaledb; SELECT timescaledb_pre_restore();"'

# 3. Load the logical dump
gunzip -c /tmp/restore.sql.gz | docker exec -i <fresh-postgres-container> sh -ec \
  'PGPASSWORD="$POSTGRES_PASSWORD" psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"'

# 4. Re-enable TimescaleDB background workers and catalog hooks
docker exec -i <fresh-postgres-container> sh -ec \
  'PGPASSWORD="$POSTGRES_PASSWORD" psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "SELECT timescaledb_post_restore();"'

rm -f /tmp/restore.sql.gz
```
