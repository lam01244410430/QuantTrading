#!/usr/bin/env bash
set -euo pipefail

# Tests deploy/deploy-aws.sh --render-env-only using a stubbed `aws` binary on PATH.
# Verifies:
# 1. Base64 secrets render byte-identical to a mode-0600 env file with zero secret echoing.
# 2. Values containing $, ', ", `, \, #, or whitespace are rejected by key name without echoing the value.
# 3. Missing required keys are rejected.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEPLOY_SCRIPT="${SCRIPT_DIR}/deploy-aws.sh"

TMPDIR_TEST="$(mktemp -d)"
cleanup() {
  rm -rf "${TMPDIR_TEST}"
}
trap cleanup EXIT
export QT_ENV_OVERRIDES_FILE="${TMPDIR_TEST}/prod.overrides.env"

write_stub_aws() {
  local payload="$1"
  cat > "${TMPDIR_TEST}/aws" <<EOF
#!/usr/bin/env bash
printf '%s\n' '${payload}'
EOF
  chmod +x "${TMPDIR_TEST}/aws"
}

echo "Test 1: base64/hex values render byte-identical at mode 600 without logging secrets"
PG_HEX="$(openssl rand -hex 32)"
ADMIN_B64="$(openssl rand -base64 32)"
JWT_B64="$(openssl rand -base64 32)"

PAYLOAD_OK="$(python3 -c '
import json, sys
print(json.dumps({
    "QT_DOMAIN": "quant.example.com",
    "QT_POSTGRES_PASSWORD": sys.argv[1],
    "QT_ADMIN_USERNAME": "admin",
    "QT_ADMIN_PASSWORD": sys.argv[2],
    "QT_JWT_SECRET": sys.argv[3],
    "QT_FIRECRAWL_API_KEY": "fc-test-optional-key",
    "QT_EXCHANGE_MODE": "testnet",
    "QT_BINANCE_TESTNET_API_KEY": "testnetKey0123",
    "QT_BINANCE_TESTNET_API_SECRET": "testnetSecret0123",
    "QT_BINANCE_SANDBOX": "demo",
    "QT_BACKUP_S3_BUCKET": "qt-backups",
    "QT_BACKUP_KMS_KEY_ID": "arn:aws:kms:ap-southeast-1:111122223333:key/abc",
}))
' "${PG_HEX}" "${ADMIN_B64}" "${JWT_B64}")"

write_stub_aws "${PAYLOAD_OK}"
ENV_OUT="${TMPDIR_TEST}/etc/prod.env"
OUT="$(PATH="${TMPDIR_TEST}:${PATH}" QT_ENV_FILE="${ENV_OUT}" "${DEPLOY_SCRIPT}" --render-env-only 2>&1)"

MODE="$(stat -c '%a' "${ENV_OUT}")"
if [[ "${MODE}" != "600" ]]; then
  echo "FAIL: expected mode 600, got ${MODE}" >&2
  exit 1
fi
REDIS_PASSWORD="$(sed -n 's/^QT_REDIS_PASSWORD=//p' "${ENV_OUT}")"
if [[ ! "${REDIS_PASSWORD}" =~ ^[0-9a-f]{64}$ || "$(<"${TMPDIR_TEST}/etc/redis-password")" != "${REDIS_PASSWORD}" ]]; then
  echo "FAIL: generated Redis password was not rendered and persisted" >&2
  exit 1
fi
if [[ "$(stat -c '%a' "${TMPDIR_TEST}/etc/redis-password")" != "600" ]]; then
  echo "FAIL: expected Redis password file mode 600" >&2
  exit 1
fi

for secret in "${PG_HEX}" "${ADMIN_B64}" "${JWT_B64}" "fc-test-optional-key"; do
  if printf '%s' "${OUT}" | grep -Fq "${secret}"; then
    echo "FAIL: secret value was echoed to stdout/stderr" >&2
    exit 1
  fi
done

python3 -c '
import sys
path, expected_pg, expected_admin, expected_jwt = sys.argv[1:5]
parsed = {}
with open(path, "r", encoding="utf-8") as fh:
    for line in fh:
        k, v = line.rstrip("\n").split("=", 1)
        parsed[k] = v
