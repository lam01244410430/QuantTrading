#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BACKUP_SCRIPT="${SCRIPT_DIR}/backup-postgres.sh"
TMPDIR_TEST="$(mktemp -d)"
trap 'rm -rf "${TMPDIR_TEST}"' EXIT

ENV_FILE="${TMPDIR_TEST}/prod.env"
cat > "${ENV_FILE}" <<'ENVEOF'
QT_BACKUP_S3_BUCKET=backup-bucket
QT_BACKUP_S3_PREFIX=postgres-test
QT_BACKUP_KMS_KEY_ID=test-kms-key
AWS_REGION=ap-southeast-1
ENVEOF

cat > "${TMPDIR_TEST}/docker" <<EOF
#!/usr/bin/env bash
printf '%s\n' "\$*" >> "${TMPDIR_TEST}/docker-args"
if [[ "\$*" == *"exec -T postgres"* ]]; then
  if [[ -f "${TMPDIR_TEST}/invalid-dump" ]]; then
    printf '%s\n' '-- PostgreSQL database dump' 'CREATE TABLE incomplete (id integer);'
  else
    printf '%s\n' '-- PostgreSQL database dump' 'CREATE TABLE complete (id integer);' '-- PostgreSQL database dump complete'
  fi
elif [[ "\$*" == *"exec -T redis redis-cli SET qt:backup:heartbeat"* ]]; then
  if [[ -f "${TMPDIR_TEST}/heartbeat-error" ]]; then
    printf '%s\n' 'WRONGPASS invalid username-password pair or user is disabled.'
  else
    printf '%s\n' 'OK'
  fi
fi
EOF
chmod +x "${TMPDIR_TEST}/docker"
cat > "${TMPDIR_TEST}/aws" <<EOF
#!/usr/bin/env bash
printf '%s\n' "\$*" > "${TMPDIR_TEST}/aws-args"
EOF
chmod +x "${TMPDIR_TEST}/aws"

run_backup() {
  PATH="${TMPDIR_TEST}:${PATH}" QT_ENV_FILE="${ENV_FILE}" "${BACKUP_SCRIPT}" "$@"
}

echo "Test 1: successful backup verifies the completion marker, uploads encrypted and writes the heartbeat"
run_backup > "${TMPDIR_TEST}/backup.out"
grep -Fq 's3 cp' "${TMPDIR_TEST}/aws-args"
grep -Fq -- '--sse aws:kms' "${TMPDIR_TEST}/aws-args"
grep -Fq -- '--sse-kms-key-id test-kms-key' "${TMPDIR_TEST}/aws-args"
grep -Fq 's3://backup-bucket/postgres-test/quanttrading-' "${TMPDIR_TEST}/aws-args"
[[ "$(wc -l < "${TMPDIR_TEST}/docker-args")" -eq 2 ]]
grep -Fq 'exec -T postgres sh -ec' "${TMPDIR_TEST}/docker-args"
grep -Eq 'exec -T redis redis-cli SET qt:backup:heartbeat [0-9]{13}' "${TMPDIR_TEST}/docker-args"
grep -Fq 'Uploaded encrypted PostgreSQL backup' "${TMPDIR_TEST}/backup.out"

echo "Test 2: a dump without the PostgreSQL completion marker is rejected before upload"
rm -f "${TMPDIR_TEST}/docker-args" "${TMPDIR_TEST}/aws-args"
touch "${TMPDIR_TEST}/invalid-dump"
if run_backup > "${TMPDIR_TEST}/invalid.out" 2>&1; then
  echo "FAIL: incomplete pg_dump was accepted" >&2
  exit 1
fi
grep -Fq 'missing its completion marker' "${TMPDIR_TEST}/invalid.out"
[[ ! -f "${TMPDIR_TEST}/aws-args" ]]
if grep -Fq 'redis-cli SET qt:backup:heartbeat' "${TMPDIR_TEST}/docker-args"; then
  echo "FAIL: heartbeat written for rejected backup" >&2
  exit 1
fi

echo "Test 3: a Redis server-side heartbeat error fails the backup instead of silently succeeding"
rm -f "${TMPDIR_TEST}/invalid-dump" "${TMPDIR_TEST}/docker-args" "${TMPDIR_TEST}/aws-args"
touch "${TMPDIR_TEST}/heartbeat-error"
if run_backup > "${TMPDIR_TEST}/heartbeat-error.out" 2>&1; then
  echo "FAIL: non-OK heartbeat reply was accepted" >&2
  exit 1
fi
grep -Fq 'heartbeat write did not return OK' "${TMPDIR_TEST}/heartbeat-error.out"
[[ -f "${TMPDIR_TEST}/aws-args" ]]

echo "All backup-postgres.sh tests passed!"
