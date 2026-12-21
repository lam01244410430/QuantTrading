"""Q7-B: re-measure the funding family that Q7-A recorded as missing evidence.

Q7-A (§7.5 decision 2) treated F07/F08 as missing because the December funding
archive is unpublished. Q7-B, registered before measurement, cuts the snapshot
series at the last published funding print and re-runs the registered
ten-hypothesis Q7-A panel (same thresholds, BH family and selection rule) so
F07/F08 get real p-values. If two families pass, the selected composite
rotation is run against R2b-60. Public data only; H1 stays locked.
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.alpha_study import select_discovery_factors, study_factor_panel  # noqa: E402
from backend.q7a_batch import mask_incomplete_funding, series_from_snapshot  # noqa: E402
from backend.research_data import read_snapshot  # noqa: E402
from backend.research_governance import (  # noqa: E402
    append_trial_events,
    ensure_trials_reserved,
    read_json_artifact,
    read_ledger,
    trial_status,
    validate_or_raise,
    write_json_artifact,
)
from backend.research_lab import freeze_rotation_lab  # noqa: E402
from backend.schemas import RotationRequest  # noqa: E402
from research_q7a_lowvol import _evaluate  # noqa: E402
from research_quant_upgrade import comparator_rotation, rotation_costs, rotation_search, utc_now  # noqa: E402

FUNDING_PERIOD_MS = 8 * 3_600_000
FACTOR_TRIALS = (
    {"id": "Q7-B-F07", "kind": "factor", "n": 87, "hypothesis": "F07"},
    {"id": "Q7-B-F08", "kind": "factor", "n": 88, "hypothesis": "F08"},
)
ROTATION_TRIALS = (
    {"id": "Q7-B-rebalance-3", "kind": "rotation", "n": 89, "rebalance_bars": 3},
    {"id": "Q7-B-rebalance-7", "kind": "rotation", "n": 90, "rebalance_bars": 7},
)
GATE = {
    "verdict": "good",
    "deflated_sharpe_min": 0.6,
    "trials_n": 90,
    "min_folds": 4,
    "min_oos_fills": 10,
    "min_profitable_folds": 7,
    "oos_sharpe_vs_comparator": "candidate >= R2b-60 comparator",
}


def funding_cutoff_ms(snapshot) -> int:
    """End of the last bar fully covered by every symbol's published funding."""
    last = {symbol: None for symbol in snapshot["symbols"]}
    for row in snapshot.get("funding_prints", []):
        time_ms = int(row["funding_time_ms"])
        if last[row["symbol"]] is None or time_ms > last[row["symbol"]]:
            last[row["symbol"]] = time_ms
    if any(value is None for value in last.values()):
        raise ValueError("a symbol has no funding prints")
    day_ms = 86_400_000
    return (min(last.values()) + FUNDING_PERIOD_MS) // day_ms * day_ms


def covered_series(snapshot, cutoff_ms: int) -> dict:
    series = {
        symbol: [row for row in rows if row["open_ms"] < cutoff_ms]
        for symbol, rows in series_from_snapshot(snapshot).items()
    }
    window = {**snapshot["window"], "end_ms": cutoff_ms}
    mask_incomplete_funding(series, {**snapshot, "window": window})
    return series


def _paths(args):
    out_dir = Path(args.out_dir)
    return out_dir, out_dir / "ledger.jsonl", out_dir / "q7b-preregistration.json"


def _load(args):
    out_dir, ledger, prereg_path = _paths(args)
    snapshot = read_snapshot(out_dir / "snapshot.json")
    base = read_json_artifact(out_dir / "preregistration.json")
    prereg = read_json_artifact(prereg_path)
    if (
        prereg["snapshot_sha256"] != snapshot["sha256"]
        or prereg["q7a_preregistration_sha256"] != base["sha256"]
        or prereg["funding_cutoff_ms"] != funding_cutoff_ms(snapshot)
    ):
        raise SystemExit("Q7-B provenance mismatch")
    entries = read_ledger(ledger)
    validate_or_raise(entries)
    keys = {"preregistration_sha256": prereg["sha256"], "snapshot_sha256": snapshot["sha256"]}
    return out_dir, ledger, snapshot, base, prereg, trial_status(entries), keys