assert parsed["QT_POSTGRES_PASSWORD"] == expected_pg, "PG password mismatch"
assert parsed["QT_ADMIN_PASSWORD"] == expected_admin, "Admin password mismatch"
assert parsed["QT_JWT_SECRET"] == expected_jwt, "JWT secret mismatch"
assert parsed["QT_FIRECRAWL_API_KEY"] == "fc-test-optional-key", "Firecrawl optional key mismatch"
assert parsed["QT_DOMAIN"] == "quant.example.com", "Domain mismatch"
assert parsed["QT_EXCHANGE_MODE"] == "testnet", "Exchange mode mismatch"
assert parsed["QT_BINANCE_TESTNET_API_KEY"] == "testnetKey0123", "Testnet key mismatch"
assert parsed["QT_BINANCE_TESTNET_API_SECRET"] == "testnetSecret0123", "Testnet secret mismatch"
assert parsed["QT_BINANCE_SANDBOX"] == "demo", "Sandbox mismatch"
' "${ENV_OUT}" "${PG_HEX}" "${ADMIN_B64}" "${JWT_B64}"

echo "Test 2: unsafe Compose env-file characters are rejected without echoing values"
for bad_case in \
  'dollar:bad$secret' \
  'squote:bad'\''secret' \
  'dquote:bad"secret' \
  'backtick:bad`secret' \
  'backslash:bad\secret' \
  'hash:bad#secret' \
  'space:bad secret' \
  $'tab:bad\tsecret'
do
  label="${bad_case%%:*}"
  bad_val="${bad_case#*:}"
  BAD_JSON="$(python3 -c '
import json, sys
print(json.dumps({
    "QT_DOMAIN": "quant.example.com",
    "QT_POSTGRES_PASSWORD": "safeHexPassword0123456789abcdef",
    "QT_ADMIN_USERNAME": "admin",
    "QT_ADMIN_PASSWORD": sys.argv[1],
    "QT_JWT_SECRET": "safeJwtBase64Value+/==",
}))
' "${bad_val}")"
  # Write payload via python so single quotes in bad_val never break the stub script
  python3 -c '
import sys
with open(sys.argv[1], "w", encoding="utf-8") as fh:
    fh.write("#!/usr/bin/env bash\ncat <<'\''__STUB_EOF__'\''\n")
    fh.write(sys.argv[2] + "\n")
    fh.write("__STUB_EOF__\n")
' "${TMPDIR_TEST}/aws" "${BAD_JSON}"
  chmod +x "${TMPDIR_TEST}/aws"

  set +e
  BAD_OUT="$(PATH="${TMPDIR_TEST}:${PATH}" QT_ENV_FILE="${TMPDIR_TEST}/etc/bad-${label}.env" "${DEPLOY_SCRIPT}" --render-env-only 2>&1)"
  BAD_RC=$?
  set -e

  if [[ "${BAD_RC}" -eq 0 ]]; then
    echo "FAIL: case ${label} should have been rejected" >&2
    exit 1
  fi
  if ! printf '%s' "${BAD_OUT}" | grep -Fq "QT_ADMIN_PASSWORD"; then
    echo "FAIL: case ${label} error did not name QT_ADMIN_PASSWORD: ${BAD_OUT}" >&2
    exit 1
  fi
  if printf '%s' "${BAD_OUT}" | grep -Fq "${bad_val}"; then
    echo "FAIL: case ${label} echoed secret value in error output" >&2
    exit 1
  fi
done

echo "Test 3: QT_POSTGRES_PASSWORD rejects URL-reserved characters (@, /, :, ?, %)"
for pg_bad in 'pg@secret' 'pg/secret' 'pg:secret' 'pg?secret' 'pg%secret'; do
  PG_BAD_JSON="$(python3 -c '
import json, sys
print(json.dumps({
    "QT_DOMAIN": "quant.example.com",
    "QT_POSTGRES_PASSWORD": sys.argv[1],
    "QT_ADMIN_USERNAME": "admin",
    "QT_ADMIN_PASSWORD": "safeAdminBase64Value+/==",
    "QT_JWT_SECRET": "safeJwtBase64Value+/==",
}))
' "${pg_bad}")"
  write_stub_aws "${PG_BAD_JSON}"
  set +e
  PG_OUT="$(PATH="${TMPDIR_TEST}:${PATH}" QT_ENV_FILE="${TMPDIR_TEST}/etc/bad-pg.env" "${DEPLOY_SCRIPT}" --render-env-only 2>&1)"
  PG_RC=$?
  set -e
  if [[ "${PG_RC}" -eq 0 ]]; then
    echo "FAIL: QT_POSTGRES_PASSWORD=${pg_bad} should have been rejected" >&2
    exit 1
  fi
  printf '%s' "${PG_OUT}" | grep -Fq "QT_POSTGRES_PASSWORD"
  if printf '%s' "${PG_OUT}" | grep -Fq "${pg_bad}"; then
    echo "FAIL: QT_POSTGRES_PASSWORD value echoed in error output" >&2
    exit 1
  fi
