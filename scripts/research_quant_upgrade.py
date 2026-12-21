"""Prepare and measure the pre-registered Quant upgrade Q7-A batch.

Public-data only. This script never touches account credentials, bots or orders.
"""

from __future__ import annotations

import argparse
import copy
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.q7a_batch import (  # noqa: E402
    funding_verdict_pending,
    measure_factor_discovery,
    series_from_snapshot,
)
from backend.research_data import (  # noqa: E402
    SnapshotError,
    build_snapshot,
    fetch_funding_archive,
    fetch_spot_klines,
    normalize_funding_rows,
    read_snapshot,
    write_snapshot,
)
from backend.research_governance import (  # noqa: E402
    Q7A_END,
    Q7A_H1_END,
    Q7A_H1_START,
    Q7A_START,
    Q7A_SYMBOLS,
    append_trial_events,
    build_q7a_preregistration,
    ensure_trials_reserved,
    q7a_trials,
    read_json_artifact,
    trial_status,
    validate_or_raise,
    read_ledger,
    write_json_artifact,
)
from backend.research_lab import evaluate_rotation_holdout, freeze_rotation_lab  # noqa: E402
from backend.schemas import RotationRequest, WalkForwardRequest  # noqa: E402


def utc_milliseconds(value: str) -> int:
    moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if moment.tzinfo is None:
        raise ValueError("datetimes must include UTC timezone")
    return int(moment.timestamp() * 1000)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def research_input_payload(snapshot) -> dict:
    """Snapshot identity for retry pinning, ignoring volatile fetch metadata."""
    payload = copy.deepcopy(dict(snapshot))
    payload.pop("sha256", None)
    source = payload.get("source")
    if isinstance(source, dict):
        source = dict(source)
        source.pop("fetched_at", None)
        payload["source"] = source
    return payload


def prepare_snapshot(args) -> int:
    start_ms = utc_milliseconds(args.start)
    end_ms = utc_milliseconds(args.end)
    out_dir = Path(args.out_dir)
    try:
        klines = []
        funding = []
        for symbol in Q7A_SYMBOLS:
            klines.extend(fetch_spot_klines(symbol, "1d", start_ms, end_ms))
            archive_rows = fetch_funding_archive(symbol, start_ms, end_ms)
            funding.extend(normalize_funding_rows(archive_rows, symbol))
        snapshot = build_snapshot(
            klines,
            funding,
            symbols=Q7A_SYMBOLS,
            interval="1d",
            start_ms=start_ms,
            end_ms=end_ms,
            source={
                "kind": "binance_public",
                "spot_api": "https://data-api.binance.vision/api/v3/klines",
                "funding_primary": "https://data.binance.vision/data/futures/um",
                "funding_secondary": "https://fapi.binance.com/fapi/v1/fundingRate",
            },
        )
    except (SnapshotError, ValueError) as error:
        write_json_artifact({
            "schema_version": 1,
            "artifact_type": "q7a_snapshot_preflight",
            "created_at": utc_now(),
            "valid": False,
            "errors": [str(error)],
            "snapshot_sha256": None,
        }, out_dir / "preflight.json")
        print(f"preflight failed: {error}", file=sys.stderr)
        return 2

    snapshot_path = out_dir / "snapshot.json"
    if snapshot_path.exists():
        existing = read_snapshot(snapshot_path)
        if research_input_payload(existing) != research_input_payload(snapshot):
            print("snapshot already exists with different research input; refusing replacement", file=sys.stderr)
            return 2
        snapshot = existing
    else:
        write_snapshot(snapshot, snapshot_path)
    write_json_artifact({
        "schema_version": 1,
        "artifact_type": "q7a_snapshot_preflight",
        "created_at": utc_now(),
        "valid": True,
        "errors": [],
        "snapshot_sha256": snapshot["sha256"],
        "coverage": snapshot["coverage"],
    }, out_dir / "preflight.json")
    print(f"snapshot_sha256={snapshot['sha256']}")
    return 0


