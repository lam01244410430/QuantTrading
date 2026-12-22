"""Q10-A: dollar-neutral long/short UM perpetual book on the frozen Q8-B composite.

`prepare-perp` builds the UM perpetual 1d kline snapshot for the Q8 universe from the public
Binance archive (monthly files, daily files for a month without one). A missing or duplicated
day is recorded as a gap and never filled.
"""
from __future__ import annotations

import argparse
import io
import sys
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import hashlib  # noqa: E402
import math  # noqa: E402
import json  # noqa: E402

import numpy as np  # noqa: E402

from backend import long_short  # noqa: E402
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
from backend.schemas import ResearchCompositeComponent  # noqa: E402
from research_q8 import q8b_series  # noqa: E402
from research_quant_upgrade import utc_milliseconds, utc_now  # noqa: E402

ARCHIVE = "https://data.binance.vision/data/futures/um"
PERP_START = "2021-05-01T00:00:00+00:00"
PERP_END = "2026-12-01T00:00:00+00:00"
DAY_MS = 86_400_000
Q8_DIR = Path("research/q8-2026-12")
LEDGER = Path("research/quant-upgrade-2026-12/ledger.jsonl")
CODE = ("backend/long_short.py", "backend/composite.py", "backend/features.py", "backend/robustness.py",
        "backend/walk_forward.py", "scripts/research_q10.py")


def _rows(content: bytes) -> list[list[str]]:
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        text = archive.read(archive.namelist()[0]).decode()
    return [row for row in (line.split(",") for line in text.strip().splitlines()) if row[0].isdigit()]


def _get(client: httpx.Client, url: str) -> bytes | None:
    for attempt in range(3):
        try:
            response = client.get(url)
        except httpx.HTTPError:
            if attempt == 2:
                raise
            continue
        if response.status_code == 404:
            return None
        response.raise_for_status()
        return response.content
    return None


def fetch_perp_klines(client: httpx.Client, symbol: str, start_ms: int, end_ms: int) -> list[list[str]]:
    start = datetime.fromtimestamp(start_ms / 1000, timezone.utc)
    end = datetime.fromtimestamp(end_ms / 1000, timezone.utc)
    rows = []
    year, month = start.year, start.month
    while (year, month) < (end.year, end.month):
        content = _get(client, f"{ARCHIVE}/monthly/klines/{symbol}/1d/{symbol}-1d-{year}-{month:02d}.zip")
        if content is not None:
            rows.extend(_rows(content))
        else:
            day = datetime(year, month, 1, tzinfo=timezone.utc)
            while (day.year, day.month) == (year, month):
                daily = _get(client, f"{ARCHIVE}/daily/klines/{symbol}/1d/{symbol}-1d-{day:%Y-%m-%d}.zip")
                if daily is not None:
                    rows.extend(_rows(daily))
                day += timedelta(days=1)
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    # Some monthly files miss days the daily files carry; fetch those days one by one.
    have = {int(row[0]) for row in rows}
    for day_ms in range(start_ms, end_ms, DAY_MS):
        if day_ms not in have:
            day = datetime.fromtimestamp(day_ms / 1000, timezone.utc)
            daily = _get(client, f"{ARCHIVE}/daily/klines/{symbol}/1d/{symbol}-1d-{day:%Y-%m-%d}.zip")
            if daily is not None:
                rows.extend(_rows(daily))
    return [row for row in rows if start_ms <= int(row[0]) < end_ms]


def perp_bars(rows: list[list[str]], start_ms: int, end_ms: int) -> tuple[list[list], dict]:
    """[open_ms, open, high, low, close, quote_volume] per day, with gaps and duplicates reported."""
    by_day: dict[int, list] = {}
    duplicates = []
    for row in rows:
        open_ms = int(row[0])
        bar = [open_ms, row[1], row[2], row[3], row[4], row[7]]
        if open_ms in by_day:
            duplicates.append(open_ms)
            if by_day[open_ms] != bar:
                raise SystemExit(f"conflicting duplicate bar at {open_ms}")
        by_day[open_ms] = bar
    misaligned = [day for day in by_day if (day - start_ms) % DAY_MS]
    expected = list(range(start_ms, end_ms, DAY_MS))
    missing = [day for day in expected if day not in by_day]
    bars = [by_day[day] for day in expected if day in by_day]
    return bars, {"bars": len(bars), "expected": len(expected), "missing_days": missing,
                  "duplicate_days": sorted(set(duplicates)), "misaligned": misaligned}