done

echo "Test 4: pre-existing parent directory permissions are preserved"
SHARED_DIR="${TMPDIR_TEST}/shared"
mkdir -m 755 "${SHARED_DIR}"
write_stub_aws "${PAYLOAD_OK}"
PATH="${TMPDIR_TEST}:${PATH}" QT_ENV_FILE="${SHARED_DIR}/prod.env" "${DEPLOY_SCRIPT}" --render-env-only >/dev/null
DIR_MODE="$(stat -c '%a' "${SHARED_DIR}")"
if [[ "${DIR_MODE}" != "755" ]]; then
  echo "FAIL: expected pre-existing dir mode 755, got ${DIR_MODE}" >&2
  exit 1
fi

echo "Test 5: missing required keys are rejected"
write_stub_aws '{"QT_DOMAIN":"quant.example.com"}'
set +e
MISSING_OUT="$(PATH="${TMPDIR_TEST}:${PATH}" QT_ENV_FILE="${TMPDIR_TEST}/etc/missing.env" "${DEPLOY_SCRIPT}" --render-env-only 2>&1)"
MISSING_RC=$?
set -e
if [[ "${MISSING_RC}" -eq 0 ]]; then
  echo "FAIL: missing keys should have been rejected" >&2
  exit 1
fi
printf '%s' "${MISSING_OUT}" | grep -Fq "QT_POSTGRES_PASSWORD"

echo "Test 6: Firecrawl key is optional"
PAYLOAD_NO_FIRECRAWL="$(python3 -c '
import json
print(json.dumps({
    "QT_DOMAIN": "quant.example.com",
    "QT_POSTGRES_PASSWORD": "safeHexPassword0123456789abcdef",
    "QT_ADMIN_USERNAME": "admin",
    "QT_ADMIN_PASSWORD": "safeAdminBase64Value+/==",
    "QT_JWT_SECRET": "safeJwtBase64Value+/==",
}))
')"
write_stub_aws "${PAYLOAD_NO_FIRECRAWL}"
ENV_NO_FIRECRAWL="${TMPDIR_TEST}/etc/no-firecrawl.env"
PATH="${TMPDIR_TEST}:${PATH}" QT_ENV_FILE="${ENV_NO_FIRECRAWL}" "${DEPLOY_SCRIPT}" --render-env-only >/dev/null
if grep -q '^QT_FIRECRAWL_API_KEY=' "${ENV_NO_FIRECRAWL}"; then
  echo "FAIL: absent Firecrawl key was rendered" >&2
  exit 1
fi
if [[ "$(sed -n 's/^QT_REDIS_PASSWORD=//p' "${ENV_NO_FIRECRAWL}")" != "${REDIS_PASSWORD}" ]]; then
  echo "FAIL: absent Redis secret did not reuse the existing password" >&2
  exit 1
fi

echo "Test 7: supplied Redis password is validated, persisted and rendered"
REDIS_SECRET="$(openssl rand -hex 32)"
PAYLOAD_REDIS="$(python3 -c '
import json, sys
print(json.dumps({
    "QT_DOMAIN": "quant.example.com",
    "QT_POSTGRES_PASSWORD": "safeHexPassword0123456789abcdef",
    "QT_ADMIN_USERNAME": "admin",
    "QT_ADMIN_PASSWORD": "safeAdminBase64Value+/==",
    "QT_JWT_SECRET": "safeJwtBase64Value+/==",
    "QT_REDIS_PASSWORD": sys.argv[1],
}))
' "${REDIS_SECRET}")"
write_stub_aws "${PAYLOAD_REDIS}"
ENV_WITH_REDIS="${TMPDIR_TEST}/etc/with-redis.env"
PATH="${TMPDIR_TEST}:${PATH}" QT_ENV_FILE="${ENV_WITH_REDIS}" "${DEPLOY_SCRIPT}" --render-env-only >/dev/null
if [[ "$(sed -n 's/^QT_REDIS_PASSWORD=//p' "${ENV_WITH_REDIS}")" != "${REDIS_SECRET}" ||
      "$(<"${TMPDIR_TEST}/etc/redis-password")" != "${REDIS_SECRET}" ]]; then
  echo "FAIL: supplied Redis password was not persisted and rendered" >&2
  exit 1
fi

