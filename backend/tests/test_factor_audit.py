import json
import shutil
import subprocess
import sys
from hashlib import sha256
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CATALOG = Path("backend/factor_catalog.json")
FIXTURES = Path("backend/tests/fixtures/factor_audit")
FEATURES = Path("backend/features.py")
PILOTS = ("momentum", "volatility")


def _audit(root, factor, out):
    result = subprocess.run(
        [sys.executable, "-m", "backend.factor_audit", "--catalog", str(CATALOG),
         "--factor", factor, "--out", str(out)],
        cwd=root, capture_output=True, text=True, timeout=10,
    )
    assert out.is_file(), result.stderr
    return result.returncode, json.loads(out.read_bytes())


def _digest(path):
    return sha256(path.read_bytes()).hexdigest()


def _read_catalog(root):
    return json.loads((root / CATALOG).read_bytes())


def _write_catalog(root, catalog):
    (root / CATALOG).write_text(json.dumps(catalog), encoding="utf-8")


@pytest.fixture
def checkout(tmp_path):
    root = tmp_path / "checkout"
    (root / FIXTURES.parent).mkdir(parents=True)
    shutil.copytree(ROOT / FIXTURES, root / FIXTURES)
    for relative in (
        CATALOG, FEATURES, Path("backend/__init__.py"), Path("backend/factor_audit.py"),
        Path("backend/strategies.py"),
    ):
        shutil.copyfile(ROOT / relative, root / relative)
    return root


@pytest.mark.parametrize("factor", PILOTS)
def test_provenance_cli_reports_observed_hashes_and_reproduces_bytes(tmp_path, factor):
    code, report = _audit(ROOT, factor, tmp_path / "first.json")
    assert code == 0
    entry = next(item for item in _read_catalog(ROOT) if item["factor_key"] == factor)
    for field, relative in (
        ("source_sha256", entry["source_path"]),
        ("panel_sha256", FIXTURES / f"{entry['panel_id']}.panel.json"),
        ("expected_sha256", FIXTURES / f"{entry['panel_id']}.expected.json"),
    ):
        assert report[field] == entry[field] == _digest(ROOT / relative)
    manifest = sorted(entry["implementation_sources"], key=lambda item: item["path"])
    for item in manifest:
        assert item["sha256"] == _digest(ROOT / item["path"])
    canonical = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode("utf-8")
    assert report == {
        "factor_key": factor,
        "formula_version": 1,
        "source_sha256": entry["source_sha256"],
        "panel_sha256": entry["panel_sha256"],
        "implementation_sha256": sha256(canonical).hexdigest(),
        "expected_sha256": entry["expected_sha256"],
        "status": "pass",
        "failed_checks": [],
    }
    assert _audit(ROOT, factor, tmp_path / "second.json") == (0, report)
    assert (tmp_path / "first.json").read_bytes() == (tmp_path / "second.json").read_bytes()


@pytest.mark.parametrize("field", ["source", "panel", "expected"])
def test_provenance_fixture_drift_fails(checkout, tmp_path, field):
    suffix = {"source": "formula.md", "panel": "panel.json", "expected": "expected.json"}[field]
    path = checkout / FIXTURES / f"momentum-v1.{suffix}"
    path.write_bytes(path.read_bytes() + b"\n")
    code, report = _audit(checkout, "momentum", tmp_path / "audit.json")
    assert code != 0
    assert report["status"] == "fail"
    assert report[f"{field}_sha256"] == _digest(path)
    assert report["failed_checks"] == [f"{field}_sha256_mismatch"]


def test_provenance_drift_in_declared_helper_fails(checkout, tmp_path):
    helper = Path("backend/strategies.py")
    catalog = _read_catalog(checkout)
    catalog[0]["implementation_sources"].append(
        {"path": helper.as_posix(), "sha256": _digest(checkout / helper)}
    )
    _write_catalog(checkout, catalog)
    out = tmp_path / "audit.json"
    code, original = _audit(checkout, "momentum", out)
    assert code == 0

    path = checkout / helper
    path.write_bytes(path.read_bytes() + b"\n# helper drift\n")
    code, changed = _audit(checkout, "momentum", out)
    assert code != 0
    assert changed["status"] == "fail"
    assert changed["implementation_sha256"] != original["implementation_sha256"]
    assert changed["failed_checks"] == ["implementation_sha256_mismatch"]


@pytest.mark.parametrize("field", [
    "schema_version", "factor_key", "formula_version", "mode", "source_ref", "source_path",
    "source_sha256", "implementation_sources", "panel_id", "panel_sha256", "expected_sha256", "abs_tol",
])
def test_provenance_missing_required_metadata_fails(checkout, tmp_path, field):
    catalog = _read_catalog(checkout)
    del catalog[0][field]
    _write_catalog(checkout, catalog)
    code, report = _audit(checkout, "momentum", tmp_path / "audit.json")
    assert code != 0
    assert report["status"] == "fail"
    assert report["failed_checks"]