def register(args) -> int:
    out_dir, ledger, prereg_path = _paths(args)
    snapshot = read_snapshot(out_dir / "snapshot.json")
    base = read_json_artifact(out_dir / "preregistration.json")
    q7a = read_json_artifact(out_dir / "factor-discovery.json")
    q7l = read_json_artifact(out_dir / "q7l-results.json")
    if base["snapshot_sha256"] != snapshot["sha256"] or q7a["funding_evidence"]["status"] != "missing":
        print("Q7-A provenance mismatch", file=sys.stderr)
        return 2
    cutoff = funding_cutoff_ms(snapshot)
    if prereg_path.exists():
        prereg = read_json_artifact(prereg_path)
    else:
        prereg = write_json_artifact({
            "schema_version": 1,
            "artifact_type": "q7b_preregistration",
            "created_at": utc_now(),
            "snapshot_sha256": snapshot["sha256"],
            "q7a_preregistration_sha256": base["sha256"],
            "q7a_factor_discovery_sha256": q7a["sha256"],
            "q7l_results_sha256": q7l["sha256"],
            "rationale": (
                "Lam asked to re-measure the funding family now. The series is cut at the last "
                "published funding print so F07/F08 are measured on fully covered data."
            ),
            "funding_cutoff_ms": cutoff,
            "funding_cutoff": datetime.fromtimestamp(cutoff / 1000, timezone.utc).isoformat(),
            "factor_measurement": base["factor_measurement"],
            "discovery": base["discovery"],
            "selection": "select_discovery_factors over the full ten-hypothesis Q7-A panel",
            "rotation": base["rotation"],
            "costs": base["costs"],
            "comparator": {"id": "R2b-60", "period": 60, "rebalance_bars": 7, "phase": "reset_each_fold"},
            "gate": GATE,
            "holdout": base["holdout"],
            "trials": [*FACTOR_TRIALS, *ROTATION_TRIALS],
            "ledger_start_n": 86,
            "trial_end_n": 90,
        }, prereg_path)
    appended = ensure_trials_reserved(
        ledger, [*FACTOR_TRIALS, *ROTATION_TRIALS],
        preregistration_sha256=prereg["sha256"], snapshot_sha256=snapshot["sha256"],
    )
    print(f"q7b_preregistration_sha256={prereg['sha256']} cutoff={prereg['funding_cutoff']} reserved={len(appended)}")
    return 0


def measure(args) -> int:
    out_dir, ledger, snapshot, base, prereg, statuses, keys = _load(args)
    if any(statuses.get(trial["id"]) != "reserved" for trial in FACTOR_TRIALS):
        print(f"Q7-B factor trials not reserved: {statuses}", file=sys.stderr)
        return 2
    append_trial_events(ledger, FACTOR_TRIALS, "started", **keys)
    measurement = prereg["factor_measurement"]
    series = covered_series(snapshot, prereg["funding_cutoff_ms"])
    panel = study_factor_panel(
        series,
        measurement["hypotheses"],
        [{"name": "discovery", "start": prereg["discovery"]["start"], "end": prereg["discovery"]["end"]}],
        horizon=measurement["horizon"],
        min_symbols=measurement["min_symbols"],
        hac_lag=measurement["hac_lag"],
    )
    rows = panel["segments"][0]["rows"]
    selection = select_discovery_factors(rows)
    artifact = write_json_artifact({
        "schema_version": 1,
        "artifact_type": "q7b_factor_discovery_results",
        "q7b_preregistration_sha256": prereg["sha256"],
        "funding_evidence": {"status": "measured", "cutoff": prereg["funding_cutoff"]},
        "panel": panel,
        "selection": selection,
    }, out_dir / "q7b-factor-discovery.json")
    append_trial_events(ledger, FACTOR_TRIALS, "completed", result_sha256=artifact["sha256"], **keys)
    if selection["status"] != "pass":
        append_trial_events(
            ledger, ROTATION_TRIALS, "blocked", reason=f"discovery {selection['status']}", **keys,
        )
    print(f"q7b_discovery_sha256={artifact['sha256']} status={selection['status']} "
          f"selected={','.join(selection['selected_ids'])}")
    return 0


