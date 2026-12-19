"""Prepare and measure the pre-registered Quant upgrade Q7-A batch.

Public-data only. This script never touches account credentials, bots or orders.
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.q7a_batch import measure_factor_discovery  # noqa: E402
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


def utc_milliseconds(value: str) -> int:
    moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if moment.tzinfo is None:
        raise ValueError("datetimes must include UTC timezone")
    return int(moment.timestamp() * 1000)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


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
                "fetched_at": utc_now(),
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

    write_snapshot(snapshot, out_dir / "snapshot.json")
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
    preregistration = write_json_artifact(
        build_q7a_preregistration(snapshot_sha256=snapshot["sha256"]),
        out_dir / "preregistration.json",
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


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(required=True)
    for name, function in (
        ("prepare-snapshot", prepare_snapshot),
        ("register", register_batch),
        ("measure-discovery", measure_discovery),
    ):
        subparser = subparsers.add_parser(name)
        subparser.add_argument("--out-dir", default="research/quant-upgrade-2026-12")
        if name == "prepare-snapshot":
            subparser.add_argument("--start", default=Q7A_START)
            subparser.add_argument("--end", default=Q7A_END)
        subparser.set_defaults(function=function)
    args = parser.parse_args(argv)
    return args.function(args)


if __name__ == "__main__":
    raise SystemExit(main())
