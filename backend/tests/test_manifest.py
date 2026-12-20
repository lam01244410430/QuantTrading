import subprocess
from datetime import datetime, timedelta
from hashlib import sha256
from types import MappingProxyType

import pytest

from backend.manifest import build_manifest, verify_manifest
from backend.schemas import Manifest


def test_manifest_hash_matches_canonical_json_and_ignores_config_key_order():
    config = MappingProxyType({"symbol": "BTCUSDT", "params": {"slow": 8, "fast": 2}})
    manifest = build_manifest(config=config, data_sha256="data", code_version="version", extra={"label": "test"})

    assert Manifest.model_validate(manifest).model_dump(mode="json") == manifest
    assert manifest["manifest_version"] == 1
    assert datetime.fromisoformat(manifest["created_at"]).utcoffset() == timedelta(0)
    assert manifest["config"] == config
    assert manifest["config_sha256"] == sha256(b'{"params":{"fast":2,"slow":8},"symbol":"BTCUSDT"}').hexdigest()
    assert manifest["extra"] == {"label": "test"}
    assert verify_manifest(
        manifest, config={"params": {"fast": 2, "slow": 8}, "symbol": "BTCUSDT"},
        data_sha256="data", code_version="version",
    ) == []


@pytest.mark.parametrize(("changed", "mismatch"), [
    ({"config": {"fee_rate": "0.002"}}, "config_sha256"),
    ({"data_sha256": "other data"}, "data_sha256"),
    ({"code_version": "other version"}, "code_version"),
])
def test_manifest_reports_a_mismatch_by_field(changed, mismatch):
    inputs = {"config": {"fee_rate": "0.001"}, "data_sha256": "data", "code_version": "version"}
    manifest = build_manifest(**inputs)

    assert verify_manifest(manifest, **{**inputs, **changed}) == [mismatch]


def test_manifest_reports_missing_fields_and_only_checks_code_version_when_requested():
    inputs = {"config": {}, "data_sha256": "data"}
    assert verify_manifest({}, **inputs, code_version="version") == ["config_sha256", "data_sha256", "code_version"]
    assert verify_manifest({}, **inputs) == ["config_sha256", "data_sha256"]
    manifest = build_manifest(**inputs, code_version="version")
    del manifest["code_version"]
    assert verify_manifest(manifest, **inputs) == []


def test_manifest_verifies_typed_fingerprint_policy_and_freeze_provenance():
    inputs = {
        "config": {"fee_rate": "0.001"},
        "data_sha256": "legacy-data",
        "code_version": "version",
        "data_fingerprint_v2": "fingerprint-v2",
        "policy_version": "rotation-policy-v2",
        "freeze_sha256": "frozen-artifact",
        "frozen_params_sha256": "frozen-params",
    }
    manifest = build_manifest(**inputs)

    assert Manifest.model_validate(manifest).model_dump(mode="json") == manifest
    assert verify_manifest(manifest, **inputs) == []
    for field in (
        "data_fingerprint_v2",
        "policy_version",
        "freeze_sha256",
        "frozen_params_sha256",
    ):
        changed = dict(inputs)
        changed[field] = f"other-{field}"
        assert verify_manifest(manifest, **changed) == [field]
    del manifest["freeze_sha256"]
    assert verify_manifest(manifest, **inputs) == ["freeze_sha256"]


def test_manifest_reports_non_mapping_input():
    for manifest in (None, []):
        assert verify_manifest(manifest, config={}, data_sha256="data") == ["manifest"]


@pytest.mark.parametrize("failure", [FileNotFoundError(), subprocess.TimeoutExpired("git", 5)])
def test_manifest_code_version_fails_soft_without_git(monkeypatch, failure):
    monkeypatch.delenv("QT_CODE_VERSION", raising=False)

    def unavailable(command, *, timeout, **_options):
        assert command == ["git", "rev-parse", "HEAD"]
        assert timeout == 5
        raise failure

    monkeypatch.setattr(subprocess, "run", unavailable)
    assert build_manifest(config={}, data_sha256="data")["code_version"] == "unknown"


def test_manifest_code_version_prefers_explicit_then_environment_then_git(monkeypatch):
    monkeypatch.setenv("QT_CODE_VERSION", "environment")

    def git(command, **_options):
        return subprocess.CompletedProcess(command, 0, "git-version\n")

    monkeypatch.setattr(subprocess, "run", git)
    assert build_manifest(config={}, data_sha256="data", code_version="explicit")["code_version"] == "explicit"
    assert build_manifest(config={}, data_sha256="data")["code_version"] == "environment"
    monkeypatch.delenv("QT_CODE_VERSION")
    assert build_manifest(config={}, data_sha256="data")["code_version"] == "git-version"