def register_batch(args) -> int:
    out_dir = Path(args.out_dir)
    snapshot = read_snapshot(out_dir / "snapshot.json")
    expected_window = {
        "start_ms": utc_milliseconds(Q7A_START),
        "end_ms": utc_milliseconds(Q7A_END),
    }
    if snapshot["window"] != expected_window:
        print("snapshot window does not match the registered Q7-A window", file=sys.stderr)
        return 2
    preregistration_path = out_dir / "preregistration.json"
    if preregistration_path.exists():
        preregistration = read_json_artifact(preregistration_path)
        if preregistration["snapshot_sha256"] != snapshot["sha256"]:
            print("existing preregistration is pinned to a different snapshot", file=sys.stderr)
            return 2
    else:
        preregistration = write_json_artifact(
            build_q7a_preregistration(snapshot_sha256=snapshot["sha256"]),
            preregistration_path,
        )
    appended = ensure_trials_reserved(
        out_dir / "ledger.jsonl",
        q7a_trials(),
        preregistration_sha256=preregistration["sha256"],
        snapshot_sha256=snapshot["sha256"],
    )
    print(f"preregistration_sha256={preregistration['sha256']} reserved={len(appended)}")
    return 0


def factor_trials_from(preregistration) -> list[dict]:
    return [trial for trial in preregistration["trials"] if trial["kind"] == "factor"]


def measure_discovery(args) -> int:
    out_dir = Path(args.out_dir)
    ledger_path = out_dir / "ledger.jsonl"
    snapshot = read_snapshot(out_dir / "snapshot.json")
    preregistration = read_json_artifact(out_dir / "preregistration.json")
    if preregistration["snapshot_sha256"] != snapshot["sha256"]:
        print("preregistration snapshot hash mismatch", file=sys.stderr)
        return 2
    entries = read_ledger(ledger_path)
    validate_or_raise(entries)
    trials = factor_trials_from(preregistration)
    statuses = trial_status(entries)
    missing = [trial["id"] for trial in trials if trial["id"] not in statuses]
    if missing:
        print(f"trials are not reserved: {', '.join(missing)}", file=sys.stderr)
        return 2
    if all(statuses[trial["id"]] == "completed" for trial in trials):
        print("factor discovery already completed")
        return 0
    if any(statuses[trial["id"]] == "completed" for trial in trials):
        print("mixed completed/uncompleted factor batch; refusing ambiguous retry", file=sys.stderr)
        return 2
    if funding_verdict_pending(snapshot, preregistration):
        print("funding archive incomplete before the plan §7.5(2) verdict date; not measuring", file=sys.stderr)
        return 2

    append_trial_events(
        ledger_path,
        [trial for trial in trials if statuses[trial["id"]] != "started"],
        "started",
        preregistration_sha256=preregistration["sha256"],
        snapshot_sha256=snapshot["sha256"],
    )
    try:
        result = measure_factor_discovery(snapshot, preregistration)
    except Exception as error:
        append_trial_events(
            ledger_path,
            trials,
            "failed",
            preregistration_sha256=preregistration["sha256"],
            snapshot_sha256=snapshot["sha256"],
            reason=f"{type(error).__name__}: {error}",
        )
        raise
    artifact = write_json_artifact(result, out_dir / "factor-discovery.json")
    append_trial_events(
        ledger_path,
        trials,
        "completed",
        preregistration_sha256=preregistration["sha256"],
        snapshot_sha256=snapshot["sha256"],
        result_sha256=artifact["sha256"],
    )
    print(f"factor_discovery_sha256={artifact['sha256']} selected={','.join(artifact['selection']['selected_ids'])}")
    return 0


def rotation_trials_from(preregistration) -> list[dict]:
    return [trial for trial in preregistration["trials"] if trial["kind"] == "rotation"]


def rotation_costs(preregistration) -> dict:
    costs = preregistration["costs"]
    return {
        "allocation_pct": "90",
        "fee_rate": costs["spot_fee"],
        "starting_capital": "10000",
        "slippage_bps": costs["slippage_bps"],
    }