def prepare_perp(args) -> int:
    out_dir = Path(args.out_dir)
    preflight = read_json_artifact(Q8_DIR / "preflight.json")
    symbols = preflight["kept"]
    start_ms, end_ms = utc_milliseconds(PERP_START), utc_milliseconds(PERP_END)
    with httpx.Client(timeout=60) as client, ThreadPoolExecutor(max_workers=6) as pool:
        fetched = list(pool.map(lambda symbol: fetch_perp_klines(client, symbol, start_ms, end_ms), symbols))
    klines, coverage = {}, {}
    for symbol, rows in zip(symbols, fetched, strict=True):
        klines[symbol], coverage[symbol] = perp_bars(rows, start_ms, end_ms)
    path = out_dir / "perp-snapshot.json"
    payload = {
        "schema_version": 1,
        "artifact_type": "q10_perp_kline_snapshot",
        "created_at": utc_now(),
        "market": "usdm_perpetual",
        "timeframe": "1d",
        "symbols": symbols,
        "window": {"start_ms": start_ms, "end_ms": end_ms},
        "source": {"kind": "binance_public_archive", "klines": f"{ARCHIVE}/{{monthly,daily}}/klines/<symbol>/1d",
                   "q8_preflight_sha256": preflight["sha256"]},
        "columns": ["open_ms", "open", "high", "low", "close", "quote_volume"],
        "rule": "a missing day leaves the symbol unavailable for every window covering it; nothing imputed",
        "coverage": coverage,
        "klines": klines,
    }
    if path.exists():
        old = read_json_artifact(path)
        if old["klines"] != klines or old["symbols"] != symbols:
            print("perp snapshot already exists with different bars; refusing replacement", file=sys.stderr)
            return 2
        print(f"perp_snapshot_sha256={old['sha256']} (unchanged)")
        return 0
    artifact = write_json_artifact(payload, path)
    gaps = {symbol: len(row["missing_days"]) for symbol, row in coverage.items() if row["missing_days"]}
    print(f"perp_snapshot_sha256={artifact['sha256']} symbols={len(symbols)} gaps={gaps}")
    return 0


def _code_digest() -> dict:
    root = Path(__file__).resolve().parents[1]
    return {path: hashlib.sha256((root / path).read_bytes()).hexdigest() for path in CODE}


def _registered_code(out_dir: Path, prereg) -> dict:
    """Registered code hashes with every recorded amendment applied, in order."""
    code = dict(prereg["code_sha256"])
    for path in sorted(out_dir.glob("q10a-amendment-*.json")):
        amendment = read_json_artifact(path)
        if amendment["q10a_preregistration_sha256"] != prereg["sha256"]:
            raise SystemExit(f"{path.name} amends another registration")
        for name, change in amendment["code_sha256"].items():
            if name not in code or code[name] != change["from"]:
                raise SystemExit(f"{path.name} does not follow the registered {name}")
            code[name] = change["to"]
    return code


def _plain(value):
    """JSON-safe copy: numpy scalars to Python, NaN/inf to None (artifacts reject NaN)."""
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    if isinstance(value, np.generic):
        value = value.item()
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def gate_checks(report, comparator_sharpe: float, gate) -> dict:
    oos = report["out_of_sample_sharpe"]
    deflated = report["deflated_sharpe"]
    return {
        "deflated_sharpe": bool(deflated is not None and float(deflated) >= gate["deflated_sharpe_min"]),
        "folds": bool(len(report["folds"]) >= gate["min_folds"]),
        "profitable_folds": bool(report["profitable_folds"] >= gate["min_profitable_folds"]),
        "oos_fills": bool(report["fills"] >= gate["min_oos_fills"]),
        "beats_comparator": bool(oos is not None and float(oos) >= comparator_sharpe),
    }


def _trials(proposal) -> list[dict]:
    return [{**trial, "kind": "rotation"} for trial in proposal["trials"]]


