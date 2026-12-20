"""Q7-L: single-family low-volatility rotation registered after Q7-A discovery.

Q7-A discovery passed only the volatility family (F05/F06), one short of the
two-family composite rule. Q7-L registers the family winner F05 as a separate
batch (N=85-86) before any rotation measurement. Public data only; never
touches credentials, bots, orders or holdout data.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.q7a_batch import series_from_snapshot  # noqa: E402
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
from backend.rotation import walk_forward_rotation  # noqa: E402
from backend.robustness import analyse  # noqa: E402
from backend.walk_forward import verdict  # noqa: E402
from research_quant_upgrade import comparator_rotation, rotation_costs, rotation_search, utc_now  # noqa: E402
from backend.schemas import RotationRequest  # noqa: E402

TRIALS = (
    {"id": "Q7-L-rebalance-3", "kind": "rotation", "n": 85, "rebalance_bars": 3},
    {"id": "Q7-L-rebalance-7", "kind": "rotation", "n": 86, "rebalance_bars": 7},
)
COMPONENT = {"feature": "volatility", "period": 20, "direction": "low"}
GATE = {
    "verdict": "good",
    "deflated_sharpe_min": 0.6,
    "trials_n": 86,
    "min_folds": 4,
    "min_oos_fills": 10,
    "min_profitable_folds": 7,
    "oos_sharpe_vs_comparator": "candidate >= R2b-60 comparator",
}
COST_SCAN = {"fee_rate": "0.002", "slippage_bps": "15"}


def candidate_rotation(base) -> RotationRequest:
    settings = base["rotation"]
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
            "components": [COMPONENT],
            "weighting": "equal",
            "ic_horizon": base["factor_measurement"]["horizon"],
        },
        "enforce_policy_caps": True,
    })


def register(args) -> int:
    out_dir = Path(args.out_dir)
    snapshot = read_snapshot(out_dir / "snapshot.json")
    base = read_json_artifact(out_dir / "preregistration.json")
    discovery = read_json_artifact(out_dir / "factor-discovery.json")
    if base["snapshot_sha256"] != snapshot["sha256"] or discovery["preregistration_sha256"] != base["sha256"]:
        print("Q7-A provenance mismatch", file=sys.stderr)
        return 2
    if discovery["selection"]["family_winners"].get("volatility") != "F05":
        print("F05 is not the registered volatility family winner", file=sys.stderr)
        return 2
    path = out_dir / "q7l-preregistration.json"
    if path.exists():
        prereg = read_json_artifact(path)
    else:
        prereg = write_json_artifact({
            "schema_version": 1,
            "artifact_type": "q7l_preregistration",
            "created_at": utc_now(),
            "snapshot_sha256": snapshot["sha256"],
            "q7a_preregistration_sha256": base["sha256"],
            "q7a_factor_discovery_sha256": discovery["sha256"],
            "rationale": "Q7-A discovery passed only the volatility family; F05 is its registered winner.",
            "component": COMPONENT,
            "rotation": base["rotation"],
            "costs": base["costs"],
            "cost_scan": COST_SCAN,
            "comparator": {"id": "R2b-60", "period": 60, "rebalance_bars": 7, "phase": "reset_each_fold"},
            "gate": GATE,
            "holdout": base["holdout"],
            "trials": list(TRIALS),
            "ledger_start_n": 84,
            "trial_end_n": 86,
        }, path)
    appended = ensure_trials_reserved(
        out_dir / "ledger.jsonl", TRIALS,
        preregistration_sha256=prereg["sha256"], snapshot_sha256=snapshot["sha256"],
    )
    print(f"q7l_preregistration_sha256={prereg['sha256']} reserved={len(appended)}")
    return 0


def _evaluate(result, trials_n: int) -> dict:
    report = result.walk_forward
    robust = analyse(
        [float(point.equity) for point in result.equity_curve], result.fills, 365,
        trials=trials_n, trial_variance=float(report.sharpe_variance or 0),
    )
    return {
        "verdict": verdict(report),
        "oos_sharpe": str(report.out_of_sample_sharpe),
        "in_sample_sharpe": str(report.in_sample_sharpe),
        "efficiency": str(report.efficiency),
        "folds": len(report.folds),
        "profitable_folds": report.profitable_folds,
        "sharpe_variance": str(report.sharpe_variance),
        "fills": len(result.fills),
        "return_pct": str(result.metrics.return_pct) if result.metrics else None,
        "max_drawdown_pct": str(result.metrics.max_drawdown_pct) if result.metrics else None,
        "deflated_sharpe": robust.deflated_sharpe if robust else None,
        "sharpe_ci": [robust.sharpe_low, robust.sharpe_high] if robust else None,
        "fold_params": [fold.params for fold in report.folds],
        "fold_oos": [fold.out_of_sample.model_dump(mode="json") for fold in report.folds],
    }


def run(args) -> int:
    out_dir = Path(args.out_dir)
    ledger = out_dir / "ledger.jsonl"
    snapshot = read_snapshot(out_dir / "snapshot.json")
    base = read_json_artifact(out_dir / "preregistration.json")
    prereg = read_json_artifact(out_dir / "q7l-preregistration.json")
    if prereg["snapshot_sha256"] != snapshot["sha256"] or prereg["q7a_preregistration_sha256"] != base["sha256"]:
        print("Q7-L provenance mismatch", file=sys.stderr)
        return 2
    entries = read_ledger(ledger)
    validate_or_raise(entries)
    statuses = trial_status(entries)
    if any(statuses.get(trial["id"]) != "reserved" for trial in TRIALS):
        print(f"Q7-L trials not in reserved state: {statuses}", file=sys.stderr)
        return 2
    keys = {"preregistration_sha256": prereg["sha256"], "snapshot_sha256": snapshot["sha256"]}
    append_trial_events(ledger, TRIALS, "started", **keys)
    series = series_from_snapshot(snapshot)
    fingerprints = {"snapshot_sha256": snapshot["sha256"], "q7l_preregistration_sha256": prereg["sha256"]}
    costs = rotation_costs(base)
    comparator_payload = dict(prereg["comparator"])
    frozen, result = freeze_rotation_lab(
        series, rotation=candidate_rotation(base), search=rotation_search(base, comparator=False),
        costs=costs, comparator=comparator_payload, policy_version="q7l-rotation-policy-v1",
        input_fingerprints=fingerprints,
    )
    _scan_frozen, scan = freeze_rotation_lab(
        series, rotation=candidate_rotation(base), search=rotation_search(base, comparator=False),
        costs={**costs, **COST_SCAN}, comparator=comparator_payload, policy_version="q7l-rotation-policy-v1",
        input_fingerprints=fingerprints,
    )
    comparator_frozen, comparator = freeze_rotation_lab(
        series, rotation=comparator_rotation(), search=rotation_search(base, comparator=True),
        costs=costs, comparator=comparator_payload, policy_version="q7l-rotation-policy-v1",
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
    write_json_artifact(frozen, out_dir / "q7l-rotation-freeze.json")
    write_json_artifact(comparator_frozen, out_dir / "q7l-comparator-freeze.json")
    report = write_json_artifact({
        "schema_version": 1,
        "artifact_type": "q7l_rotation_results",
        "q7l_preregistration_sha256": prereg["sha256"],
        "freeze_sha256": frozen["sha256"],
        "candidate": candidate,
        "cost_scan": _evaluate(scan, GATE["trials_n"]),
        "comparator": control,
        "checks": checks,
        "status": "pass" if all(checks.values()) else "fail",
    }, out_dir / "q7l-results.json")
    append_trial_events(ledger, TRIALS, "completed", result_sha256=report["sha256"], **keys)
    print(f"q7l_results_sha256={report['sha256']} status={report['status']}")
    return 0


def _fixed_tuple_run(series, base, rebalance_bars: int, costs) -> dict:
    """Whole OOS at one fixed grid tuple, so the cost change is the only difference."""
    search = rotation_search(base, comparator=False).model_copy(
        update={"grid": {"rebalance_bars": [rebalance_bars]}},
    )
    result = walk_forward_rotation(
        series, rotation=candidate_rotation(base), search=search, interval="1d", **costs,
    )
    report = result.walk_forward
    return {
        "oos_sharpe": str(report.out_of_sample_sharpe),
        "profitable_folds": report.profitable_folds,
        "folds": len(report.folds),
        "fills": len(result.fills),
        "return_pct": str(result.metrics.return_pct) if result.metrics else None,
        "max_drawdown_pct": str(result.metrics.max_drawdown_pct) if result.metrics else None,
    }


def cost_scan(args) -> int:
    out_dir = Path(args.out_dir)
    snapshot = read_snapshot(out_dir / "snapshot.json")
    base = read_json_artifact(out_dir / "preregistration.json")
    prereg = read_json_artifact(out_dir / "q7l-preregistration.json")
    results = read_json_artifact(out_dir / "q7l-results.json")
    if (
        results["q7l_preregistration_sha256"] != prereg["sha256"]
        or prereg["snapshot_sha256"] != snapshot["sha256"]
        or prereg["q7a_preregistration_sha256"] != base["sha256"]
    ):
        print("Q7-L provenance mismatch", file=sys.stderr)
        return 2
    series = series_from_snapshot(snapshot)
    costs = rotation_costs(base)
    rows = [
        {
            "rebalance_bars": trial["rebalance_bars"],
            "base": _fixed_tuple_run(series, base, trial["rebalance_bars"], costs),
            "stressed": _fixed_tuple_run(series, base, trial["rebalance_bars"], {**costs, **COST_SCAN}),
        }
        for trial in TRIALS
    ]
    report = write_json_artifact({
        "schema_version": 1,
        "artifact_type": "q7l_fixed_tuple_cost_scan",
        "q7l_results_sha256": results["sha256"],
        "note": (
            "q7l-results.json cost_scan re-ran fold selection under stressed costs. This scan holds "
            "each grid tuple fixed across all folds; fold state carries over, so per-fold mixed tuples "
            "cannot be replayed in isolation."
        ),
        "costs": COST_SCAN,
        "tuples": rows,
    }, out_dir / "q7l-cost-scan.json")
    print(f"q7l_cost_scan_sha256={report['sha256']}")
    for row in rows:
        print(row["rebalance_bars"], row["base"], row["stressed"])
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(required=True)
    for name, function in (("register", register), ("run", run), ("cost-scan", cost_scan)):
        command = sub.add_parser(name)
        command.add_argument("--out-dir", default="research/quant-upgrade-2026-12")
        command.set_defaults(function=function)
    args = parser.parse_args(argv)
    return args.function(args)


if __name__ == "__main__":
    raise SystemExit(main())