def comparator_rotation() -> RotationRequest:
    return RotationRequest.model_validate({
        "symbols": list(Q7A_SYMBOLS),
        "feature": "momentum",
        "period": 60,
        "direction": "high",
        "top_k": 2,
        "rebalance_bars": 7,
        "weighting": "equal",
        "absolute_filter": True,
        "regime_sma": 200,
    })


def candidate_rotation(preregistration, discovery) -> RotationRequest:
    if discovery["selection"]["status"] != "pass":
        raise ValueError("factor discovery did not pass; rotation freeze is blocked")
    rows = {
        row["id"]: row
        for row in discovery["panel"]["segments"][0]["rows"]
    }
    components = []
    for trial_id in discovery["selection"]["selected_ids"]:
        row = rows[trial_id]
        components.append({
            "feature": row["feature"],
            "period": row["period"],
            "direction": row["direction"],
        })
    settings = preregistration["rotation"]
    return RotationRequest.model_validate({
        "symbols": list(Q7A_SYMBOLS),
        "feature": "composite",
        "direction": "high",
        "top_k": settings["top_k"],
        "rebalance_bars": settings["rebalance_grid"][0],
        "weighting": settings["weighting"],
        "absolute_filter": False,
        "regime_sma": settings["regime_sma"],
        "composite": {
            "components": components,
            "weighting": "equal",
            "ic_horizon": preregistration["factor_measurement"]["horizon"],
        },
        "enforce_policy_caps": True,
    })


def rotation_search(preregistration, *, comparator: bool) -> WalkForwardRequest:
    settings = preregistration["rotation"]
    return WalkForwardRequest.model_validate({
        "train_bars": settings["train_bars"],
        "test_bars": settings["test_bars"],
        "objective": "sharpe",
        "grid": {
            "rebalance_bars": [7] if comparator else settings["rebalance_grid"],
        },
    })


def freeze_rotation(args) -> int:
    out_dir = Path(args.out_dir)
    snapshot = read_snapshot(out_dir / "snapshot.json")
    preregistration = read_json_artifact(out_dir / "preregistration.json")
    if preregistration["snapshot_sha256"] != snapshot["sha256"]:
        print("preregistration snapshot hash mismatch", file=sys.stderr)
        return 2
    comparator = args.kind == "comparator"
    artifact_path = out_dir / ("rotation-comparator-freeze.json" if comparator else "rotation-freeze.json")
    discovery = None
    input_fingerprints = {
        "snapshot_sha256": snapshot["sha256"],
        "preregistration_sha256": preregistration["sha256"],
    }
    if comparator:
        rotation = comparator_rotation()
        comparator_payload = {
            "id": "R2b-60",
            "period": 60,
            "rebalance_bars": 7,
            "phase": "reset_each_fold",
        }
    else:
        discovery = read_json_artifact(out_dir / "factor-discovery.json")
        if (
            discovery["snapshot_sha256"] != snapshot["sha256"]
            or discovery["preregistration_sha256"] != preregistration["sha256"]
        ):
            print("factor discovery provenance does not match the pinned snapshot/registration", file=sys.stderr)
            return 2
        input_fingerprints["factor_discovery_sha256"] = discovery["sha256"]
        rotation = candidate_rotation(preregistration, discovery)
        comparator_payload = {
            "id": "R2b-60",
            "period": 60,
            "rebalance_bars": 7,
            "phase": "reset_each_fold",
            "artifact": "rotation-comparator-freeze.json",
        }

    entries = read_ledger(out_dir / "ledger.jsonl")
    validate_or_raise(entries)
    statuses = trial_status(entries)
    trials = rotation_trials_from(preregistration)
    if not comparator:
        missing = [trial["id"] for trial in trials if trial["id"] not in statuses]
        if missing:
            print(f"trials are not reserved: {', '.join(missing)}", file=sys.stderr)
            return 2
        if all(statuses[trial["id"]] == "completed" for trial in trials) and artifact_path.exists():
            existing = read_json_artifact(artifact_path)
            print(f"rotation freeze already completed sha256={existing['sha256']}")
            return 0
        if any(statuses[trial["id"]] == "completed" for trial in trials):
            print("mixed completed/uncompleted rotation batch; refusing ambiguous retry", file=sys.stderr)
            return 2
        append_trial_events(
            out_dir / "ledger.jsonl",
            [trial for trial in trials if statuses[trial["id"]] != "started"],
            "started",
            preregistration_sha256=preregistration["sha256"],
            snapshot_sha256=snapshot["sha256"],
        )

    frozen, _result = freeze_rotation_lab(
        series_from_snapshot(snapshot),
        rotation=rotation,
        search=rotation_search(preregistration, comparator=comparator),
        costs=rotation_costs(preregistration),
        comparator=comparator_payload,
        policy_version="q7a-rotation-policy-v2",
        input_fingerprints=input_fingerprints,
    )
    if artifact_path.exists():
        existing = read_json_artifact(artifact_path)
        if existing != frozen:
            print("existing rotation freeze differs; refusing overwrite", file=sys.stderr)
            return 2
        print(f"rotation freeze unchanged sha256={frozen['sha256']}")
    else:
        write_json_artifact(frozen, artifact_path)
        print(f"rotation_freeze_sha256={frozen['sha256']}")

    if not comparator and not all(statuses[trial["id"]] == "completed" for trial in trials):
        append_trial_events(
            out_dir / "ledger.jsonl",
            trials,
            "completed",
            preregistration_sha256=preregistration["sha256"],
            snapshot_sha256=snapshot["sha256"],
            result_sha256=frozen["sha256"],
        )
    return 0


