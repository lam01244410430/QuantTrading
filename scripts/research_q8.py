"""Q8: wider-universe (Q8-A) and positioning-data (Q8-B) alpha batches.

The universe rule is fixed before any return is measured: current Binance Spot
USDT pairs (survivorship bias acknowledged) that traded from 2020-10-01, are not
stablecoins/fiat/leveraged tokens, have a UM perpetual funding archive from
2021-01, ranked by 2020-Q4 Spot quote volume (sum of daily close x base volume); the top 30 with gap-free daily
bars through the funding cutoff are kept. Public data only.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.research_data import (  # noqa: E402
    SnapshotError,
    build_snapshot,
    canonical_klines,
    fetch_funding_archive,
    fetch_spot_klines,
    normalize_funding_rows,
    read_snapshot,
    write_snapshot,
)
from backend.alpha_study import select_discovery_factors, study_factor_panel  # noqa: E402
from backend.q7a_batch import (  # noqa: E402
    mask_incomplete_funding,
    series_from_snapshot,
    trailing_funding_gap_symbols,
)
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
from backend.schemas import ResearchRotationRequest  # noqa: E402
from research_q7a_lowvol import _evaluate  # noqa: E402
from research_quant_upgrade import rotation_costs, rotation_search, utc_milliseconds, utc_now  # noqa: E402

SPOT_INFO = "https://data-api.binance.vision/api/v3/exchangeInfo?permissions=SPOT"
ARCHIVE = "https://data.binance.vision/data/futures/um"
EXCLUDED_BASES = {
    "USDC", "BUSD", "TUSD", "FDUSD", "DAI", "USDP", "PAX", "UST", "USTC", "SUSD", "EUR", "GBP",
    "AUD", "TRY", "BRL", "RUB", "UAH", "NGN", "BIDR", "IDRT", "BVND", "AEUR", "EURI", "USDE",
    "XUSD", "USD1", "WBTC", "WBETH", "BFUSD", "PAXG", "RLUSD", "U",
}
LEVERAGED_SUFFIXES = ("UP", "DOWN", "BULL", "BEAR")
RANK_START = "2020-10-01T00:00:00+00:00"
RANK_END = "2021-01-01T00:00:00+00:00"
UNIVERSE_SIZE = 30
SNAPSHOT_START = "2021-01-01T00:00:00+00:00"
SNAPSHOT_END = "2026-12-01T00:00:00+00:00"


def candidate_bases(info) -> list[str]:
    return sorted(
        row["baseAsset"] for row in info["symbols"]
        if row["quoteAsset"] == "USDT" and row["status"] == "TRADING"
        and row["baseAsset"] not in EXCLUDED_BASES
        and not row["baseAsset"].endswith(LEVERAGED_SUFFIXES)
    )


def select_universe(args) -> int:
    path = Path(args.out_dir) / "universe-candidates.json"
    if path.exists():
        print(f"{path} already exists; the universe is selected once")
        return 0
    start_ms, end_ms = utc_milliseconds(RANK_START), utc_milliseconds(RANK_END)
    with httpx.Client(timeout=30) as client:
        info = client.get(SPOT_INFO).raise_for_status().json()
        ranked = []
        for base in candidate_bases(info):
            symbol = f"{base}USDT"
            try:
                rows = fetch_spot_klines(symbol, "1d", start_ms, end_ms, client=client)
            except SnapshotError:
                continue
            if len(rows) != 92:
                continue
            funding = client.head(f"{ARCHIVE}/monthly/fundingRate/{symbol}/{symbol}-fundingRate-2021-01.zip")
            if funding.status_code != 200:
                continue
            volume = sum(float(row["close"] * row["volume"]) for row in rows)
            ranked.append({"symbol": symbol, "q4_2020_quote_volume": round(volume, 2)})
    ranked.sort(key=lambda row: (-row["q4_2020_quote_volume"], row["symbol"]))
    artifact = write_json_artifact({
        "schema_version": 1,
        "artifact_type": "q8_universe",
        "created_at": utc_now(),
        "rule": __doc__,
        "rank_window": {"start": RANK_START, "end": RANK_END},
        "size": UNIVERSE_SIZE,
        "ranked": ranked,
    }, Path(args.out_dir) / "universe-candidates.json")
    print(f"universe_candidates_sha256={artifact['sha256']} eligible={len(ranked)}")
    print(" ".join(row["symbol"] for row in ranked[:40]))
    return 0


def prepare_snapshot(args) -> int:
    """Walk the ranked list, keeping symbols with gap-free daily bars until the universe is full."""
    out_dir = Path(args.out_dir)
    candidates = read_json_artifact(out_dir / "universe-candidates.json")
    start_ms, end_ms = utc_milliseconds(SNAPSHOT_START), utc_milliseconds(SNAPSHOT_END)
    expected_bars = (end_ms - start_ms) // 86_400_000
    kept, skipped, klines, funding = [], [], [], []
    with httpx.Client(timeout=60) as client:
        for row in candidates["ranked"]:
            if len(kept) == candidates["size"]:
                break
            symbol = row["symbol"]
            try:
                rows = fetch_spot_klines(symbol, "1d", start_ms, end_ms, client=client)
                canonical_klines(rows, symbols=[symbol], interval="1d", start_ms=start_ms, end_ms=end_ms)
            except SnapshotError as error:
                skipped.append({"symbol": symbol, "reason": str(error)})
                continue
            if len(rows) != expected_bars:
                skipped.append({"symbol": symbol, "reason": f"bars {len(rows)} != {expected_bars}"})
                continue
            if any(bar.get("taker_buy_volume") is None for bar in rows):
                skipped.append({"symbol": symbol, "reason": "taker_buy_volume missing"})
                continue
            prints = normalize_funding_rows(fetch_funding_archive(symbol, start_ms, end_ms, client=client), symbol)
            kept.append(symbol)
            klines.extend(rows)
            funding.extend(prints)
    if len(kept) != candidates["size"]:
        print(f"only {len(kept)} symbols qualified", file=sys.stderr)
        return 2
    snapshot = build_snapshot(
        klines, funding, symbols=kept, interval="1d", start_ms=start_ms, end_ms=end_ms,
        source={
            "kind": "binance_public",
            "spot_api": "https://data-api.binance.vision/api/v3/klines",
            "funding_primary": ARCHIVE,
            "universe_candidates_sha256": candidates["sha256"],
        },
    )
    path = out_dir / "snapshot.json"
    if path.exists() and read_snapshot(path)["sha256"] != snapshot["sha256"]:
        print("snapshot already exists with different content; refusing replacement", file=sys.stderr)
        return 2
    write_snapshot(snapshot, path)
    write_json_artifact({
        "schema_version": 1,
        "artifact_type": "q8_snapshot_preflight",
        "created_at": utc_now(),
        "snapshot_sha256": snapshot["sha256"],
        "kept": kept,
        "skipped": skipped,
        "coverage": snapshot["coverage"],
    }, out_dir / "preflight.json")
    print(f"snapshot_sha256={snapshot['sha256']} kept={len(kept)} skipped={skipped}")
    return 0


LEDGER = Path("research/quant-upgrade-2026-12/ledger.jsonl")
BASE_PREREGISTRATION = Path("research/quant-upgrade-2026-12/preregistration.json")
Q8A_MIN_SYMBOLS = 24
Q8A_TOP_K = 6
Q8A_FACTOR_TRIALS = tuple(
    {"id": f"Q8-A-{hypothesis_id}", "kind": "factor", "n": 91 + offset, "hypothesis": hypothesis_id}
    for offset, hypothesis_id in enumerate(f"F{index:02d}" for index in range(1, 11))
)
Q8A_ROTATION_TRIALS = (
    {"id": "Q8-A-rebalance-3", "kind": "rotation", "n": 101, "rebalance_bars": 3},
    {"id": "Q8-A-rebalance-7", "kind": "rotation", "n": 102, "rebalance_bars": 7},
)
Q8A_GATE = {
    "verdict": "good",
    "deflated_sharpe_min": 0.6,
    "trials_n": 102,
    "min_folds": 4,
    "min_oos_fills": 10,
    "min_profitable_folds": 7,
    "oos_sharpe_vs_comparator": "candidate >= R2b-60 comparator on the same 30-symbol universe",
}


def _q8a_load(args):
    out_dir = Path(args.out_dir)
    snapshot = read_snapshot(out_dir / "snapshot.json")
    base = read_json_artifact(BASE_PREREGISTRATION)
    prereg = read_json_artifact(out_dir / "q8a-preregistration.json")
    if prereg["snapshot_sha256"] != snapshot["sha256"] or prereg["q7a_preregistration_sha256"] != base["sha256"]:
        raise SystemExit("Q8-A provenance mismatch")
    entries = read_ledger(LEDGER)
    validate_or_raise(entries)
    keys = {"preregistration_sha256": prereg["sha256"], "snapshot_sha256": snapshot["sha256"]}
    return out_dir, snapshot, prereg, trial_status(entries), keys


def q8a_series(snapshot):
    if trailing_funding_gap_symbols(snapshot):
        raise SystemExit("Q8-A snapshot has a trailing funding gap")
    series = series_from_snapshot(snapshot)
    mask_incomplete_funding(series, snapshot)
    return series


def register_a(args) -> int:
    out_dir = Path(args.out_dir)
    snapshot = read_snapshot(out_dir / "snapshot.json")
    base = read_json_artifact(BASE_PREREGISTRATION)
    candidates = read_json_artifact(out_dir / "universe-candidates.json")
    if snapshot["source"].get("universe_candidates_sha256") != candidates["sha256"]:
        print("Q8-A snapshot does not come from the registered universe candidates", file=sys.stderr)
        return 2
    path = out_dir / "q8a-preregistration.json"
    if path.exists():
        prereg = read_json_artifact(path)
    else:
        measurement = {**base["factor_measurement"], "min_symbols": Q8A_MIN_SYMBOLS}
        prereg = write_json_artifact({
            "schema_version": 1,
            "artifact_type": "q8a_preregistration",
            "created_at": utc_now(),
            "snapshot_sha256": snapshot["sha256"],
            "universe_candidates_sha256": candidates["sha256"],
            "q7a_preregistration_sha256": base["sha256"],
            "rationale": (
                "Q7-A/Q7-B on 10 symbols found one passing family; F07 and F10 missed ICIR 0.15 by "
                "about 0.01. Q8-A re-tests the same ten hypotheses with the same thresholds on a "
                "30-symbol universe chosen by 2020-Q4 volume before any return was looked at."
            ),
            "universe_rule": candidates["rule"],
            "universe": snapshot["symbols"],
            "window": snapshot["window"],
            "factor_measurement": measurement,
            "discovery": base["discovery"],
            "selection": "select_discovery_factors over the ten-hypothesis panel (min 2, max 3 families)",
            "rotation": {**base["rotation"], "top_k": Q8A_TOP_K, "enforce_policy_caps": True},
            "costs": base["costs"],
            "comparator": {
                "id": "R2b-60", "feature": "momentum", "period": 60, "top_k": Q8A_TOP_K,
                "rebalance_bars": 7, "absolute_filter": True, "regime_sma": 200,
                "universe": "same 30 symbols", "phase": "reset_each_fold",
            },
            "gate": Q8A_GATE,
            "holdout": base["holdout"],
            "trials": [*Q8A_FACTOR_TRIALS, *Q8A_ROTATION_TRIALS],
            "ledger_start_n": 90,
            "trial_end_n": 102,
            "known_limits": [
                "survivorship: only symbols still trading on Binance Spot in 2026-12 are eligible",
                "snapshot ends 2026-12-01, the last fully published funding archive",
            ],
        }, path)
    appended = ensure_trials_reserved(
        LEDGER, [*Q8A_FACTOR_TRIALS, *Q8A_ROTATION_TRIALS],
        preregistration_sha256=prereg["sha256"], snapshot_sha256=snapshot["sha256"],
    )
    print(f"q8a_preregistration_sha256={prereg['sha256']} reserved={len(appended)}")
    return 0


def measure_a(args) -> int:
    out_dir, snapshot, prereg, statuses, keys = _q8a_load(args)
    if any(statuses.get(trial["id"]) != "reserved" for trial in Q8A_FACTOR_TRIALS):
        print(f"Q8-A factor trials not reserved: {statuses}", file=sys.stderr)
        return 2
    series = q8a_series(snapshot)
    append_trial_events(LEDGER, Q8A_FACTOR_TRIALS, "started", **keys)
    measurement = prereg["factor_measurement"]
    panel = study_factor_panel(
        series,
        measurement["hypotheses"],
        [{"name": "discovery", "start": prereg["discovery"]["start"], "end": prereg["discovery"]["end"]}],
        horizon=measurement["horizon"],
        min_symbols=measurement["min_symbols"],
        hac_lag=measurement["hac_lag"],
    )
    selection = select_discovery_factors(panel["segments"][0]["rows"])
    artifact = write_json_artifact({
        "schema_version": 1,
        "artifact_type": "q8a_factor_discovery_results",
        "q8a_preregistration_sha256": prereg["sha256"],
        "panel": panel,
        "selection": selection,
    }, out_dir / "q8a-factor-discovery.json")
    append_trial_events(LEDGER, Q8A_FACTOR_TRIALS, "completed", result_sha256=artifact["sha256"], **keys)
    if selection["status"] != "pass":
        append_trial_events(
            LEDGER, Q8A_ROTATION_TRIALS, "blocked", reason=f"discovery {selection['status']}", **keys,
        )
    print(f"q8a_discovery_sha256={artifact['sha256']} status={selection['status']} "
          f"selected={','.join(selection['selected_ids'])}")
    return 0


def q8_rotations(prereg, rows, selected_ids):
    settings = prereg["rotation"]
    by_id = {row["id"]: row for row in rows}
    common = {
        "symbols": prereg["universe"],
        "top_k": settings["top_k"],
        "weighting": settings["weighting"],
        "regime_sma": settings["regime_sma"],
        "enforce_policy_caps": settings["enforce_policy_caps"],
    }
    candidate = ResearchRotationRequest.model_validate({
        **common,
        "feature": "composite",
        "direction": "high",
        "rebalance_bars": settings["rebalance_grid"][0],
        "absolute_filter": False,
        "composite": {
            "components": [
                {key: by_id[trial_id][key] for key in ("feature", "period", "direction")}
                for trial_id in selected_ids
            ],
            "weighting": "equal",
            "ic_horizon": prereg["factor_measurement"]["horizon"],
        },
    })
    spec = prereg["comparator"]
    comparator = ResearchRotationRequest.model_validate({
        **common,
        "feature": spec["feature"],
        "period": spec["period"],
        "direction": "high",
        "rebalance_bars": spec["rebalance_bars"],
        "absolute_filter": spec["absolute_filter"],
        "regime_sma": spec["regime_sma"],
    })
    return candidate, comparator


def run_rotation(out_dir, prereg, series, discovery, gate, trials, statuses, keys, prefix) -> int:
    if discovery["selection"]["status"] != "pass":
        print(f"{prefix} discovery did not pass; rotation trials are blocked", file=sys.stderr)
        return 2
    if any(statuses.get(trial["id"]) != "reserved" for trial in trials):
        print(f"{prefix} rotation trials not reserved: {statuses}", file=sys.stderr)
        return 2
    append_trial_events(LEDGER, trials, "started", **keys)
    candidate_rotation, comparator_rotation = q8_rotations(
        prereg, discovery["panel"]["segments"][0]["rows"], discovery["selection"]["selected_ids"],
    )
    fingerprints = {"snapshot_sha256": keys["snapshot_sha256"], "preregistration_sha256": prereg["sha256"]}
    costs = rotation_costs(prereg)
    comparator_payload = dict(prereg["comparator"])
    policy = f"{prefix.lower()}-rotation-policy-v1"
    frozen, result = freeze_rotation_lab(
        series, rotation=candidate_rotation, search=rotation_search(prereg, comparator=False),
        costs=costs, comparator=comparator_payload, policy_version=policy, input_fingerprints=fingerprints,
    )
    comparator_frozen, comparator = freeze_rotation_lab(
        series, rotation=comparator_rotation, search=rotation_search(prereg, comparator=True),
        costs=costs, comparator=comparator_payload, policy_version=policy, input_fingerprints=fingerprints,
    )
    candidate = _evaluate(result, gate["trials_n"])
    control = _evaluate(comparator, 1)
    checks = {
        "verdict_good": candidate["verdict"] == "good",
        "deflated_sharpe": candidate["deflated_sharpe"] is not None
        and float(candidate["deflated_sharpe"]) >= gate["deflated_sharpe_min"],
        "folds": candidate["folds"] >= gate["min_folds"],
        "oos_fills": candidate["fills"] >= gate["min_oos_fills"],
        "profitable_folds": candidate["profitable_folds"] >= gate["min_profitable_folds"],
        "beats_comparator": float(candidate["oos_sharpe"]) >= float(control["oos_sharpe"]),
    }
    name = prefix.lower().replace("-", "")
    write_json_artifact(frozen, out_dir / f"{name}-rotation-freeze.json")
    write_json_artifact(comparator_frozen, out_dir / f"{name}-comparator-freeze.json")
    report = write_json_artifact({
        "schema_version": 1,
        "artifact_type": f"{name}_rotation_results",
        "preregistration_sha256": prereg["sha256"],
        "freeze_sha256": frozen["sha256"],
        "components": candidate_rotation.composite.model_dump(mode="json")["components"],
        "candidate": candidate,
        "comparator": control,
        "checks": checks,
        "status": "pass" if all(checks.values()) else "fail",
    }, out_dir / f"{name}-results.json")
    append_trial_events(LEDGER, trials, "completed", result_sha256=report["sha256"], **keys)
    print(f"{name}_results_sha256={report['sha256']} status={report['status']} checks={checks}")
    return 0


def run_a(args) -> int:
    out_dir, snapshot, prereg, statuses, keys = _q8a_load(args)
    discovery = read_json_artifact(out_dir / "q8a-factor-discovery.json")
    if discovery["q8a_preregistration_sha256"] != prereg["sha256"]:
        print("Q8-A discovery provenance mismatch", file=sys.stderr)
        return 2
    return run_rotation(
        out_dir, prereg, q8a_series(snapshot), discovery, Q8A_GATE, Q8A_ROTATION_TRIALS, statuses, keys, "Q8-A",
    )


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(required=True)
    for name, function in (
        ("select-universe", select_universe),
        ("prepare-snapshot", prepare_snapshot),
        ("register-a", register_a),
        ("measure-a", measure_a),
        ("run-a", run_a),
    ):
        command = sub.add_parser(name)
        command.add_argument("--out-dir", default="research/q8-2026-12")
        command.set_defaults(function=function)
    args = parser.parse_args(argv)
    return args.function(args)


if __name__ == "__main__":
    raise SystemExit(main())
