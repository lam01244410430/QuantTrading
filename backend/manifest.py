"""Build and verify backtest provenance manifests."""

import json
import os
import subprocess
from collections.abc import Mapping
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path


def _canonical_config(config: Mapping) -> bytes:
    return json.dumps(dict(config), sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")


def _code_version() -> str:
    version = os.getenv("QT_CODE_VERSION")
    if version is not None:
        return version
    try:
        found = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=Path(__file__).resolve().parent,
            timeout=5, check=True, capture_output=True, text=True,
        )
        return found.stdout.strip() or "unknown"
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return "unknown"


def build_manifest(
    *,
    config: Mapping,
    data_sha256: str,
    code_version: str | None = None,
    extra: Mapping | None = None,
) -> dict:
    """Record the canonical config hash, input data hash and code version."""
    canonical = _canonical_config(config)
    return {
        "manifest_version": 1,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "config": json.loads(canonical),
        "config_sha256": sha256(canonical).hexdigest(),
        "data_sha256": data_sha256,
        "code_version": _code_version() if code_version is None else code_version,
        "extra": dict(extra) if extra is not None else {},
    }


def verify_manifest(
    manifest: object,
    *,
    config: Mapping,
    data_sha256: str,
    code_version: str | None = None,
) -> list[str]:
    """Return the names of missing or mismatched provenance fields."""
    if not isinstance(manifest, Mapping):
        return ["manifest"]
    expected = {"config_sha256": sha256(_canonical_config(config)).hexdigest(), "data_sha256": data_sha256}
    if code_version is not None:
        expected["code_version"] = code_version
    return [field for field, value in expected.items() if manifest.get(field) != value]