def evaluate_rotation(args) -> int:
    if not args.holdout_authorized:
        print("holdout evaluation requires --holdout-authorized after Lam explicitly opens it", file=sys.stderr)
        return 2
    out_dir = Path(args.out_dir)
    snapshot = read_snapshot(Path(args.series_snapshot) if args.series_snapshot else out_dir / "snapshot.json")
    frozen_path = Path(args.frozen)
    if not frozen_path.is_absolute() and not frozen_path.exists():
        frozen_path = out_dir / frozen_path
    frozen = read_json_artifact(frozen_path)
    artifact, result = evaluate_rotation_holdout(
        series_from_snapshot(snapshot),
        frozen=frozen,
        start=args.start,
        end=args.end,
    )
    report = dict(artifact)
    report["summary"] = result.summary.model_dump(mode="json")
    written = write_json_artifact(report, out_dir / args.output)
    print(f"rotation_holdout_sha256={written['sha256']}")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(required=True)
    for name, function in (
        ("prepare-snapshot", prepare_snapshot),
        ("register", register_batch),
        ("measure-discovery", measure_discovery),
        ("freeze", freeze_rotation),
        ("evaluate", evaluate_rotation),
    ):
        subparser = subparsers.add_parser(name)
        subparser.add_argument("--out-dir", default="research/quant-upgrade-2026-12")
        if name == "prepare-snapshot":
            subparser.add_argument("--start", default=Q7A_START)
            subparser.add_argument("--end", default=Q7A_END)
        if name == "freeze":
            subparser.add_argument("--kind", choices=("rotation", "comparator"), default="rotation")
        if name == "evaluate":
            subparser.add_argument("--frozen", default="rotation-freeze.json")
            subparser.add_argument("--series-snapshot")
            subparser.add_argument("--start", default=Q7A_H1_START)
            subparser.add_argument("--end", default=Q7A_H1_END)
            subparser.add_argument("--output", default="rotation-holdout-evaluation.json")
            subparser.add_argument("--holdout-authorized", action="store_true")
        subparser.set_defaults(function=function)
    args = parser.parse_args(argv)
    return args.function(args)


if __name__ == "__main__":
    raise SystemExit(main())
