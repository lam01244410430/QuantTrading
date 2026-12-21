"""Q8: wider-universe (Q8-A) and positioning-data (Q8-B) alpha batches.

The universe rule is fixed before any return is measured: current Binance Spot
USDT pairs (survivorship bias acknowledged) that traded from 2020-10-01, are not
stablecoins/fiat/leveraged tokens, have a UM perpetual funding archive from
2021-01, ranked by 2020-Q4 Spot quote volume (sum of daily close x base volume); the top 30 with gap-free daily
bars through the funding cutoff are kept. Public data only.
"""

from __future__ import annotations

import argparse
import io
import sys
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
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
    if any(statuses.get(trial["id"]) not in ("reserved", "aborted") for trial in trials):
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


POSITIONING_START = "2021-12-01T00:00:00+00:00"


def _daily_open_interest(client, symbol: str, day) -> tuple[int, str] | None:
    """Open-interest value (USDT) of the last 5-minute record of a UTC day, or None if unpublished."""
    stamp = day.strftime("%Y-%m-%d")
    response = client.get(f"{ARCHIVE}/daily/metrics/{symbol}/{symbol}-metrics-{stamp}.zip")
    if response.status_code == 404:
        return None
    response.raise_for_status()
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        text = archive.read(archive.namelist()[0]).decode()
    rows = [line.split(",") for line in text.strip().splitlines() if line and line[0].isdigit()]
    rows = [row for row in rows if row[0].startswith(stamp) and row[3] and float(row[3]) > 0]
    if not rows:
        return None
    last = max(rows, key=lambda row: row[0])
    when = datetime.strptime(last[0], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    return int(when.timestamp() * 1000), last[3]


def _monthly_premium(client, symbol: str, year: int, month: int) -> list[tuple[int, str]]:
    response = client.get(
        f"{ARCHIVE}/monthly/premiumIndexKlines/{symbol}/1d/{symbol}-1d-{year}-{month:02d}.zip",
    )
    if response.status_code == 404:
        return []
    response.raise_for_status()
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        text = archive.read(archive.namelist()[0]).decode()
    return [
        (int(row[0]), row[4])
        for row in (line.split(",") for line in text.strip().splitlines())
        if row[0].isdigit()
    ]


def _daily_premium(client, symbol: str, day) -> list[tuple[int, str]]:
    stamp = day.strftime("%Y-%m-%d")
    response = client.get(f"{ARCHIVE}/daily/premiumIndexKlines/{symbol}/1d/{symbol}-1d-{stamp}.zip")
    if response.status_code == 404:
        return []
    response.raise_for_status()
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        text = archive.read(archive.namelist()[0]).decode()
    return [
        (int(row[0]), row[4])
        for row in (line.split(",") for line in text.strip().splitlines())
        if row[0].isdigit()
    ]


def prepare_positioning(args) -> int:
    """Fetch daily open interest and premium-index (basis) closes for the Q8 universe."""
    out_dir = Path(args.out_dir)
    if (out_dir / "positioning.json").exists():
        print(f"{out_dir / 'positioning.json'} already exists; positioning data is fetched once")
        return 0
    snapshot = read_snapshot(out_dir / "snapshot.json")
    start = datetime.fromisoformat(POSITIONING_START)
    end = datetime.fromtimestamp(snapshot["window"]["end_ms"] / 1000, timezone.utc)
    days = []
    day = start
    while day < end:
        days.append(day)
        day += timedelta(days=1)
    months = sorted({(item.year, item.month) for item in days})
    jobs = [("oi", symbol, item) for symbol in snapshot["symbols"] for item in days]
    jobs += [("premium", symbol, item) for symbol in snapshot["symbols"] for item in months]
    open_interest = {symbol: [] for symbol in snapshot["symbols"]}
    premium = {symbol: [] for symbol in snapshot["symbols"]}
    start_ms, end_ms = int(start.timestamp() * 1000), snapshot["window"]["end_ms"]
    with httpx.Client(timeout=60, limits=httpx.Limits(max_connections=32)) as client:
        def fetch(job):
            kind, symbol, item = job
            for attempt in range(4):
                try:
                    if kind == "oi":
                        return job, _daily_open_interest(client, symbol, item)
                    return job, _monthly_premium(client, symbol, *item)
                except (httpx.HTTPError, zipfile.BadZipFile):
                    if attempt == 3:
                        raise
                    time.sleep(2 ** attempt)
        with ThreadPoolExecutor(max_workers=24) as pool:
            for (kind, symbol, item), value in pool.map(fetch, jobs):
                if kind == "oi" and value is not None:
                    open_interest[symbol].append([int(item.timestamp() * 1000), value[0], value[1]])
                elif kind == "premium":
                    premium[symbol].extend(
                        [open_ms, close] for open_ms, close in value if start_ms <= open_ms < end_ms
                    )
        day_ms = [int(item.timestamp() * 1000) for item in days]
        for symbol, rows in premium.items():
            present = {row[0] for row in rows}
            for item, open_ms in zip(days, day_ms):
                if open_ms not in present:
                    rows.extend([ms, close] for ms, close in _daily_premium(client, symbol, item) if ms == open_ms)
    for table in (open_interest, premium):
        for rows in table.values():
            rows.sort()
    expected = len(days)
    coverage = {
        symbol: {
            "open_interest_days": len(open_interest[symbol]),
            "premium_days": len(premium[symbol]),
            "expected_days": expected,
        }
        for symbol in snapshot["symbols"]
    }
    artifact = write_json_artifact({
        "schema_version": 1,
        "artifact_type": "q8_positioning_snapshot",
        "created_at": utc_now(),
        "snapshot_sha256": snapshot["sha256"],
        "source": {
            "open_interest": f"{ARCHIVE}/daily/metrics (sum_open_interest_value, last positive 5-minute "
                             "record of the UTC day)",
            "premium": f"{ARCHIVE}/monthly/premiumIndexKlines/<symbol>/1d (daily close); days missing from "
                       "the monthly file come from the daily 1d file",
        },
        "window": {"start_ms": start_ms, "end_ms": end_ms},
        "coverage": coverage,
        "open_interest": open_interest,
        "premium": premium,
    }, out_dir / "positioning.json")
    print(f"positioning_sha256={artifact['sha256']}")
    for symbol, row in coverage.items():
        if row["open_interest_days"] != expected or row["premium_days"] != expected:
            print(symbol, row)
    return 0


Q8B_DISCOVERY = {"start": "2022-02-01T00:00:00+00:00", "end": "2023-08-01T00:00:00+00:00"}
Q8B_HYPOTHESES = (
    {"id": "G01", "family": "open_interest", "feature": "open_interest_change", "period": 20, "direction": "low"},
    {"id": "G02", "family": "open_interest", "feature": "open_interest_change", "period": 60, "direction": "low"},
    {"id": "G03", "family": "basis", "feature": "basis", "period": 20, "direction": "low"},
    {"id": "G04", "family": "basis", "feature": "basis", "period": 60, "direction": "low"},
    {"id": "F04", "family": "ma_gap", "feature": "ma_gap", "period": 60, "direction": "low"},
    {"id": "F05", "family": "volatility", "feature": "volatility", "period": 20, "direction": "low"},
)
Q8B_FACTOR_TRIALS = tuple(
    {"id": f"Q8-B-{hypothesis['id']}", "kind": "factor", "n": 103 + offset, "hypothesis": hypothesis["id"]}
    for offset, hypothesis in enumerate(Q8B_HYPOTHESES)
)
Q8B_ROTATION_TRIALS = (
    {"id": "Q8-B-rebalance-3", "kind": "rotation", "n": 109, "rebalance_bars": 3},
    {"id": "Q8-B-rebalance-7", "kind": "rotation", "n": 110, "rebalance_bars": 7},
)
Q8B_GATE = {**Q8A_GATE, "trials_n": 110}
POSITIONING_FAMILIES = {"open_interest", "basis"}


def _q8b_load(args):
    out_dir = Path(args.out_dir)
    snapshot = read_snapshot(out_dir / "snapshot.json")
    positioning = read_json_artifact(out_dir / "positioning.json")
    prereg = read_json_artifact(out_dir / "q8b-preregistration.json")
    if (
        prereg["snapshot_sha256"] != snapshot["sha256"]
        or prereg["positioning_sha256"] != positioning["sha256"]
        or positioning["snapshot_sha256"] != snapshot["sha256"]
    ):
        raise SystemExit("Q8-B provenance mismatch")
    entries = read_ledger(LEDGER)
    validate_or_raise(entries)
    keys = {"preregistration_sha256": prereg["sha256"], "snapshot_sha256": snapshot["sha256"]}
    return out_dir, snapshot, positioning, prereg, trial_status(entries), keys


def q8b_series(snapshot, positioning, series_start_ms: int):
    """Q8-A series from `series_start_ms`, with daily open interest and premium attached by bar day."""
    series = q8a_series(snapshot)
    for symbol, rows in series.items():
        open_interest = {int(day): value for day, _recorded, value in positioning["open_interest"][symbol]}
        premium = {int(day): value for day, value in positioning["premium"][symbol]}
        kept = []
        for row in rows:
            if row["open_ms"] < series_start_ms:
                continue
            row["open_interest"] = open_interest.get(row["open_ms"])
            row["premium"] = premium.get(row["open_ms"])
            kept.append(row)
        series[symbol] = kept
    return series


def register_b(args) -> int:
    out_dir = Path(args.out_dir)
    snapshot = read_snapshot(out_dir / "snapshot.json")
    positioning = read_json_artifact(out_dir / "positioning.json")
    q8a = read_json_artifact(out_dir / "q8a-preregistration.json")
    q8a_results = read_json_artifact(out_dir / "q8a-results.json")
    if positioning["snapshot_sha256"] != snapshot["sha256"] or q8a["snapshot_sha256"] != snapshot["sha256"]:
        print("Q8-B provenance mismatch", file=sys.stderr)
        return 2
    path = out_dir / "q8b-preregistration.json"
    if path.exists():
        prereg = read_json_artifact(path)
    else:
        train_ms = q8a["rotation"]["train_bars"] * 86_400_000
        series_start_ms = utc_milliseconds(Q8B_DISCOVERY["end"]) - train_ms
        prereg = write_json_artifact({
            "schema_version": 1,
            "artifact_type": "q8b_preregistration",
            "created_at": utc_now(),
            "snapshot_sha256": snapshot["sha256"],
            "positioning_sha256": positioning["sha256"],
            "q8a_preregistration_sha256": q8a["sha256"],
            "q8a_results_sha256": q8a_results["sha256"],
            "q7a_preregistration_sha256": q8a["q7a_preregistration_sha256"],
            "rationale": (
                "Futures positioning is a source no earlier batch used. Rising open interest and a rich "
                "perpetual premium mark crowded, levered longs, so both are tested with direction low "
                "(the same economic story as funding). The Binance metrics archive starts 2021-12-01 "
                "for most symbols, so Q8-B has its own discovery window after a 60-day warm-up."
            ),
            "universe": q8a["universe"],
            "positioning_source": positioning["source"],
            "feature_definitions": {
                "open_interest_change": "OI value at day d / OI value at day d-period - 1; OI value is the "
                                        "last 5-minute sum_open_interest_value of the UTC day",
                "basis": "mean of the last `period` daily premium-index closes",
            },
            "data_quality": {
                "coverage_deficits": {
                    symbol: row for symbol, row in positioning["coverage"].items()
                    if row["open_interest_days"] != row["expected_days"] or row["premium_days"] != row["expected_days"]
                },
                "rule": (
                    "a missing or non-positive OI day, or a missing premium day, leaves every feature window "
                    "covering it unavailable for that symbol; nothing is filled or imputed"
                ),
                "discovery_n_eff_ceiling": "about 181 three-day grid points, against n_eff >= 150 and coverage >= 0.9",
            },
            "factor_measurement": {**q8a["factor_measurement"], "hypotheses": list(Q8B_HYPOTHESES)},
            "discovery": Q8B_DISCOVERY,
            "selection": (
                "select_discovery_factors over G01-G04 plus F04/F05 re-measured on the Q8-B window "
                "(min 2, max 3 families, BH over the six); the rotation runs only if a positioning family "
                "(open_interest or basis) is selected, since F05+F04 alone was Q8-A"
            ),
            "series_start_ms": series_start_ms,
            "series_start_rule": "discovery end minus train_bars, so out-of-sample folds start after discovery",
            "rotation": q8a["rotation"],
            "costs": q8a["costs"],
            "comparator": q8a["comparator"],
            "gate": Q8B_GATE,
            "holdout": q8a["holdout"],
            "trials": [*Q8B_FACTOR_TRIALS, *Q8B_ROTATION_TRIALS],
            "ledger_start_n": 102,
            "trial_end_n": 110,
            "known_limits": [*q8a["known_limits"], "positioning data comes from the UM perpetual, prices from Spot"],
        }, path)
    appended = ensure_trials_reserved(
        LEDGER, [*Q8B_FACTOR_TRIALS, *Q8B_ROTATION_TRIALS],
        preregistration_sha256=prereg["sha256"], snapshot_sha256=snapshot["sha256"],
    )
    print(f"q8b_preregistration_sha256={prereg['sha256']} reserved={len(appended)}")
    return 0


def measure_b(args) -> int:
    out_dir, snapshot, positioning, prereg, statuses, keys = _q8b_load(args)
    if any(statuses.get(trial["id"]) != "reserved" for trial in Q8B_FACTOR_TRIALS):
        print(f"Q8-B factor trials not reserved: {statuses}", file=sys.stderr)
        return 2
    series = q8b_series(snapshot, positioning, snapshot["window"]["start_ms"])
    append_trial_events(LEDGER, Q8B_FACTOR_TRIALS, "started", **keys)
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
    families = {row["id"]: row["family"] for row in Q8B_HYPOTHESES}
    has_positioning = any(families[item] in POSITIONING_FAMILIES for item in selection["selected_ids"])
    status = selection["status"] if not (selection["status"] == "pass" and not has_positioning) \
        else "no_positioning_family"
    artifact = write_json_artifact({
        "schema_version": 1,
        "artifact_type": "q8b_factor_discovery_results",
        "q8b_preregistration_sha256": prereg["sha256"],
        "panel": panel,
        "selection": {**selection, "status": status},
    }, out_dir / "q8b-factor-discovery.json")
    append_trial_events(LEDGER, Q8B_FACTOR_TRIALS, "completed", result_sha256=artifact["sha256"], **keys)
    if status != "pass":
        append_trial_events(LEDGER, Q8B_ROTATION_TRIALS, "blocked", reason=f"discovery {status}", **keys)
    print(f"q8b_discovery_sha256={artifact['sha256']} status={status} selected={','.join(selection['selected_ids'])}")
    return 0


def run_b(args) -> int:
    out_dir, snapshot, positioning, prereg, statuses, keys = _q8b_load(args)
    discovery = read_json_artifact(out_dir / "q8b-factor-discovery.json")
    if discovery["q8b_preregistration_sha256"] != prereg["sha256"]:
        print("Q8-B discovery provenance mismatch", file=sys.stderr)
        return 2
    series = q8b_series(snapshot, positioning, prereg["series_start_ms"])
    return run_rotation(out_dir, prereg, series, discovery, Q8B_GATE, Q8B_ROTATION_TRIALS, statuses, keys, "Q8-B")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(required=True)
    for name, function in (
        ("select-universe", select_universe),
        ("prepare-snapshot", prepare_snapshot),
        ("register-a", register_a),
        ("measure-a", measure_a),
        ("run-a", run_a),
        ("prepare-positioning", prepare_positioning),
        ("register-b", register_b),
        ("measure-b", measure_b),
        ("run-b", run_b),
    ):
        command = sub.add_parser(name)
        command.add_argument("--out-dir", default="research/q8-2026-12")
        command.set_defaults(function=function)
    args = parser.parse_args(argv)
    return args.function(args)


if __name__ == "__main__":
    raise SystemExit(main())
