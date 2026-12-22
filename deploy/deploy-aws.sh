#!/usr/bin/env bash
set -euo pipefail
umask 077

# Loads production secrets from AWS Secrets Manager into a mode-600 env file
# (never echoed or logged) and deploys the production Docker Compose stack.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

SECRET_ID="${QT_AWS_SECRET_ID:-quanttrading/prod}"
ENV_FILE="${QT_ENV_FILE:-/etc/quanttrading/prod.env}"
OVERRIDES_FILE="${QT_ENV_OVERRIDES_FILE:-/etc/quanttrading/prod.overrides.env}"
AWS_REGION_VAL="${AWS_REGION:-${AWS_DEFAULT_REGION:-}}"
RENDER_ONLY=0

for arg in "$@"; do
  case "${arg}" in
    --render-env-only)
      RENDER_ONLY=1
      ;;
    *)
      echo "Unknown argument: ${arg}" >&2
      exit 2
      ;;
  esac
done

command -v aws >/dev/null 2>&1 || { echo "aws CLI is required" >&2; exit 1; }
command -v python3 >/dev/null 2>&1 || { echo "python3 is required" >&2; exit 1; }
command -v openssl >/dev/null 2>&1 || { echo "openssl is required" >&2; exit 1; }
if [[ "${RENDER_ONLY}" -eq 0 ]]; then
  command -v docker >/dev/null 2>&1 || { echo "docker is required" >&2; exit 1; }
fi

ENV_DIR="$(dirname "${ENV_FILE}")"
if [[ ! -d "${ENV_DIR}" ]]; then
  mkdir -m 700 -p "${ENV_DIR}"
fi

TMP_ENV="$(mktemp "${ENV_DIR}/.prod.env.XXXXXX")"
chmod 600 "${TMP_ENV}"
cleanup() {
  rm -f "${TMP_ENV}"
}
trap cleanup EXIT

AWS_ARGS=(secretsmanager get-secret-value --secret-id "${SECRET_ID}" --query SecretString --output text)
if [[ -n "${AWS_REGION_VAL}" ]]; then
  AWS_ARGS+=(--region "${AWS_REGION_VAL}")
fi

aws "${AWS_ARGS[@]}" | python3 -c '
import json
import os
import re
import stat
import sys

REQUIRED_KEYS = (
    "QT_POSTGRES_PASSWORD",
    "QT_ADMIN_USERNAME",
    "QT_ADMIN_PASSWORD",
    "QT_JWT_SECRET",
    "QT_DOMAIN",
)

OPTIONAL_KEYS = (
    "QT_REDIS_PASSWORD",
    "QT_EXCHANGE_MODE",
    "QT_BINANCE_TESTNET_API_KEY",
    "QT_BINANCE_TESTNET_API_SECRET",
    "QT_BINANCE_SANDBOX",
    "QT_LIVE_TRADING",
    "QT_BINANCE_LIVE_API_KEY",
    "QT_BINANCE_LIVE_API_SECRET",
    "QT_CREDENTIALS_KEY",
    "QT_TRAINING_ENABLED",
    "QT_TRAINING_MAX_SYMBOLS",
    "QT_TRAINING_MIN_QUOTE_VOLUME",
    "QT_TRAINING_MAX_MIN_NOTIONAL",
    "QT_TRAINING_RISK_PCT",
    "QT_TRAINING_MAX_POSITIONS",
    "QT_TRAINING_STOP_ATR",
    "QT_TRAINING_TAKE_ATR",
    "QT_TRAINING_MAX_HOURS",
    "QT_TRAINING_EXCLUDE_BASES",
    "QT_FIRECRAWL_API_KEY",
    "QT_TELEGRAM_BOT_TOKEN",
    "QT_TELEGRAM_CHAT_ID",
    "QT_GCP_PROJECT",
    "QT_VERTEX_LOCATION",
    "QT_GEMINI_MODEL",
    "QT_EMBEDDING_MODEL",
    "QT_LOGIN_LIMIT",
    "QT_LOGIN_WINDOW_SECONDS",
    "QT_TRUSTED_PROXY_CIDRS",
    "QT_WEB_TRUSTED_PROXY_CIDRS",
    "QT_BFF_SUBNET",
    "QT_BFF_IP_RANGE",
    "QT_WEB_BFF_IP",
    "QT_CADDY_BFF_IP",
    "QT_BACKUP_S3_BUCKET",
    "QT_BACKUP_S3_PREFIX",
    "QT_BACKUP_KMS_KEY_ID",
    "AWS_REGION",
)

FORBIDDEN_CHARS = set("$\x27\"`\\#")
POSTGRES_URL_UNSAFE = set("@/:?%")

out_path, overrides_path = sys.argv[1:]
raw = sys.stdin.read()
try:
    data = json.loads(raw)
except json.JSONDecodeError as exc:
    sys.stderr.write("Secrets Manager payload is not valid JSON\n")
    raise SystemExit(1) from exc

if not isinstance(data, dict):
    sys.stderr.write("Secrets Manager payload must be a JSON object\n")
    raise SystemExit(1)

def apply_overrides(data, path):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return
    except OSError:
        sys.exit("Cannot open production overrides file")

    allowed_keys = set(REQUIRED_KEYS + OPTIONAL_KEYS)
    with os.fdopen(fd, encoding="utf-8", newline="") as fh:
        metadata = os.fstat(fh.fileno())
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_uid != 0 or stat.S_IMODE(metadata.st_mode) != 0o600:
            sys.exit("Production overrides must be a root-owned regular file with mode 0600")
        try:
            for number, raw_line in enumerate(fh, 1):
                line = raw_line.removesuffix("\n")
                if not line or line.startswith("#"):
                    continue
                remove = line.startswith("-")
                key, separator, value = line[1:].partition("=") if remove else line.partition("=")
                if key not in allowed_keys or bool(separator) == remove:
                    sys.exit(f"Invalid production override at line {number}: expected a supported KEY=VALUE or -KEY")
                if remove:
                    data.pop(key, None)
                else:
                    data[key] = value
        except (OSError, UnicodeError):
            sys.exit("Cannot read production overrides file as UTF-8")