def candidate_rotation(base, rows, selected_ids) -> RotationRequest:
    settings = base["rotation"]
    by_id = {row["id"]: row for row in rows}
    return RotationRequest.model_validate({
        "symbols": list(base["universe"]),
        "feature": "composite",
        "direction": "high",
        "top_k": settings["top_k"],
        "rebalance_bars": settings["rebalance_grid"][0],
        "weighting": settings["weighting"],
        "absolute_filter": False,
        "regime_sma": settings["regime_sma"],
        "composite": {
            "components": [
                {key: by_id[trial_id][key] for key in ("feature", "period", "direction")}
                for trial_id in selected_ids
            ],
            "weighting": "equal",
            "ic_horizon": base["factor_measurement"]["horizon"],
        },
        "enforce_policy_caps": True,
    })


def run(args) -> int:
    out_dir, ledger, snapshot, base, prereg, statuses, keys = _load(args)
    discovery = read_json_artifact(out_dir / "q7b-factor-discovery.json")
    if discovery["q7b_preregistration_sha256"] != prereg["sha256"]:
        print("Q7-B discovery provenance mismatch", file=sys.stderr)
        return 2
    if discovery["selection"]["status"] != "pass":
        print("Q7-B discovery did not pass; rotation trials are blocked", file=sys.stderr)
        return 2
    if any(statuses.get(trial["id"]) != "reserved" for trial in ROTATION_TRIALS):
        print(f"Q7-B rotation trials not reserved: {statuses}", file=sys.stderr)
        return 2
    append_trial_events(ledger, ROTATION_TRIALS, "started", **keys)
    series = covered_series(snapshot, prereg["funding_cutoff_ms"])
    rotation = candidate_rotation(
        base, discovery["panel"]["segments"][0]["rows"], discovery["selection"]["selected_ids"],
    )
    fingerprints = {"snapshot_sha256": snapshot["sha256"], "q7b_preregistration_sha256": prereg["sha256"]}
    costs = rotation_costs(base)
    comparator_payload = dict(prereg["comparator"])
    frozen, result = freeze_rotation_lab(
        series, rotation=rotation, search=rotation_search(base, comparator=False),
        costs=costs, comparator=comparator_payload, policy_version="q7b-rotation-policy-v1",
        input_fingerprints=fingerprints,
    )
    comparator_frozen, comparator = freeze_rotation_lab(
        series, rotation=comparator_rotation(), search=rotation_search(base, comparator=True),
        costs=costs, comparator=comparator_payload, policy_version="q7b-rotation-policy-v1",
        input_fingerprints=fingerprints,
    )
    candidate = _evaluate(result, GATE["trials_n"])
    control = _evaluate(comparator, 1)
    checks = {
        "verdict_good": candidate["verdict"] == "good",
        "deflated_sharpe": candidate["deflated_sharpe"] is not None
        and float(candidate["deflated_sharpe"]) >= GATE["deflated_sharpe_min"],
        "folds": candidate["folds"] >= GATE["min_folds"],
        "oos_fills": candidate["fills"] >= GATE["min_oos_fills"],
        "profitable_folds": candidate["profitable_folds"] >= GATE["min_profitable_folds"],
        "beats_comparator": float(candidate["oos_sharpe"]) >= float(control["oos_sharpe"]),
    }
    write_json_artifact(frozen, out_dir / "q7b-rotation-freeze.json")
    write_json_artifact(comparator_frozen, out_dir / "q7b-comparator-freeze.json")
    report = write_json_artifact({
        "schema_version": 1,
        "artifact_type": "q7b_rotation_results",
        "q7b_preregistration_sha256": prereg["sha256"],
        "freeze_sha256": frozen["sha256"],
        "components": rotation.composite.model_dump(mode="json")["components"],
        "candidate": candidate,
        "comparator": control,
        "checks": checks,
        "status": "pass" if all(checks.values()) else "fail",
    }, out_dir / "q7b-results.json")
    append_trial_events(ledger, ROTATION_TRIALS, "completed", result_sha256=report["sha256"], **keys)
    print(f"q7b_results_sha256={report['sha256']} status={report['status']}")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(required=True)
    for name, function in (("register", register), ("measure", measure), ("run", run)):
        command = sub.add_parser(name)
        command.add_argument("--out-dir", default="research/quant-upgrade-2026-12")
        command.set_defaults(function=function)
    args = parser.parse_args(argv)
    return args.function(args)


if __name__ == "__main__":
    raise SystemExit(main())
