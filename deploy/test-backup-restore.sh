#!/usr/bin/env bash
set -euo pipefail
umask 077

# CI/local logical-restore rehearsal for the plain SQL pg_dump stream used by
# backup-postgres.sh. It creates only a uniquely named scratch database and a uniquely
# named sentinel candle in the disposable Compose database, then removes both.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
ENV_FILE="${QT_ENV_FILE:-${REPO_ROOT}/.env}"

if [[ "${ENV_FILE}" == "/etc/quanttrading/prod.env" ]]; then
  echo "refusing to run a scratch restore rehearsal against the production env file" >&2
  exit 1
fi
if [[ ! -r "${ENV_FILE}" ]]; then
  echo "Compose env file not readable: ${ENV_FILE}; set QT_ENV_FILE" >&2
  exit 1
fi

COMPOSE=(
  docker compose
  -f docker-compose.yml
  --env-file "${ENV_FILE}"
)
SCRATCH_DB="qt_restore_test_$(date +%s)_$$"
SENTINEL_SYMBOL="ZZR$(printf '%05d' "${RANDOM}")$(printf '%05d' "${RANDOM}")"
if [[ ! "${SCRATCH_DB}" =~ ^[a-z0-9_]+$ || ! "${SENTINEL_SYMBOL}" =~ ^[A-Z0-9]{8,16}$ ]]; then
  echo "failed to generate safe scratch identifiers" >&2
  exit 1
fi

TMP_DUMP="$(mktemp "/tmp/quanttrading-restore-test.XXXXXX.sql.gz")"
chmod 600 "${TMP_DUMP}"
SENTINEL_WRITTEN=0

compose_psql() {
  local database="$1"
  local sql="$2"
  "${COMPOSE[@]}" exec -T postgres sh -ec \
    'PGPASSWORD="$POSTGRES_PASSWORD" psql -At -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$1" -c "$2"' \
    sh "${database}" "${sql}"
}

source_psql() {
  local sql="$1"
  "${COMPOSE[@]}" exec -T postgres sh -ec \
    'PGPASSWORD="$POSTGRES_PASSWORD" psql -At -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "$1"' \
    sh "${sql}"
}

cleanup() {
  rm -f "${TMP_DUMP}"
  "${COMPOSE[@]}" exec -T postgres sh -ec \
    'PGPASSWORD="$POSTGRES_PASSWORD" psql -q -U "$POSTGRES_USER" -d postgres -c "DROP DATABASE IF EXISTS $1"' \
    sh "${SCRATCH_DB}" >/dev/null 2>&1 || true
  if [[ "${SENTINEL_WRITTEN}" == "1" ]]; then
    source_psql \
      "DELETE FROM candles WHERE exchange='binance' AND market='spot' AND symbol='${SENTINEL_SYMBOL}'" \
      >/dev/null 2>&1 || true
  fi
}
trap cleanup EXIT

cd "${REPO_ROOT}"

source_psql \
  "INSERT INTO candles (exchange, market, symbol, timeframe, open_ts, open, high, low, close, volume, taker_buy_volume, is_closed, signal) VALUES ('binance', 'spot', '${SENTINEL_SYMBOL}', '1m', NOW(), 1, 1, 1, 1, 1, 1, true, 0)" \
  >/dev/null
SENTINEL_WRITTEN=1
if [[ "$(source_psql "SELECT count(*) FROM candles WHERE symbol='${SENTINEL_SYMBOL}'")" != "1" ]]; then
  echo "sentinel candle was not visible before backup" >&2
  exit 1
fi

# Mirror backup-postgres.sh exactly: same pg_dump flags, gzip stream, gzip integrity and
# completion-marker evidence. stderr remains visible so pg_dump warnings are not hidden.
"${COMPOSE[@]}" \
  exec -T postgres sh -ec \
  'PGPASSWORD="$POSTGRES_PASSWORD" pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --no-owner --no-privileges' \
  | gzip -9 > "${TMP_DUMP}"

gzip -t "${TMP_DUMP}"
if ! gzip -dc "${TMP_DUMP}" | tail -n 20 | grep -Fq -- "-- PostgreSQL database dump complete"; then
  echo "pg_dump output is missing its completion marker" >&2
  exit 1
fi

"${COMPOSE[@]}" exec -T postgres sh -ec \
  'PGPASSWORD="$POSTGRES_PASSWORD" createdb -U "$POSTGRES_USER" "$1"' \
  sh "${SCRATCH_DB}"
compose_psql "${SCRATCH_DB}" "CREATE EXTENSION IF NOT EXISTS timescaledb;" >/dev/null
compose_psql "${SCRATCH_DB}" "SELECT timescaledb_pre_restore();" >/dev/null

gzip -dc "${TMP_DUMP}" | "${COMPOSE[@]}" exec -T postgres sh -ec \
  'PGPASSWORD="$POSTGRES_PASSWORD" psql -v ON_ERROR_STOP=1 -q -o /dev/null -U "$POSTGRES_USER" -d "$1"' \
  sh "${SCRATCH_DB}"

compose_psql "${SCRATCH_DB}" "SELECT timescaledb_post_restore();" >/dev/null

source_revision="$(source_psql "SELECT version_num FROM alembic_version" | tr -d '[:space:]')"
scratch_revision="$(compose_psql "${SCRATCH_DB}" "SELECT version_num FROM alembic_version" | tr -d '[:space:]')"
if [[ -z "${source_revision}" || "${source_revision}" != "${scratch_revision}" ]]; then
  echo "restored alembic revision mismatch: source='${source_revision}' scratch='${scratch_revision}'" >&2
  exit 1
fi

source_hypertables="$(source_psql "SELECT count(*) FROM _timescaledb_catalog.hypertable" | tr -d '[:space:]')"
scratch_hypertables="$(compose_psql "${SCRATCH_DB}" "SELECT count(*) FROM _timescaledb_catalog.hypertable" | tr -d '[:space:]')"
if [[ -z "${source_hypertables}" || "${source_hypertables}" != "${scratch_hypertables}" ]]; then
  echo "restored hypertable catalog count mismatch: source='${source_hypertables}' scratch='${scratch_hypertables}'" >&2
  exit 1
fi

scratch_sentinel="$(compose_psql "${SCRATCH_DB}" "SELECT count(*) FROM candles WHERE symbol='${SENTINEL_SYMBOL}'" | tr -d '[:space:]')"
if [[ "${scratch_sentinel}" != "1" ]]; then
  echo "sentinel candle count after restore is '${scratch_sentinel}', expected 1" >&2
  exit 1
fi

restoring="$(compose_psql "${SCRATCH_DB}" "SHOW timescaledb.restoring" | tr -d '[:space:]')"
if [[ "${restoring}" != "off" ]]; then
  echo "timescaledb.restoring is '${restoring}' after post_restore, expected off" >&2
  exit 1
fi

echo "Logical backup restored into scratch TimescaleDB successfully (revision ${scratch_revision}, sentinel candle present)."