echo "Test 8: invalid Redis passwords are rejected without echoing the value"
write_stub_aws '{"QT_DOMAIN":"quant.example.com","QT_POSTGRES_PASSWORD":"safeHexPassword0123456789abcdef","QT_ADMIN_USERNAME":"admin","QT_ADMIN_PASSWORD":"safeAdminBase64Value+/==","QT_JWT_SECRET":"safeJwtBase64Value+/==","QT_REDIS_PASSWORD":"not-hex"}'
set +e
BAD_REDIS_OUT="$(PATH="${TMPDIR_TEST}:${PATH}" QT_ENV_FILE="${TMPDIR_TEST}/etc/bad-redis.env" "${DEPLOY_SCRIPT}" --render-env-only 2>&1)"
BAD_REDIS_RC=$?
set -e
if [[ "${BAD_REDIS_RC}" -eq 0 ]] || ! printf '%s' "${BAD_REDIS_OUT}" | grep -Fq "QT_REDIS_PASSWORD"; then
  echo "FAIL: invalid Redis password was not rejected by key name" >&2
  exit 1
fi
if printf '%s' "${BAD_REDIS_OUT}" | grep -Fq "not-hex"; then
  echo "FAIL: invalid Redis password was echoed" >&2
  exit 1
fi

reject_override() {
  local expected="$1" hidden="${2:-}" output
  if output="$(PATH="${TMPDIR_TEST}:${PATH}" QT_ENV_FILE="${ENV_OUT}" "${DEPLOY_SCRIPT}" --render-env-only 2>&1)"; then
    echo "FAIL: invalid production override was accepted" >&2
    exit 1
  fi
  if [[ "${output}" != *"${expected}"* || ( -n "${hidden}" && "${output}" == *"${hidden}"* ) ]]; then
    echo "FAIL: production override did not produce the expected redacted error" >&2
    exit 1
  fi
  cmp -s "${ENV_OUT}" "${TMPDIR_TEST}/original.env"
}

echo "Test 9: override files must be root-owned, mode 0600, and not symlinks"
write_stub_aws "${PAYLOAD_OK}"
cp "${ENV_OUT}" "${TMPDIR_TEST}/original.env"
(umask 077; printf '%s\n' 'QT_EXCHANGE_MODE=testnet' > "${QT_ENV_OVERRIDES_FILE}")
if [[ "${EUID}" -eq 0 ]]; then
  chown 65534 "${QT_ENV_OVERRIDES_FILE}"
fi
reject_override "root-owned regular file with mode 0600"

if [[ "${EUID}" -eq 0 ]]; then
  chown 0 "${QT_ENV_OVERRIDES_FILE}"
  chmod 0644 "${QT_ENV_OVERRIDES_FILE}"
  reject_override "root-owned regular file with mode 0600"
  chmod 0600 "${QT_ENV_OVERRIDES_FILE}"
  mv "${QT_ENV_OVERRIDES_FILE}" "${TMPDIR_TEST}/override-target"
  ln -s "${TMPDIR_TEST}/override-target" "${QT_ENV_OVERRIDES_FILE}"
  reject_override "Cannot open production overrides file"
  rm "${QT_ENV_OVERRIDES_FILE}"
  mv "${TMPDIR_TEST}/override-target" "${QT_ENV_OVERRIDES_FILE}"

  echo "Test 10: override values use secret validation and failed renders preserve prod.env"
  printf '%s\n' 'QT_ADMIN_PASSWORD=private#override' > "${QT_ENV_OVERRIDES_FILE}"
  reject_override "QT_ADMIN_PASSWORD" 'private#override'
  printf '%s\n' 'QT_POSTGRES_PASSWORD=private@override' > "${QT_ENV_OVERRIDES_FILE}"
  reject_override "QT_POSTGRES_PASSWORD" 'private@override'
  printf '%s\n' 'QT_REDIS_PASSWORD=private_override' > "${QT_ENV_OVERRIDES_FILE}"
  reject_override "QT_REDIS_PASSWORD" 'private_override'
  printf '%s\n' '-QT_JWT_SECRET' > "${QT_ENV_OVERRIDES_FILE}"
  reject_override "Missing required secret keys: QT_JWT_SECRET"
  printf '%s\n' 'COMPOSE_FILE=private_override' > "${QT_ENV_OVERRIDES_FILE}"
  reject_override "Invalid production override at line 1" 'private_override'
  printf '%s\n' '-QT_LIVE_TRADING=private_override' > "${QT_ENV_OVERRIDES_FILE}"
  reject_override "Invalid production override at line 1" 'private_override'

  echo "Test 11: host overrides replace, add and remove supported keys without echoing values"
  PAYLOAD_LIVE="$(python3 -c '
