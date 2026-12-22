# shellcheck shell=bash
# Source this file before a production Compose build. It exports non-secret deploy
# provenance for the backend image; executing it in a child shell has no effect.

_DEPLOY_SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
_DEPLOY_REPO_ROOT="$(cd "${_DEPLOY_SCRIPT_DIR}/.." && pwd)"

if command -v git >/dev/null 2>&1 && git -c safe.directory="${_DEPLOY_REPO_ROOT}" -C "${_DEPLOY_REPO_ROOT}" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  QT_DEPLOY_REVISION="$(git -c safe.directory="${_DEPLOY_REPO_ROOT}" -C "${_DEPLOY_REPO_ROOT}" rev-parse HEAD)"
  QT_DEPLOY_BRANCH="$(git -c safe.directory="${_DEPLOY_REPO_ROOT}" -C "${_DEPLOY_REPO_ROOT}" symbolic-ref --quiet --short HEAD || printf 'detached')"
  if [[ ! "${QT_DEPLOY_BRANCH}" =~ ^[A-Za-z0-9._/-]+$ ]]; then
    QT_DEPLOY_BRANCH=unknown
  fi
  if [[ -z "$(git -c safe.directory="${_DEPLOY_REPO_ROOT}" -C "${_DEPLOY_REPO_ROOT}" status --porcelain)" ]]; then
    QT_DEPLOY_DIRTY=0
  else
    QT_DEPLOY_DIRTY=1
  fi
  export QT_DEPLOY_REVISION QT_DEPLOY_BRANCH QT_DEPLOY_DIRTY
fi

QT_DEPLOYED_AT="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
export QT_DEPLOYED_AT
unset _DEPLOY_SCRIPT_DIR _DEPLOY_REPO_ROOT