def register(args) -> int:
    out_dir = Path(args.out_dir)
    proposal_bytes = (out_dir / "q10a-proposal.json").read_bytes()
    proposal = json.loads(proposal_bytes)
    perp = read_json_artifact(out_dir / "perp-snapshot.json")
    gaps = {symbol: row for symbol, row in perp["coverage"].items()
            if row["missing_days"] or row["duplicate_days"] or row["misaligned"]}
    path = out_dir / "q10a-preregistration.json"
    if path.exists():
        prereg = read_json_artifact(path)
    else:
        prereg = write_json_artifact({
            "schema_version": 1,
            "artifact_type": "q10a_preregistration",
            "created_at": utc_now(),
            "approval": "Lam, 2026-12-22 17:34 Asia/Shanghai: \"làm tất cả 4 quyết định\" (measure Q10-A)",
            "proposal_sha256": hashlib.sha256(proposal_bytes).hexdigest(),
            "perp_snapshot_sha256": perp["sha256"],
            "perp_gaps": gaps,
            "inputs": proposal["inputs"],
            "code_sha256": _code_digest(),
            "signal": proposal["signal"],
            "portfolio": proposal["portfolio"],
            "costs": proposal["costs"],
            "walk_forward": proposal["walk_forward"],
            "comparator": proposal["comparator"],
            "gate": proposal["gate"],
            "trials": proposal["trials"],
            "implementation": {
                "scores": "backend.long_short.composite_scores on research_q8.q8b_series (Q8 spot snapshot + "
                          "positioning, from the Q8-B series_start_ms), so the signal is the Q8-B composite",
                "prices": "perp open/high/close/quote_volume by open_ms; a missing perp day is NaN (untradable)",
                "funding": "sum of the bar's Q8-snapshot funding prints; a bar without prints is NaN: the "
                           "symbol is not selected at that rebalance and a held leg counts missing_funding",
                "selection": "walk_forward picks, per fold, the grid rebalance with the best train Sharpe; "
                             "N=111-113 are the three grid values that procedure searches",
                "funding_granularity": "daily bars: the day's prints apply to the position held after the "
                                       "00:00 UTC rebalance; a same-day liquidation drops that leg's funding",
                "comparator_value": "R2b-60 out-of-sample Sharpe from q8b-results.json (same series and folds)",
            },
            "holdout": {"locked": True, "opening_authority": "Lam must explicitly say: mở holdout"},
            "ledger_start_n": proposal["ledger"]["start_n"],
            "trial_end_n": proposal["ledger"]["end_n"],
        }, path)
    appended = ensure_trials_reserved(LEDGER, _trials(proposal), preregistration_sha256=prereg["sha256"],
                                      snapshot_sha256=perp["sha256"])
    print(f"q10a_preregistration_sha256={prereg['sha256']} reserved={len(appended)}")
    return 0


def q10a_market(prereg, perp) -> long_short.Market:
    snapshot = read_snapshot(Q8_DIR / "snapshot.json")
    positioning = read_json_artifact(Q8_DIR / "positioning.json")
    q8b = read_json_artifact(Q8_DIR / "q8b-preregistration.json")
    inputs = prereg["inputs"]
    if (snapshot["sha256"], positioning["sha256"], q8b["sha256"]) != (
            inputs["q8_snapshot_sha256"], inputs["q8_positioning_sha256"], inputs["q8b_preregistration_sha256"]):
        raise SystemExit("Q10-A input provenance mismatch")
    series = q8b_series(snapshot, positioning, q8b["series_start_ms"])
    symbols = list(series)
    if symbols != perp["symbols"]:
        raise SystemExit("perp and spot universes differ")
    times = [row["open_ms"] for row in series[symbols[0]]]
    if any([row["open_ms"] for row in series[symbol]] != times for symbol in symbols):
        raise SystemExit("spot series are not aligned")
    shape = (len(times), len(symbols))
    opens, highs, closes, volume, funding = (np.full(shape, np.nan) for _ in range(5))
    index_of = {time: index for index, time in enumerate(times)}
    for column, symbol in enumerate(symbols):
        for open_ms, open_, high, _low, close, quote in perp["klines"][symbol]:
            row = index_of.get(open_ms)
            if row is not None:
                opens[row, column], highs[row, column] = float(open_), float(high)
                closes[row, column], volume[row, column] = float(close), float(quote)
        for row, bar in enumerate(series[symbol]):
            prints = bar.get("funding")
            if prints:
                funding[row, column] = float(sum(rate for _time, rate in prints))
    components = [ResearchCompositeComponent(**{key: item[key] for key in ("feature", "period", "direction")})
                  for item in prereg["signal"]["components"]]
    by_symbol = long_short.composite_scores(series, components)
    scores = np.array([[np.nan if by_symbol[symbol][row] is None else by_symbol[symbol][row]
                        for symbol in symbols] for row in range(len(times))])
    scores[~np.isfinite(funding)] = np.nan
    return long_short.Market(tuple(symbols), tuple(times), opens, highs, closes, scores, funding, volume)