import json, sys
payload = json.loads(sys.argv[1])
payload.update(QT_EXCHANGE_MODE="live", QT_LIVE_TRADING="real-money", QT_BINANCE_LIVE_API_KEY="unused-live-key")
print(json.dumps(payload))
' "${PAYLOAD_OK}")"
  write_stub_aws "${PAYLOAD_LIVE}"
  printf '%s\n' 'QT_EXCHANGE_MODE=testnet' 'QT_BINANCE_SANDBOX=demo' 'QT_TRAINING_ENABLED=1' \
    '-QT_LIVE_TRADING' 'QT_FIRECRAWL_API_KEY=override+=value' > "${QT_ENV_OVERRIDES_FILE}"
  OUT="$(PATH="${TMPDIR_TEST}:${PATH}" QT_ENV_FILE="${ENV_OUT}" "${DEPLOY_SCRIPT}" --render-env-only 2>&1)"
  grep -qxF 'QT_EXCHANGE_MODE=testnet' "${ENV_OUT}"
  grep -qxF 'QT_BINANCE_SANDBOX=demo' "${ENV_OUT}"
  grep -qxF 'QT_TRAINING_ENABLED=1' "${ENV_OUT}"
  grep -qxF 'QT_BINANCE_LIVE_API_KEY=unused-live-key' "${ENV_OUT}"
  grep -qxF 'QT_FIRECRAWL_API_KEY=override+=value' "${ENV_OUT}"
  if grep -q '^QT_LIVE_TRADING=' "${ENV_OUT}" || [[ "${OUT}" == *'override+=value'* ]]; then
    echo "FAIL: live confirmation was not removed or an override value was logged" >&2
    exit 1
  fi
  [[ "$(stat -c '%a' "${ENV_OUT}")" == "600" ]]
else
  echo "Skipping root-only override success and validation cases; run as root to exercise them."
fi

echo "Test 12: real deploy renders non-secret git provenance for Compose"
rm -f "${QT_ENV_OVERRIDES_FILE}"
write_stub_aws "${PAYLOAD_OK}"
cat > "${TMPDIR_TEST}/docker" <<EOF
#!/usr/bin/env bash
printf '%s\n' "\$*" > "${TMPDIR_TEST}/docker-args"
{
  printf 'QT_DEPLOY_REVISION=%s\n' "\${QT_DEPLOY_REVISION}"
  printf 'QT_DEPLOY_BRANCH=%s\n' "\${QT_DEPLOY_BRANCH}"
  printf 'QT_DEPLOY_DIRTY=%s\n' "\${QT_DEPLOY_DIRTY}"
  printf 'QT_DEPLOYED_AT=%s\n' "\${QT_DEPLOYED_AT}"
} > "${TMPDIR_TEST}/docker-env"
EOF
chmod +x "${TMPDIR_TEST}/docker"
ENV_DEPLOY="${TMPDIR_TEST}/etc/deploy.env"
PATH="${TMPDIR_TEST}:${PATH}" QT_ENV_FILE="${ENV_DEPLOY}" "${DEPLOY_SCRIPT}" >/dev/null
EXPECTED_REVISION="$(git -C "${SCRIPT_DIR}/.." rev-parse HEAD)"
[[ "$(sed -n 's/^QT_DEPLOY_REVISION=//p' "${TMPDIR_TEST}/docker-env")" == "${EXPECTED_REVISION}" ]]
[[ "$(sed -n 's/^QT_DEPLOY_DIRTY=//p' "${TMPDIR_TEST}/docker-env")" =~ ^[01]$ ]]
[[ "$(sed -n 's/^QT_DEPLOY_BRANCH=//p' "${TMPDIR_TEST}/docker-env")" != "" ]]
[[ "$(sed -n 's/^QT_DEPLOYED_AT=//p' "${TMPDIR_TEST}/docker-env")" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$ ]]
if grep -q '^QT_DEPLOY_REVISION=' "${ENV_DEPLOY}"; then
  echo "FAIL: deploy provenance was persisted where it could become stale" >&2
  exit 1
fi
grep -Fq 'up --build -d --wait' "${TMPDIR_TEST}/docker-args"
if grep -Fq "${ADMIN_B64}" "${TMPDIR_TEST}/docker-args"; then
  echo "FAIL: secret appeared in docker invocation" >&2
  exit 1
fi

echo "All deploy-aws.sh tests passed!"
