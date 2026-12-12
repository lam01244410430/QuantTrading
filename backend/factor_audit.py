"""Verify pinned per-symbol factor versions against local synthetic fixtures."""

import argparse
import json
import math
import re
from hashlib import sha256
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_FIXTURES = "backend/tests/fixtures/factor_audit"
_PILOTS = ("momentum", "volatility")
_HASH_FIELDS = ("source_sha256", "panel_sha256", "expected_sha256")
_ABS_TOL = "0.000000000001"


def _unique_object(pairs: list[tuple[str, object]]) -> dict:
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate JSON key")
    return obj


def _read_lf(path: Path) -> bytes:
    data = path.read_bytes()
    data.decode("utf-8")
    if b"\r" in data or data.startswith(b"\xef\xbb\xbf"):
        raise ValueError("expected UTF-8 with LF line endings and no BOM")
    return data


def _read_local(relative: str) -> bytes:
    parts = relative.split("/")
    if any(part in ("", ".", "..") for part in parts) or "\\" in relative or not relative.isprintable():
        raise ValueError("expected canonical repository-relative path")
    path = _ROOT.joinpath(*parts)
    if path.resolve() != path or not path.is_file():
        raise ValueError("expected a regular local file without symlink aliases")
    return _read_lf(path)


def _is_digest(value: object) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def _valid_entry(entry: dict, factor_key: str) -> bool:
    panel_id = f"{factor_key}-v1"
    fixed = {
        "schema_version": 1,
        "factor_key": factor_key,
        "formula_version": 1,
        "mode": "per_symbol",
        "source_path": f"{_FIXTURES}/{panel_id}.formula.md",
        "panel_id": panel_id,
        "abs_tol": _ABS_TOL,
    }
    if (
        entry.keys() != fixed.keys() | set(_HASH_FIELDS) | {"source_ref", "implementation_sources"}
        or any(type(entry[key]) is not type(value) or entry[key] != value for key, value in fixed.items())
        or not all(_is_digest(entry[key]) for key in _HASH_FIELDS)
        or entry["source_ref"] != f"sha256:{entry['source_sha256']}"
    ):
        return False

    sources = entry["implementation_sources"]
    if not isinstance(sources, list) or not all(
        isinstance(item, dict) and item.keys() == {"path", "sha256"}
        and isinstance(item["path"], str) and _is_digest(item["sha256"])
        for item in sources
    ):
        return False
    paths = {item["path"] for item in sources}
    return len(paths) == len(sources) and "backend/features.py" in paths


def _finite_number(value: object) -> bool:
    return type(value) in (int, float) and math.isfinite(value)


def _same_values(actual: object, expected: list, tolerance: float) -> bool:
    return isinstance(actual, list) and len(actual) == len(expected) and all(
        left is None if right is None else (
            _finite_number(left) and math.isclose(left, right, abs_tol=tolerance, rel_tol=0)
        )
        for left, right in zip(actual, expected)
    )


def _behavior_checks(factor_key: str, panel: object, expected: object, tolerance: float) -> list[str]:
    if not isinstance(panel, dict) or not isinstance(expected, dict) or not panel or panel.keys() != expected.keys():
        return ["fixture_invalid"]

    from . import features

    failures = []
    for case_id, case in sorted(panel.items()):
        if (
            not isinstance(case, dict) or case.keys() != {"period", "bars"}
            or type(case["period"]) is not int or not isinstance(case["bars"], list)
            or not all(isinstance(bar, dict) for bar in case["bars"])
        ):
            failures.append(f"fixture_invalid:{case_id}")
            continue
        period, bars = case["period"], case["bars"]
        wanted = expected[case_id]

        def evaluate(series):
            try:
                return features.compute(factor_key, period, [bar.copy() for bar in series])
            except Exception as error:
                return type(error).__name__

        actual = evaluate(bars)
        if wanted in ("KeyError", "TypeError", "ValueError"):
            if actual != wanted:
                failures.append(f"expected_error_mismatch:{case_id}")
            continue

        if (
            not isinstance(wanted, list) or len(wanted) != len(bars)
            or not all(value is None or _finite_number(value) for value in wanted)
            or not all(_finite_number(bar.get("close")) and bar["close"] > 0 for bar in bars)
        ):
            failures.append(f"fixture_invalid:{case_id}")
            continue
        if not _same_values(actual, wanted, tolerance):
            failures.append(f"expected_values_mismatch:{case_id}")
            continue

        changed = [
            {**bar, "close": bar["close"] * (index + 2) + 1000}
            for index, bar in enumerate(bars)
        ]
        for end in range(len(bars)):
            prefix = actual[:end]
            if not _same_values(evaluate(bars[:end]), prefix, tolerance):
                failures.append(f"prefix_mismatch:{case_id}")
                break
        for end in range(1, len(bars)):
            perturbed = evaluate(bars[:end] + changed[end:])
            if (
                not isinstance(perturbed, list) or len(perturbed) != len(bars)
                or not _same_values(perturbed[:end], actual[:end], tolerance)
            ):
                failures.append(f"future_mismatch:{case_id}")
                break
    return failures