apply_overrides(data, overrides_path)

missing = [k for k in REQUIRED_KEYS if not isinstance(data.get(k), str) or not data[k].strip()]
if missing:
    sys.stderr.write("Missing required secret keys: " + ", ".join(missing) + "\n")
    raise SystemExit(1)

lines = []
for key in (*REQUIRED_KEYS, *OPTIONAL_KEYS):
    if key not in data or data[key] is None:
        continue
    val = str(data[key])
    if key == "QT_REDIS_PASSWORD" and not val:
        continue
    if key == "QT_REDIS_PASSWORD" and not re.fullmatch(r"[0-9a-f]{64}", val):
        sys.stderr.write("Secret key QT_REDIS_PASSWORD must be 64 lowercase hex characters (use openssl rand -hex 32)\n")
        raise SystemExit(1)
    if any(ch in FORBIDDEN_CHARS or ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in val):
        sys.stderr.write(
            f"Secret key {key} contains disallowed characters for Docker Compose env-file "
            "(no $, quotes, backticks, backslashes, #, whitespace, or control chars; "
            "use openssl rand -base64 32)\n"
        )
        raise SystemExit(1)
    if key == "QT_POSTGRES_PASSWORD" and any(ch in POSTGRES_URL_UNSAFE for ch in val):
        sys.stderr.write(
            "Secret key QT_POSTGRES_PASSWORD contains URL-reserved characters (@, /, :, ?, %); "
            "use openssl rand -hex 32 or URL-safe base64\n"
        )
        raise SystemExit(1)
    lines.append(f"{key}={val}\n")

fd = os.open(out_path, os.O_WRONLY | os.O_TRUNC, 0o600)
with os.fdopen(fd, "w", encoding="utf-8") as fh:
    fh.writelines(lines)
' "${TMP_ENV}" "${OVERRIDES_FILE}"

REDIS_PASSWORD_FILE="${ENV_DIR}/redis-password"
if [[ "${REDIS_PASSWORD_FILE}" == "/etc/quanttrading/redis-password" && "${EUID}" -ne 0 ]]; then
  echo "deploy must run as root to manage ${REDIS_PASSWORD_FILE}" >&2
  exit 1
fi
if grep -q '^QT_REDIS_PASSWORD=' "${TMP_ENV}"; then
  REDIS_PASSWORD="$(sed -n 's/^QT_REDIS_PASSWORD=//p' "${TMP_ENV}")"
elif [[ -f "${REDIS_PASSWORD_FILE}" ]]; then
  REDIS_PASSWORD="$(<"${REDIS_PASSWORD_FILE}")"
else
  REDIS_PASSWORD="$(openssl rand -hex 32)"
  printf 'QT_REDIS_PASSWORD=%s\n' "${REDIS_PASSWORD}" >> "${TMP_ENV}"
fi
if [[ ! "${REDIS_PASSWORD}" =~ ^[0-9a-f]{64}$ ]]; then
  echo "Stored Redis password must be 64 lowercase hex characters" >&2
  exit 1
fi
if ! grep -q '^QT_REDIS_PASSWORD=' "${TMP_ENV}"; then
  printf 'QT_REDIS_PASSWORD=%s\n' "${REDIS_PASSWORD}" >> "${TMP_ENV}"
fi
if [[ ! -f "${REDIS_PASSWORD_FILE}" ]] || [[ "$(<"${REDIS_PASSWORD_FILE}")" != "${REDIS_PASSWORD}" ]]; then
  REDIS_TMP="$(mktemp "${ENV_DIR}/.redis-password.XXXXXX")"
  chmod 600 "${REDIS_TMP}"
  printf '%s\n' "${REDIS_PASSWORD}" > "${REDIS_TMP}"
  mv -f "${REDIS_TMP}" "${REDIS_PASSWORD_FILE}"
fi
chmod 600 "${REDIS_PASSWORD_FILE}"
if [[ "${EUID}" -eq 0 ]]; then
  chown root:root "${REDIS_PASSWORD_FILE}"
fi
unset REDIS_PASSWORD

chmod 600 "${TMP_ENV}"
mv -f "${TMP_ENV}" "${ENV_FILE}"
chmod 600 "${ENV_FILE}"
echo "Wrote mode-600 environment file to ${ENV_FILE} from Secrets Manager (${SECRET_ID})."

if [[ "${RENDER_ONLY}" -eq 1 ]]; then
  exit 0
fi

cd "${REPO_ROOT}"
# Build-time provenance is intentionally shell-exported rather than persisted in prod.env:
# a stale file must never make a manually built image look like the wrong revision.
source "${SCRIPT_DIR}/export-revision.sh"

COMPOSE_ARGS=(-f docker-compose.yml -f docker-compose.prod.yml)
if [[ -f "${REPO_ROOT}/deploy/gcp-wif.json" ]]; then
  COMPOSE_ARGS+=(-f docker-compose.gcp.yml)
fi
# Production runs the stream collector; COMPOSE_PROFILES= (empty) deploys without it
# (an already running collector must then be stopped by hand).
export COMPOSE_PROFILES="${COMPOSE_PROFILES-stream}"
docker compose "${COMPOSE_ARGS[@]}" --env-file "${ENV_FILE}" up --build -d --wait

echo "Production Compose stack is up and healthy."