@pytest.mark.parametrize(("field", "value"), [
    ("schema_version", True),
    ("formula_version", 2),
    ("mode", "cross_section"),
    ("source_ref", "sha256:" + "f" * 64),
    ("source_path", "backend/features.py"),
    ("source_sha256", "F" * 64),
    ("implementation_sources", []),
    ("panel_id", "../momentum-v1"),
    ("abs_tol", "1e-12"),
])
def test_provenance_noncanonical_metadata_fails(checkout, tmp_path, field, value):
    catalog = _read_catalog(checkout)
    catalog[0][field] = value
    _write_catalog(checkout, catalog)
    code, report = _audit(checkout, "momentum", tmp_path / "audit.json")
    assert code != 0
    assert report["status"] == "fail"
    assert report["failed_checks"]


@pytest.mark.parametrize("path", ["../outside.py", "/outside.py", "backend/./features.py", "backend/link.py"])
def test_provenance_requires_canonical_local_implementation_paths(checkout, tmp_path, path):
    outside = tmp_path / "outside.py"
    outside.write_text("# outside checkout\n", encoding="utf-8")
    (checkout / "backend/link.py").symlink_to(outside)
    catalog = _read_catalog(checkout)
    catalog[0]["implementation_sources"].append({"path": path, "sha256": _digest(outside)})
    _write_catalog(checkout, catalog)
    code, report = _audit(checkout, "momentum", tmp_path / "audit.json")
    assert code != 0
    assert report["status"] == "fail"
    assert report["failed_checks"]


def test_provenance_duplicate_catalog_entry_fails(checkout, tmp_path):
    catalog = _read_catalog(checkout)
    _write_catalog(checkout, [*catalog, catalog[0]])
    code, report = _audit(checkout, "momentum", tmp_path / "audit.json")
    assert code != 0
    assert report["status"] == "fail"
    assert report["failed_checks"]


@pytest.mark.parametrize("factor", PILOTS)
@pytest.mark.parametrize(("mutation", "check"), [
    ("sign_flip", "expected_values_mismatch"),
    ("warmup", "expected_values_mismatch"),
    ("prefix", "prefix_mismatch"),
    ("future", "future_mismatch"),
])
def test_behavioral_drift_fails_even_with_repinned_implementation(
    checkout, tmp_path, factor, mutation, check,
):
    assignment, indentation, second_close = {
        "momentum": ("values[index] = closes[index] / closes[index - period] - 1", 12, 110),
        "volatility": ("values[index] = volatility", 16, 200),
    }[factor]
    added = {
        "sign_flip": ["values[index] = -values[index]"],
        "warmup": ["values[0] = 0.0"],
        "prefix": [
            f"if count == 4 and closes[:2] == [100.0, {second_close}.0]:",
            "    values[index] += 0.25",
        ],
        "future": ["if index == period and max(closes) > 1000:", "    values[index] += 0.25"],
    }[mutation]
    source = checkout / FEATURES
    original = source.read_text(encoding="utf-8")
    modified = original.replace(
        assignment, "\n".join([assignment, *[" " * indentation + line for line in added]]), 1,
    )
    assert modified != original
    source.write_text(modified, encoding="utf-8")
    catalog = _read_catalog(checkout)
    entry = next(item for item in catalog if item["factor_key"] == factor)
    entry["implementation_sources"][0]["sha256"] = _digest(source)
    _write_catalog(checkout, catalog)

    code, report = _audit(checkout, factor, tmp_path / "audit.json")
    assert code != 0
    assert report["status"] == "fail"
    checks = {item.split(":")[0] for item in report["failed_checks"]}
    assert check in checks
    assert "implementation_sha256_mismatch" not in checks
    if mutation in ("prefix", "future"):
        assert "expected_values_mismatch" not in checks


@pytest.mark.parametrize(("value", "expected_status"), [(0.1000000000005, "pass"), (0.100000000002, "fail")])
def test_repinned_expected_values_use_absolute_tolerance(checkout, tmp_path, value, expected_status):
    expected = checkout / FIXTURES / "momentum-v1.expected.json"
    values = json.loads(expected.read_bytes())
    values["trend"][1] = value
    expected.write_text(json.dumps(values), encoding="utf-8")
    catalog = _read_catalog(checkout)
    catalog[0]["expected_sha256"] = _digest(expected)
    _write_catalog(checkout, catalog)

    code, report = _audit(checkout, "momentum", tmp_path / "audit.json")
    assert (code == 0) == (expected_status == "pass")
    assert report["status"] == expected_status
    assert report["failed_checks"] == (
        [] if expected_status == "pass" else ["expected_values_mismatch:trend"]
    )