def audit_factor(catalog_path: Path, factor_key: str) -> dict:
    """Audit one pilot factor. Report observed hashes when files can be read."""
    failures: list[str] = []
    report = {
        "factor_key": factor_key,
        "formula_version": 1,
        "source_sha256": "",
        "panel_sha256": "",
        "implementation_sha256": "",
        "expected_sha256": "",
        "status": "fail",
        "failed_checks": failures,
    }
    try:
        catalog = json.loads(_read_lf(catalog_path), object_pairs_hook=_unique_object)
    except (OSError, ValueError):
        catalog = None
    if not isinstance(catalog, list) or not all(isinstance(entry, dict) for entry in catalog):
        failures.append("catalog_invalid")
        return report
    matches = [entry for entry in catalog if entry.get("factor_key") == factor_key]
    if factor_key not in _PILOTS or len(matches) != 1:
        failures.append("catalog_entry_missing_or_ambiguous")
        return report
    entry = matches[0]
    if not _valid_entry(entry, factor_key):
        failures.append("catalog_metadata_invalid")
        return report

    base = f"{_FIXTURES}/{entry['panel_id']}"
    asset_paths = {
        "source_sha256": entry["source_path"],
        "panel_sha256": f"{base}.panel.json",
        "expected_sha256": f"{base}.expected.json",
    }
    assets = {}
    for field, relative in asset_paths.items():
        try:
            assets[field] = _read_local(relative)
        except (OSError, ValueError, RuntimeError):
            failures.append(f"{field}_unavailable")
            continue
        report[field] = sha256(assets[field]).hexdigest()
        if report[field] != entry[field]:
            failures.append(f"{field}_mismatch")

    declared = sorted(entry["implementation_sources"], key=lambda item: item["path"])
    try:
        observed = [
            {"path": item["path"], "sha256": sha256(_read_local(item["path"])).hexdigest()}
            for item in declared
        ]
    except (OSError, ValueError, RuntimeError):
        failures.append("implementation_sha256_unavailable")
    else:
        canonical = json.dumps(observed, sort_keys=True, separators=(",", ":")).encode("utf-8")
        report["implementation_sha256"] = sha256(canonical).hexdigest()
        if observed != declared:
            failures.append("implementation_sha256_mismatch")

    if not failures:
        try:
            panel = json.loads(assets["panel_sha256"], object_pairs_hook=_unique_object)
            expected = json.loads(assets["expected_sha256"], object_pairs_hook=_unique_object)
            failures.extend(_behavior_checks(factor_key, panel, expected, float(entry["abs_tol"])))
        except (ValueError, OverflowError):
            failures.append("fixture_invalid")
        except (ImportError, SyntaxError):
            failures.append("implementation_import_failed")
    if not failures:
        report["status"] = "pass"
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", type=Path, required=True)
    parser.add_argument("--factor", required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    report = audit_factor(args.catalog, args.factor)
    payload = json.dumps(report, sort_keys=True, indent=2) + "\n"
    args.out.write_bytes(payload.encode("utf-8"))
    return int(report["status"] != "pass")


if __name__ == "__main__":
    raise SystemExit(main())