def measure(args) -> int:
    out_dir = Path(args.out_dir)
    prereg = read_json_artifact(out_dir / "q10a-preregistration.json")
    perp = read_json_artifact(out_dir / "perp-snapshot.json")
    if prereg["perp_snapshot_sha256"] != perp["sha256"]:
        raise SystemExit("perp snapshot changed after registration")
    if _registered_code(out_dir, prereg) != _code_digest():
        raise SystemExit(f"code changed after registration: {_code_digest()}")
    trials = _trials(prereg)
    entries = read_ledger(LEDGER)
    validate_or_raise(entries)
    statuses = trial_status(entries)
    if any(statuses.get(trial["id"]) not in ("reserved", "aborted") for trial in trials):
        print(f"Q10-A trials not reserved: {statuses}", file=sys.stderr)
        return 2
    keys = {"preregistration_sha256": prereg["sha256"], "snapshot_sha256": perp["sha256"]}
    append_trial_events(LEDGER, trials, "started", **keys)
    market = q10a_market(prereg, perp)
    signal, costs, folds = prereg["signal"], prereg["costs"], prereg["walk_forward"]
    book = long_short.Book(top_k=5, bottom_k=5, gross=1.0, min_symbols=signal["min_symbols"],
                           fee_rate=float(costs["fee_rate"].split()[0]),
                           slippage_bps=float(costs["slippage_bps"].split()[0]))
    report = long_short.walk_forward(market, book, rebalance_grid=folds["rebalance_grid"],
                                     train_bars=folds["train_bars"], test_bars=folds["test_bars"],
                                     trials=prereg["gate"]["trials_n"])
    comparator = read_json_artifact(Q8_DIR / "q8b-results.json")
    if comparator["sha256"] != prereg["inputs"]["q8b_results_sha256"]:
        raise SystemExit("comparator result changed")
    comparator_sharpe = float(comparator["comparator"]["oos_sharpe"])
    checks = gate_checks(report, comparator_sharpe, prereg["gate"])
    result = write_json_artifact({
        "schema_version": 1,
        "artifact_type": "q10a_results",
        "q10a_preregistration_sha256": prereg["sha256"],
        "candidate": _plain(report),
        "comparator": {"id": "R2b-60", "oos_sharpe": comparator_sharpe, "source_sha256": comparator["sha256"]},
        "checks": checks,
        "status": "pass" if all(checks.values()) else "fail",
    }, out_dir / "q10a-results.json")
    append_trial_events(LEDGER, trials, "completed", result_sha256=result["sha256"], **keys)
    summary = {key: report[key] for key in ("out_of_sample_sharpe", "return_pct", "max_drawdown_pct",
                                            "profitable_folds", "deflated_sharpe", "fills", "fees",
                                            "funding_pnl", "liquidations", "missing_funding", "verdict")}
    print(f"q10a_results_sha256={result['sha256']} status={result['status']} checks={checks} {_plain(summary)}")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(required=True)
    for name, handler in (("prepare-perp", prepare_perp), ("register", register), ("measure", measure)):
        command = sub.add_parser(name)
        command.add_argument("--out-dir", default="research/q10-2026-12")
        command.set_defaults(handler=handler)
    args = parser.parse_args(argv)
    return args.handler(args)


if __name__ == "__main__":
    raise SystemExit(main())
