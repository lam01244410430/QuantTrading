"""Offline deflated-Sharpe study runner (pre-registered plans, rounds 1-6).

See docs/research-deflated-sharpe-plan.md (round 1, C0-C10),
docs/research-deflated-sharpe-plan-round2.md (round 2, R1-R4),
docs/research-deflated-sharpe-plan-round3.md (round 3, R5-R10),
docs/research-deflated-sharpe-plan-round4.md (round 4, H1-H4, hedge),
docs/research-deflated-sharpe-plan-round5.md (round 5, I1-I4, hedge exit) and
docs/research-deflated-sharpe-plan-round6.md (round 6, J1-J4, hedge with the
long-leg period grid [20, 60] reopened).
Reads real Binance public market data (no key, no live orders), runs each
pre-registered candidate through the repo's own Research Lab / walk-forward
pipeline, and records one JSON manifest per candidate under --out-dir.

Trial accounting: cumulative N starts at 6 (the published SMA baseline) and
grows by each candidate's grid combinations in registration order, including
failures. Round 2 starts at N=32 and adds at most 12 (final N=44). Round 3
starts at N=44 and adds at most 12 (final N=56). Round 4 starts at N=56 and
adds 4 (final N=60); each hedge candidate freezes period at 60, so it costs
exactly 1 trial. Round 5 starts at N=60 and adds 4 (final N=64); each
hedge-exit candidate also freezes period at 60, so it costs exactly 1 trial.
Round 6 starts at N=64 and adds 8 (final N=72); each hedge candidate
reopens the long-leg period grid [20, 60], so it costs exactly 2 trials and
its deflated figure uses its own grid trial variance (see the round-6 plan),
not the R2b proxy.
Deflated
Sharpe is computed with robustness.analyse() on the walk-forward
OUT-OF-SAMPLE equity curve, exactly as backend/worker.py does, except trials
is the cumulative N instead of the single run's combinations.

Usage (from the repo root on Oregon):
    .venv/bin/python scripts/research_deflated_sharpe.py --out-dir research/deflated-sharpe-2026-12 --trials-start 32 --candidates R1,R2a,R2b,R3
    .venv/bin/python scripts/research_deflated_sharpe.py --out-dir research/deflated-sharpe-2026-12 --trials-start 40 --candidates R4-2024,R4-2025
    .venv/bin/python scripts/research_deflated_sharpe.py --out-dir research/deflated-sharpe-2026-12 --trials-start 44 --candidates R5,R6,R7,R8,R9,R10
"""

from __future__ import annotations

import argparse
import io
import json
import subprocess
import sys
import time
import zipfile
from collections import Counter
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.coin_backtest import canonical_csv_bytes, simulate_coin  # noqa: E402
from backend.composite import simulate_composite, walk_forward_composite  # noqa: E402
from backend.logistic import walk_forward_logistic  # noqa: E402
from backend.manifest import build_manifest  # noqa: E402
from backend.market import parse_klines  # noqa: E402
from backend.metrics import BARS_PER_YEAR  # noqa: E402
from backend.research_lab import research_lab  # noqa: E402
from backend.robustness import analyse as robustness_analyse  # noqa: E402
from backend.rotation import simulate_rotation, walk_forward_rotation  # noqa: E402
from backend.schemas import CompositeStrategy, LogisticStrategy, RotationRequest, WalkForwardRequest  # noqa: E402
from backend.walk_forward import fold_starts  # noqa: E402
from quanttrading import metrics as pure  # noqa: E402

API_URL = "https://data-api.binance.vision/api/v3/klines"
FUNDING_ARCHIVE = "https://data.binance.vision/data/futures/um"
BASELINE_TRIALS = 6
ROUND2_TRIALS_START = 32
GATE = 0.6
CAPITAL = Decimal("10000")
FEE = Decimal("0.001")
SLIPPAGE = Decimal("5")
ALLOCATION = Decimal("100")
HOLDOUT_DAYS = 365
# Round-4 trial variance (pre-registered in the round-4 plan): each hedge
# candidate freezes period at 60, so its own walk-forward grid has a single
# combination and its own sharpe_variance is 0 by construction. Using 0
# would make the deflated figure an upper bound (the C10 precedent) and the
# 0.6 gate meaningless, so the primary deflated figure uses the trial
# variance of the strategy family the hedge overlays — R2b's 0.1081, same
# data, same walk-forward protocol, and the period trials are counted in N.
# The variance-0 upper bound is recorded alongside for transparency.
R2B_TRIAL_VARIANCE = Decimal("0.1081")
FUTURES_FEE_SCENARIOS = (Decimal("0"), Decimal("0.0005"), Decimal("0.001"))
END = datetime(2026, 12, 10, tzinfo=timezone.utc)  # exclusive; last closed bar opens 2026-12-09
ROTATION_SYMBOLS = (
    "BTCUSDT", "ETHUSDT", "BNBUSDT", "SOLUSDT", "XRPUSDT",
    "DOGEUSDT", "ADAUSDT", "TRXUSDT", "LINKUSDT", "AVAXUSDT",
)


def fetch_bars(cache_dir: Path, symbol: str, interval: str, start: datetime,
               end: datetime | None = None, include_taker: bool = False) -> list[dict]:
    """Closed Binance Spot klines from `start` (inclusive) to `end` (exclusive).

    Default `end` is END (2026-12-10 exclusive). The cache file keeps the
    round-1 name for the default range without taker data, so round-1 caches
    stay valid; any other range / taker fetch gets its own cache file.
    """
    end = END if end is None else end
    if end == END and not include_taker:
        cache = cache_dir / f"{symbol}-{interval}-{start.date()}-2026-12-09.json"
    else:
        suffix = "-taker" if include_taker else ""
        cache = cache_dir / (
            f"{symbol}-{interval}-{start.date()}-to-{end.date()}{suffix}.json"
        )
    if cache.exists():
        rows = json.loads(cache.read_text())
        return [_bar(row) for row in rows]
    rows: list[dict] = []
    start_ms = int(start.timestamp() * 1000)
    end_ms = int(end.timestamp() * 1000)
    with httpx.Client(timeout=30) as client:
        while start_ms < end_ms:
            response = client.get(API_URL, params={
                "symbol": symbol, "interval": interval,
                "startTime": start_ms, "endTime": end_ms, "limit": 1000,
            })
            response.raise_for_status()
            parsed, _skipped = parse_klines(response.json(), symbol, interval)
            closed = [row for row in parsed if row["is_closed"] and row["open_ts"] < end]
            if not closed:
                break
            rows.extend(closed)
            start_ms = int(closed[-1]["open_ts"].timestamp() * 1000)
            interval_ms = {"1d": 86400, "4h": 14400, "1h": 3600}[interval] * 1000
            start_ms += interval_ms
            time.sleep(0.05)
    rows.sort(key=lambda row: row["open_ts"])
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps([_dump(row) for row in rows]))
    return rows


def _funding_rows_from_zip(content: bytes) -> list[tuple[int, str]]:
    """Parse one Binance funding-rate archive zip.

    Monthly/daily archive CSVs have header
    ``calc_time,funding_interval_hours,last_funding_rate``.
    """
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        name = archive.namelist()[0]
        lines = archive.read(name).decode().splitlines()
    rows = []
    for line in lines[1:]:
        parts = line.split(",")
        if len(parts) < 3:
            continue
        rows.append((int(parts[0]), parts[2].strip()))
    return rows


def fetch_funding(cache_dir: Path, symbol: str, start: datetime,
                  end: datetime | None = None) -> list[tuple[int, str]]:
    """Public Binance Futures funding prints (no key).

    Source: the official Binance public data archive
    (data.binance.vision/data/futures/um), monthly zips, with daily zips as
    fallback for a month whose monthly file is not published yet (e.g. the
    current partial month). The live ``fapi.binance.com`` endpoint is
    geo-blocked from the Oregon host (HTTP 451, "restricted location"), so it
    cannot be used here; the archive carries the same underlying prints.
    Returns [(calc_time_ms, rate)] sorted by time.
    """
    end = END if end is None else end
    cache = cache_dir / f"funding-{symbol}-{start.date()}-to-{end.date()}.json"
    if cache.exists():
        return [(int(ts), rate) for ts, rate in json.loads(cache.read_text())]
    end_ms = int(end.timestamp() * 1000)
    prints: list[tuple[int, str]] = []
    with httpx.Client(timeout=60) as client:
        year, month = start.year, start.month
        while (year, month) <= (end.year, end.month):
            monthly_url = (
                f"{FUNDING_ARCHIVE}/monthly/fundingRate/{symbol}/"
                f"{symbol}-fundingRate-{year}-{month:02d}.zip"
            )
            response = client.get(monthly_url)
            if response.status_code == 200:
                rows = _funding_rows_from_zip(response.content)
            elif response.status_code == 404:
                # Current partial month: fall back to one daily zip per day.
                rows = []
                day = datetime(year, month, 1, tzinfo=timezone.utc)
                while day.month == month and day < end:
                    daily_url = (
                        f"{FUNDING_ARCHIVE}/daily/fundingRate/{symbol}/"
                        f"{symbol}-fundingRate-{day.year}-{day.month:02d}-{day.day:02d}.zip"
                    )
                    daily = client.get(daily_url)
                    if daily.status_code == 200:
                        rows.extend(_funding_rows_from_zip(daily.content))
                    elif daily.status_code != 404:
                        daily.raise_for_status()
                    day += timedelta(days=1)
                    time.sleep(0.05)
            else:
                response.raise_for_status()
                rows = []
            prints.extend(
                (ts, rate) for ts, rate in rows
                if int(start.timestamp() * 1000) <= ts < end_ms
            )
            time.sleep(0.05)
            month += 1
            if month == 13:
                year, month = year + 1, 1
    prints.sort()
    # Deduplicate (keep the first row per timestamp).
    seen: set[int] = set()
    unique: list[tuple[int, str]] = []
    for ts, rate in prints:
        if ts not in seen:
            seen.add(ts)
            unique.append((ts, rate))
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(unique))
    return unique


def attach_funding_offline(bars: list[dict], prints: list[tuple[int, str]]) -> list[dict]:
    """Mirror backend/funding.py::attach_funding (same no-look-ahead buckets).

    Each bar gets the funding prints with timestamp <= its close and > the
    previous bar's close, plus ``close_ms`` / ``funding_first_ms`` exactly as
    the backend's feature code expects.
    """
    first_ms = prints[0][0] if prints else None
    step_ms = 86400 * 1000  # round-2 funding runs are 1d bars only
    attached = []
    cursor = 0
    previous_close_ms = None
    for bar in bars:
        close_ms = int(bar["open_ts"].timestamp() * 1000) + step_ms - 1
        bucket = []
        while cursor < len(prints) and prints[cursor][0] <= close_ms:
            timestamp, rate = prints[cursor]
            if previous_close_ms is not None and timestamp > previous_close_ms:
                bucket.append((timestamp, rate))
            cursor += 1
        attached.append({
            **bar,
            "close_ms": close_ms,
            "funding": bucket,
            "funding_first_ms": first_ms,
        })
        previous_close_ms = close_ms
    return attached


def _dump(row: dict) -> dict:
    taker = row.get("taker_buy_volume")
    return {
        "open_ts": row["open_ts"].isoformat(),
        "open": str(row["open"]), "high": str(row["high"]), "low": str(row["low"]),
        "close": str(row["close"]), "volume": str(row["volume"]),
        "taker_buy_volume": None if taker is None else str(taker),
    }


def _bar(row: dict) -> dict:
    taker = row.get("taker_buy_volume")
    return {
        "open_ts": datetime.fromisoformat(row["open_ts"]),
        "open": Decimal(row["open"]), "high": Decimal(row["high"]), "low": Decimal(row["low"]),
        "close": Decimal(row["close"]), "volume": Decimal(row["volume"]),
        "taker_buy_volume": None if taker is None else Decimal(taker),
    }


def data_sha256(bars: list[dict]) -> str:
    return sha256(canonical_csv_bytes(bars)).hexdigest()


def code_version() -> str:
    try:
        return subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=Path(__file__).resolve().parent.parent,
            check=True, capture_output=True, text=True, timeout=10,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def deflated(equities: list[float], fills, interval: str, trials: int, sharpe_variance) -> dict:
    """Same call the worker makes, but with the cumulative trial count."""
    found = robustness_analyse(
        equities, fills, BARS_PER_YEAR[interval],
        trials=trials, trial_variance=float(sharpe_variance or 0),
    )
    if found is None:
        return {"deflated_sharpe": None, "trades": None, "sharpe_low": None, "sharpe_high": None}
    return {
        "deflated_sharpe": found.deflated_sharpe,
        "trades": found.trades,
        "sharpe_low": found.sharpe_low,
        "sharpe_high": found.sharpe_high,
    }


def frozen_params(report) -> dict:
    fold_params = [tuple(sorted(fold.params.items())) for fold in report.folds]
    selections = Counter(fold_params)
    return dict(max(reversed(fold_params), key=selections.__getitem__))


def base_record(candidate_id: str, config: dict, bars, trials_new: int, trials_cum: int) -> dict:
    return {
        "candidate": candidate_id,
        "config": config,
        "data": {
            "source": "binance-spot public klines (data-api.binance.vision, no key)",
            "bars": len(bars),
            "first_bar": bars[0]["open_ts"].isoformat(),
            "last_bar": bars[-1]["open_ts"].isoformat(),
            "data_sha256": data_sha256(bars),
        },
        "trials_new": trials_new,
        "trials_cumulative": trials_cum,
        "gate": GATE,
        "manifest": build_manifest(
            config=config, data_sha256=data_sha256(bars), code_version=code_version(),
        ),
    }


def simulation_kwargs(symbol: str, interval: str, **extra) -> dict:
    return {
        "allocation_pct": ALLOCATION, "fee_rate": FEE,
        "starting_capital": CAPITAL,
        "source_label": f"binance-spot:{symbol}:{interval}",
        "slippage_bps": SLIPPAGE, **extra,
    }


def wf_search(grid: dict, train_bars: int = 300, test_bars: int = 100) -> WalkForwardRequest:
    return WalkForwardRequest(
        train_bars=train_bars, test_bars=test_bars, objective="sharpe", grid=grid,
    )


def run_lab_candidate(candidate_id: str, bars, *, strategy: str, grid: dict,
                      interval: str, symbol: str, holdout_bars: int,
                      trials_new: int, trials_cum: int, **simulation_extra) -> dict:
    config = {
        "candidate": candidate_id, "strategy": strategy, "grid": grid,
        "symbol": symbol, "interval": interval, "holdout_bars": holdout_bars,
        "fee_rate": str(FEE), "slippage_bps": str(SLIPPAGE),
        "train_bars": 300, "test_bars": 100, "objective": "sharpe",
        **{key: str(value) for key, value in simulation_extra.items()},
    }
    record = base_record(candidate_id, config, bars, trials_new, trials_cum)
    result = research_lab(
        bars, strategy=strategy, params={}, search=wf_search(grid),
        interval=interval, holdout_bars=holdout_bars,
        **simulation_kwargs(symbol, interval, **simulation_extra),
    )
    report = result.walk_forward
    lab = result.research_lab
    record.update({
        "oos_sharpe": report.out_of_sample_sharpe,
        "in_sample_sharpe": report.in_sample_sharpe,
        "efficiency": report.efficiency,
        "profitable_folds": report.profitable_folds,
        "folds": len(report.folds),
        "fills_oos": sum(fold.out_of_sample.fills for fold in report.folds),
        "combinations": report.combinations,
        "sharpe_variance": report.sharpe_variance,
        "frozen_params": lab.frozen_params,
        "frozen_data_sha256": lab.frozen_data_sha256,
        "holdout": {
            "sharpe": lab.holdout.sharpe, "return_pct": lab.holdout.return_pct,
            "fills": lab.holdout.fills, "bars": lab.holdout.bars,
            "start_time": lab.holdout.start_time, "end_time": lab.holdout.end_time,
        },
        "break_even_fee_rate": lab.break_even_fee_rate,
        "break_even_slippage_bps": lab.break_even_slippage_bps,
        "cost_scenarios": [
            {"fee_rate": row.fee_rate, "slippage_bps": row.slippage_bps,
             "sharpe": row.sharpe, "return_pct": row.return_pct, "fills": row.fills}
            for row in lab.cost_scenarios
        ],
    })
    record["robustness"] = deflated(
        [float(point.equity) for point in result.equity_curve], result.fills,
        interval, trials_cum, report.sharpe_variance,
    )
    record["passes_gate"] = (
        record["robustness"]["deflated_sharpe"] is not None
        and float(record["robustness"]["deflated_sharpe"]) >= GATE
    )
    return record


def run_composite(cache_dir: Path, trials_cum: int) -> dict:
    bars = fetch_bars(cache_dir, "BTCUSDT", "1d", datetime(2021, 1, 1, tzinfo=timezone.utc))
    holdout = HOLDOUT_DAYS
    strategy = CompositeStrategy.model_validate({
        "score": {"components": [
            {"feature": "momentum", "period": 20, "direction": "high"},
            {"feature": "rsi", "period": 14, "direction": "low"},
        ], "weighting": "equal"},
        "zscore_bars": 100, "entry": "0.5", "exit": "0",
    })
    config = {
        "candidate": "C7", "strategy": "composite",
        "score": strategy.score.model_dump(mode="json"),
        "entry": strategy.entry, "exit": strategy.exit,
        "grid": {"zscore_bars": [50, 100]},
        "symbol": "BTCUSDT", "interval": "1d", "holdout_bars": holdout,
        "fee_rate": str(FEE), "slippage_bps": str(SLIPPAGE),
        "train_bars": 300, "test_bars": 100, "objective": "sharpe",
    }
    record = base_record("C7", config, bars, 2, trials_cum)
    pre = bars[:-holdout]
    result = walk_forward_composite(
        pre, composite=strategy, search=wf_search({"zscore_bars": [50, 100]}),
        interval="1d", **simulation_kwargs("BTCUSDT", "1d"),
    )
    report = result.walk_forward
    frozen = frozen_params(report)
    holdout_result = simulate_composite(
        bars, composite={**strategy.model_dump(mode="json"), "zscore_bars": frozen["zscore_bars"]},
        start=len(bars) - holdout, **simulation_kwargs("BTCUSDT", "1d"),
    )
    record.update({
        "oos_sharpe": report.out_of_sample_sharpe,
        "in_sample_sharpe": report.in_sample_sharpe,
        "efficiency": report.efficiency,
        "profitable_folds": report.profitable_folds,
        "folds": len(report.folds),
        "fills_oos": sum(fold.out_of_sample.fills for fold in report.folds),
        "combinations": report.combinations,
        "sharpe_variance": report.sharpe_variance,
        "frozen_params": frozen,
        "holdout": {
            "sharpe": holdout_result.metrics.sharpe,
            "return_pct": holdout_result.metrics.return_pct,
            "fills": len(holdout_result.fills), "bars": holdout,
            "start_time": holdout_result.equity_curve[0].time,
            "end_time": holdout_result.equity_curve[-1].time,
        },
        "cost_scenarios": "not_run",
        "break_even_fee_rate": None, "break_even_slippage_bps": None,
    })
    record["robustness"] = deflated(
        [float(point.equity) for point in result.equity_curve], result.fills,
        "1d", trials_cum, report.sharpe_variance,
    )
    record["passes_gate"] = (
        record["robustness"]["deflated_sharpe"] is not None
        and float(record["robustness"]["deflated_sharpe"]) >= GATE
    )
    return record


def run_logistic(cache_dir: Path, candidate_id: str, *, features: list[dict],
                  trials_new: int, trials_cum: int,
                  include_taker: bool = False, funding: bool = False) -> dict:
    bars = fetch_bars(
        cache_dir, "BTCUSDT", "1d", datetime(2021, 1, 1, tzinfo=timezone.utc),
        include_taker=include_taker,
    )
    funding_prints: list[tuple[int, str]] = []
    if funding:
        funding_prints = fetch_funding(
            cache_dir, "BTCUSDT", datetime(2021, 1, 1, tzinfo=timezone.utc),
        )
        bars = attach_funding_offline(bars, funding_prints)
    holdout = HOLDOUT_DAYS
    strategy = LogisticStrategy.model_validate({
        "features": features,
        "horizon": 5, "l2": "0.1", "entry": "0.55", "exit": "0.50",
    })
    config = {
        "candidate": candidate_id, "strategy": "logistic",
        "features": strategy.model_dump(mode="json"),
        "grid": {"zscore_bars": [50, 100]},
        "symbol": "BTCUSDT", "interval": "1d", "holdout_bars": holdout,
        "fee_rate": str(FEE), "slippage_bps": str(SLIPPAGE),
        "train_bars": 300, "test_bars": 100, "objective": "sharpe",
    }
    record = base_record(candidate_id, config, bars, trials_new, trials_cum)
    if funding:
        # canonical_csv_bytes hashes OHLCV only, so record the non-price
        # inputs separately for reproducibility.
        record["data"]["funding_source"] = (
            "binance futures public data archive "
            "(data.binance.vision/data/futures/um, monthly zips + daily "
            "fallback; fapi.binance.com is geo-blocked from Oregon, HTTP 451)"
        )
        record["data"]["funding_prints"] = len(funding_prints)
        record["data"]["funding_first"] = (
            datetime.fromtimestamp(funding_prints[0][0] / 1000, tz=timezone.utc).isoformat()
            if funding_prints else None
        )
        record["data"]["funding_last"] = (
            datetime.fromtimestamp(funding_prints[-1][0] / 1000, tz=timezone.utc).isoformat()
            if funding_prints else None
        )
        record["data"]["funding_sha256"] = sha256(
            json.dumps(funding_prints).encode(),
        ).hexdigest()
    if include_taker:
        record["data"]["taker_sha256"] = sha256(
            ",".join(
                "" if bar.get("taker_buy_volume") is None else str(bar["taker_buy_volume"])
                for bar in bars
            ).encode(),
        ).hexdigest()
        record["data"]["taker_missing_bars"] = sum(
            1 for bar in bars if bar.get("taker_buy_volume") is None
        )
    pre = bars[:-holdout]
    result = walk_forward_logistic(
        pre, logistic=strategy, search=wf_search({"zscore_bars": [50, 100]}),
        interval="1d", **simulation_kwargs("BTCUSDT", "1d"),
    )
    report = result.walk_forward
    frozen = frozen_params(report)
    # Holdout via a single-value walk-forward: the last test window ends on the
    # newest bar, so it is exactly the 365-bar holdout; the frozen value is the
    # only candidate, so no fitting happens on the holdout.
    trick = walk_forward_logistic(
        bars, logistic=strategy,
        search=wf_search({"zscore_bars": [frozen["zscore_bars"]]}, train_bars=900, test_bars=365),
        interval="1d", **simulation_kwargs("BTCUSDT", "1d"),
    )
    starts = fold_starts(len(bars), 900, 365)
    low = (len(starts) - 1) * 365
    high = low + 364
    curve = [Decimal(point.equity) for point in trick.equity_curve]
    times = [point.time for point in trick.equity_curve]
    segment = curve[max(low - 1, 0):high + 1]
    holdout_sharpe = pure.sharpe(segment, BARS_PER_YEAR["1d"])
    holdout_fills = sum(times[low] <= fill.fill_time <= times[high] for fill in trick.fills)
    record.update({
        "oos_sharpe": report.out_of_sample_sharpe,
        "in_sample_sharpe": report.in_sample_sharpe,
        "efficiency": report.efficiency,
        "profitable_folds": report.profitable_folds,
        "folds": len(report.folds),
        "fills_oos": sum(fold.out_of_sample.fills for fold in report.folds),
        "combinations": report.combinations,
        "sharpe_variance": report.sharpe_variance,
        "frozen_params": frozen,
        "holdout": {
            "sharpe": None if holdout_sharpe is None else format(
                holdout_sharpe.quantize(Decimal("0.0001")), "f"),
            "return_pct": format(
                ((segment[-1] / segment[0] - 1) * 100).quantize(Decimal("0.0001")), "f"),
            "fills": holdout_fills, "bars": holdout,
            "start_time": trick.equity_curve[low].time,
            "end_time": trick.equity_curve[high].time,
        },
        "holdout_method": "single-value walk-forward (train 900, test 365); last test window is the holdout",
        "cost_scenarios": "not_run",
        "break_even_fee_rate": None, "break_even_slippage_bps": None,
    })
    record["robustness"] = deflated(
        [float(point.equity) for point in result.equity_curve], result.fills,
        "1d", trials_cum, report.sharpe_variance,
    )
    record["passes_gate"] = (
        record["robustness"]["deflated_sharpe"] is not None
        and float(record["robustness"]["deflated_sharpe"]) >= GATE
    )
    return record


def run_rotation_variant(cache_dir: Path, candidate_id: str, *,
                         absolute_filter: bool, regime_sma: int | None,
                         trials_new: int, trials_cum: int,
                         end: datetime | None = None,
                         selected_from: dict | None = None,
                         feature: str = "momentum",
                         weighting: str = "equal",
                         top_k: int = 2,
                         rebalance_bars: int = 7,
                         hedge: dict | None = None,
                         grid_periods: tuple[int, ...] | None = None,
                         use_own_variance: bool = False) -> dict:
    """Rotation variant; round 3 generalises feature/weighting/top_k/rebalance.

    Only the runner sets these per candidate (pre-registered in the round-3
    plan); the backend rotation engine and its validation are unchanged.
    The grid stays period [20, 60] for every round-3 candidate.

    Round 4 adds `hedge` (pre-registered in the round-4 plan): the R2b base
    plus a short-BTC hedge overlay. The period grid is frozen to [60]
    (1 trial per candidate), real BTC funding prints are fetched from the
    Binance public archive and plumbed into the engine, the deflated figure
    uses the pre-registered R2b trial variance (see R2B_TRIAL_VARIANCE),
    and a futures-fee cost scan runs on top (not new trials).

    Round 6 (pre-registered in the round-6 plan) reopens the long-leg
    period grid for hedge candidates: `grid_periods=(20, 60)` (2 trials per
    candidate) and `use_own_variance=True`, so the deflated figure uses the
    run's own `report.sharpe_variance` — the mean over folds of the sample
    variance of in-sample Sharpe across the two grid values — instead of
    the R2b proxy. The engine needs no change: `walk_forward_rotation`
    already prepares every grid period, picks the best per fold, and
    computes `sharpe_variance` from the grid.
    """
    start = datetime(2021, 1, 1, tzinfo=timezone.utc)
    end = END if end is None else end
    series = {
        symbol: fetch_bars(cache_dir, symbol, "1d", start, end=end)
        for symbol in ROTATION_SYMBOLS
    }
    holdout = HOLDOUT_DAYS
    if grid_periods is not None:
        grid = {"period": list(grid_periods)}
    else:
        grid = {"period": [60]} if hedge is not None else {"period": [20, 60]}
    rotation_spec = {
        "symbols": list(ROTATION_SYMBOLS), "feature": feature, "period": 20,
        "direction": "high", "top_k": top_k, "rebalance_bars": rebalance_bars,
        "weighting": weighting,
        "absolute_filter": absolute_filter, "regime_sma": regime_sma,
    }
    if hedge is not None:
        rotation_spec["hedge"] = hedge
    rotation = RotationRequest.model_validate(rotation_spec)
    config = {
        "candidate": candidate_id, "strategy": "rotation",
        "rotation": rotation.model_dump(mode="json"),
        "grid": grid,
        "symbols": list(ROTATION_SYMBOLS), "interval": "1d", "holdout_bars": holdout,
        "fee_rate": str(FEE), "slippage_bps": str(SLIPPAGE),
        "train_bars": 300, "test_bars": 100, "objective": "sharpe",
        "data_end": end.date().isoformat(),
    }
    if selected_from is not None:
        config["selected_from"] = selected_from
    record = base_record(candidate_id, config, series["BTCUSDT"], trials_new, trials_cum)
    record["data"]["symbols"] = list(ROTATION_SYMBOLS)
    record["data"]["data_sha256"] = sha256(
        b"".join(canonical_csv_bytes(series[symbol]) for symbol in ROTATION_SYMBOLS),
    ).hexdigest()
    rotation_costs = {
        "allocation_pct": ALLOCATION, "fee_rate": FEE,
        "starting_capital": CAPITAL, "slippage_bps": SLIPPAGE,
    }
    funding_prints: list[tuple[int, str]] = []
    funding_btc = None
    if hedge is not None:
        funding_prints = fetch_funding(cache_dir, "BTCUSDT", start, end=end)
        attached = attach_funding_offline(series["BTCUSDT"], funding_prints)
        series["BTCUSDT"] = attached
        funding_btc = [bar["funding"] for bar in attached]
        record["data"]["funding_source"] = (
            "binance futures public data archive "
            "(data.binance.vision/data/futures/um, monthly zips + daily "
            "fallback; fapi.binance.com is geo-blocked from Oregon, HTTP 451)"
        )
        record["data"]["funding_prints"] = len(funding_prints)
        record["data"]["funding_first"] = (
            datetime.fromtimestamp(funding_prints[0][0] / 1000, tz=timezone.utc).isoformat()
            if funding_prints else None
        )
        record["data"]["funding_last"] = (
            datetime.fromtimestamp(funding_prints[-1][0] / 1000, tz=timezone.utc).isoformat()
            if funding_prints else None
        )
        record["data"]["funding_sha256"] = sha256(
            json.dumps(funding_prints).encode(),
        ).hexdigest()

    def run_once(futures_fee_rate: Decimal):
        """One walk-forward + frozen holdout at a given hedge futures fee."""
        spec = dict(rotation_spec)
        if hedge is not None:
            spec["hedge"] = {**hedge, "futures_fee_rate": str(futures_fee_rate)}
        candidate_rotation = RotationRequest.model_validate(spec)
        pre = {symbol: rows[:-holdout] for symbol, rows in series.items()}
        result = walk_forward_rotation(
            pre, rotation=candidate_rotation, search=wf_search(grid),
            interval="1d",
            funding_btc=funding_btc[:-holdout] if funding_btc is not None else None,
            **rotation_costs,
        )
        report = result.walk_forward
        frozen = frozen_params(report)
        holdout_start = len(series["BTCUSDT"]) - holdout
        holdout_result = simulate_rotation(
            series, rotation={**spec, "period": frozen["period"]},
            start=holdout_start, anchor=holdout_start,
            params_at=lambda _index: frozen,
            interval="1d", funding_btc=funding_btc, **rotation_costs,
        )
        return result, report, frozen, holdout_result

    result, report, frozen, holdout_result = run_once(
        rotation.hedge.futures_fee_rate if hedge is not None
        else Decimal("0.0005"),
    )
    record.update({
        "oos_sharpe": report.out_of_sample_sharpe,
        "in_sample_sharpe": report.in_sample_sharpe,
        "efficiency": report.efficiency,
        "profitable_folds": report.profitable_folds,
        "folds": len(report.folds),
        "fills_oos": sum(fold.out_of_sample.fills for fold in report.folds),
        "combinations": report.combinations,
        "sharpe_variance": report.sharpe_variance,
        "frozen_params": frozen,
        "fold_returns": [
            {
                "test_start": fold.test_start,
                "test_end": fold.test_end,
                "return_pct": fold.out_of_sample.return_pct,
                "sharpe": fold.out_of_sample.sharpe,
                "fills": fold.out_of_sample.fills,
            }
            for fold in report.folds
        ],
        "holdout": {
            "sharpe": holdout_result.metrics.sharpe,
            "return_pct": holdout_result.metrics.return_pct,
            "fills": len(holdout_result.fills), "bars": holdout,
            "start_time": holdout_result.equity_curve[0].time,
            "end_time": holdout_result.equity_curve[-1].time,
        },
        "break_even_fee_rate": None, "break_even_slippage_bps": None,
    })
    if hedge is not None:
        hedge_fills = [
            fill for fill in result.fills
            if fill.kind in ("hedge_open", "hedge_close")
        ]
        record["hedge_fills_oos"] = len(hedge_fills)
        record["hedge"] = {
            "fills": result.rotation.hedge_fills,
            "realized_pnl": result.rotation.hedge_realized_pnl,
            "funding_pnl": result.rotation.hedge_funding_pnl,
            "max_adverse_excursion_pct": result.rotation.hedge_max_adverse_excursion_pct,
            "bars_open": result.rotation.hedge_bars_open,
            "holdout_fills": sum(
                1 for fill in holdout_result.fills
                if fill.kind in ("hedge_open", "hedge_close")
            ),
            "holdout_realized_pnl": holdout_result.rotation.hedge_realized_pnl,
            "holdout_funding_pnl": holdout_result.rotation.hedge_funding_pnl,
            "holdout_bars_open": holdout_result.rotation.hedge_bars_open,
        }
        # Futures-fee cost scan (same config, re-run — not new trials).
        # The base fee (0.0005) is the main run above; only the other two
        # scenarios need a re-run.
        base_fee = rotation.hedge.futures_fee_rate
        scenarios = []
        for fee in FUTURES_FEE_SCENARIOS:
            if fee == base_fee:
                scanned, scanned_report, _, scanned_holdout = (
                    result, report, frozen, holdout_result,
                )
            else:
                scanned, scanned_report, _, scanned_holdout = run_once(fee)
            oos_equities = [Decimal(point.equity) for point in scanned.equity_curve]
            scenarios.append({
                "futures_fee_rate": str(fee),
                "oos_sharpe": scanned_report.out_of_sample_sharpe,
                "oos_return_pct": format(
                    (oos_equities[-1] / oos_equities[0] - 1) * 100, ".4f",
                ),
                "holdout_sharpe": scanned_holdout.metrics.sharpe,
                "holdout_return_pct": scanned_holdout.metrics.return_pct,
                "fills_oos": sum(
                    fold.out_of_sample.fills for fold in scanned_report.folds
                ),
            })
        record["cost_scenarios"] = scenarios
    else:
        record["cost_scenarios"] = "not_run"
    # Hedge fills are a separate short ledger; the long-only round-trip
    # pairing in robustness.analyse would corrupt them, so they are
    # excluded from the fills passed to the deflated computation (the
    # equity curve, which carries the hedge P&L, is unchanged).
    long_fills = [
        fill for fill in result.fills
        if fill.kind not in ("hedge_open", "hedge_close")
    ]
    if hedge is not None:
        if use_own_variance:
            # Round 6 (pre-registered in the round-6 plan): the grid has two
            # period values, so this run's own sharpe_variance is computed
            # from the real grid — the mean over folds of the sample variance
            # (n-1) of in-sample Sharpe across period 20 and 60 on each
            # fold's train window, the same definition that produced R2b's
            # 0.1081. No R2b proxy.
            own_variance = Decimal(report.sharpe_variance)
            record["trial_variance_used"] = str(own_variance)
            record["trial_variance_note"] = (
                "Pre-registered in the round-6 plan: the period grid has two "
                "values [20, 60], so the primary deflated figure uses this "
                "run's own sharpe_variance — the mean over folds of the "
                "sample variance of in-sample Sharpe across the two grid "
                "values on each fold's train window (same definition as "
                "R2b's 0.1081), not the R2b proxy. "
                "robustness_variance0 is the upper bound with trial "
                "variance 0."
            )
            record["robustness"] = deflated(
                [float(point.equity) for point in result.equity_curve], long_fills,
                "1d", trials_cum, own_variance,
            )
        else:
            record["trial_variance_used"] = str(R2B_TRIAL_VARIANCE)
            record["trial_variance_note"] = (
                "Pre-registered in the round-4 plan: the frozen period grid has "
                "one combination, so this run's own sharpe_variance is 0 by "
                "construction; the primary deflated figure uses R2b's "
                "sharpe_variance (0.1081, same strategy family, same data, same "
                "walk-forward protocol). robustness_variance0 is the upper bound "
                "with trial variance 0."
            )
            record["robustness"] = deflated(
                [float(point.equity) for point in result.equity_curve], long_fills,
                "1d", trials_cum, R2B_TRIAL_VARIANCE,
            )
        record["robustness_variance0"] = deflated(
            [float(point.equity) for point in result.equity_curve], long_fills,
            "1d", trials_cum, 0,
        )
    else:
        record["robustness"] = deflated(
            [float(point.equity) for point in result.equity_curve], result.fills,
            "1d", trials_cum, report.sharpe_variance,
        )
    record["passes_gate"] = (
        record["robustness"]["deflated_sharpe"] is not None
        and float(record["robustness"]["deflated_sharpe"]) >= GATE
    )
    return record


def run_consensus(cache_dir: Path, trials_cum: int) -> dict:
    bars = fetch_bars(cache_dir, "BTCUSDT", "1h", datetime(2024, 1, 1, tzinfo=timezone.utc))
    holdout = 8760  # 365 days of hourly bars
    config = {
        "candidate": "C10", "strategy": "consensus",
        "params": "defaults (tier1 5, tier2 8, tier3 40, stop 20%, btc_drop 250 bps)",
        "symbol": "BTCUSDT", "interval": "1h", "holdout_bars": holdout,
        "fee_rate": str(FEE), "slippage_bps": str(SLIPPAGE),
        "note": "no walk-forward exists for consensus in the repo; fixed theory "
                "params, so the full period is out of sample (nothing fitted)",
    }
    record = base_record("C10", config, bars, 1, trials_cum)
    guard_closes = {
        row["open_ts"]: row["close"]
        for row in bars if row["open_ts"] >= bars[0]["open_ts"] - timedelta(hours=1)
    }
    full = simulate_coin(
        bars, strategy="consensus", params={},
        guard_closes=guard_closes, guard_window=timedelta(hours=1),
        **simulation_kwargs("BTCUSDT", "1h"),
    )
    holdout_result = simulate_coin(
        bars, strategy="consensus", params={}, start=len(bars) - holdout,
        guard_closes=guard_closes, guard_window=timedelta(hours=1),
        **simulation_kwargs("BTCUSDT", "1h"),
    )
    record.update({
        "oos_sharpe": full.metrics.sharpe,
        "oos_note": "full-period Sharpe (no walk-forward; params fixed, nothing fitted)",
        "in_sample_sharpe": None, "efficiency": None, "profitable_folds": None,
        "folds": None,
        "fills_oos": len(full.fills),
        "combinations": 1,
        "sharpe_variance": "0",
        "frozen_params": {},
        "holdout": {
            "sharpe": holdout_result.metrics.sharpe,
            "return_pct": holdout_result.metrics.return_pct,
            "fills": len(holdout_result.fills), "bars": holdout,
            "start_time": holdout_result.equity_curve[0].time,
            "end_time": holdout_result.equity_curve[-1].time,
        },
        "cost_scenarios": "not_run",
        "break_even_fee_rate": None, "break_even_slippage_bps": None,
    })
    # Single fixed parameter set: trial variance is 0, so the skill-less
    # benchmark is 0 by the repo formula; this deflated figure is an UPPER
    # BOUND, not a full deflated probability. See the plan.
    record["robustness"] = deflated(
        [float(point.equity) for point in full.equity_curve], full.fills,
        "1h", trials_cum, 0,
    )
    record["robustness_caveat"] = (
        "trial_variance is 0 (one fixed parameter set), so the benchmark is 0 "
        "and the cumulative trial count has no effect here; treat this deflated "
        "figure as an upper bound, not comparable with the walk-forward candidates"
    )
    record["passes_gate"] = (
        record["robustness"]["deflated_sharpe"] is not None
        and float(record["robustness"]["deflated_sharpe"]) >= GATE
    )
    return record


def select_r4_variant(out_dir: Path) -> dict:
    """Pre-registered R4 selection rule (see the round-2 plan).

    Best rotation variant = highest deflated prob among R1/R2a/R2b on the
    main protocol; ties break by OOS Sharpe, then holdout Sharpe. Only the
    filter configuration is carried over; `period` is re-searched per window.
    """
    best = None
    for candidate_id in ("R1", "R2a", "R2b"):
        path = out_dir / f"{candidate_id}.json"
        record = json.loads(path.read_text())
        key = (
            float(record["robustness"]["deflated_sharpe"]),
            float(record["oos_sharpe"]),
            float(record["holdout"]["sharpe"] or -9999),
        )
        if best is None or key > best[0]:
            best = (key, candidate_id, record)
    _, candidate_id, record = best
    rotation = record["config"]["rotation"]
    return {
        "rule": "highest deflated prob among R1/R2a/R2b (main protocol); "
                "ties by OOS Sharpe, then holdout Sharpe",
        "candidate": candidate_id,
        "absolute_filter": rotation["absolute_filter"],
        "regime_sma": rotation["regime_sma"],
        "deflated_sharpe": record["robustness"]["deflated_sharpe"],
        "oos_sharpe": record["oos_sharpe"],
        "holdout_sharpe": record["holdout"]["sharpe"],
    }


CANDIDATES = ("R1", "R2a", "R2b", "R3", "R4-2024", "R4-2025",
              "R5", "R6", "R7", "R8", "R9", "R10",
              "H1", "H2", "H3", "H4",
              "I1", "I2", "I3", "I4",
              "J1", "J2", "J3", "J4")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cache-dir", default="/tmp/quanttrade-deflated-sharpe")
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--candidates", default=",".join(CANDIDATES))
    parser.add_argument(
        "--trials-start", type=int, default=ROUND2_TRIALS_START,
        help="Cumulative trial count BEFORE the first candidate in this run "
             "(6 = the published baseline; 32 = round 2 start; use 29 to "
             "resume at C9 after C0-C8; 40 to resume at R4 after R1-R3; "
             "44 to resume at R5 for round 3; 56 to resume at H1 for round 4; "
             "60 to resume at I1 for round 5; 64 to resume at J1 for round 6).",
    )
    args = parser.parse_args()
    cache_dir = Path(args.cache_dir)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    wanted = [item.strip() for item in args.candidates.split(",") if item.strip()]

    daily = fetch_bars(cache_dir, "BTCUSDT", "1d", datetime(2021, 1, 1, tzinfo=timezone.utc))
    four_hour = None
    trials = args.trials_start
    results: list[dict] = []
    for candidate_id in wanted:
        started = time.time()
        if candidate_id == "C0":
            record = run_lab_candidate(
                "C0", daily, strategy="sma_cross",
                grid={"fast": [7, 14], "slow": [25, 50, 100]},
                interval="1d", symbol="BTCUSDT", holdout_bars=HOLDOUT_DAYS,
                trials_new=0, trials_cum=trials,
            )
        elif candidate_id == "C1":
            trials += 2
            record = run_lab_candidate(
                "C1", daily, strategy="rsi_reversion",
                grid={"period": [7, 14], "oversold": [30], "overbought": [70]},
                interval="1d", symbol="BTCUSDT", holdout_bars=HOLDOUT_DAYS,
                trials_new=2, trials_cum=trials,
            )
        elif candidate_id == "C2":
            trials += 6
            record = run_lab_candidate(
                "C2", daily, strategy="sma_cross",
                grid={"fast": [7, 14], "slow": [25, 50, 100]},
                interval="1d", symbol="BTCUSDT", holdout_bars=HOLDOUT_DAYS,
                trials_new=6, trials_cum=trials, risk_pct=Decimal("1"),
            )
        elif candidate_id == "C3":
            trials += 2
            record = run_lab_candidate(
                "C3", daily, strategy="momentum",
                grid={"period": [10, 20], "entry_pct": [5], "exit_pct": [0]},
                interval="1d", symbol="BTCUSDT", holdout_bars=HOLDOUT_DAYS,
                trials_new=2, trials_cum=trials,
            )
        elif candidate_id == "C4":
            trials += 2
            record = run_lab_candidate(
                "C4", daily, strategy="breakout",
                grid={"period": [20, 40], "exit_period": [10]},
                interval="1d", symbol="BTCUSDT", holdout_bars=HOLDOUT_DAYS,
                trials_new=2, trials_cum=trials,
            )
        elif candidate_id == "C5":
            trials += 1
            record = run_lab_candidate(
                "C5", daily, strategy="ma_deviation",
                grid={"period": [25], "entry_pct": [5], "exit_pct": [0], "stop_pct": [10]},
                interval="1d", symbol="BTCUSDT", holdout_bars=HOLDOUT_DAYS,
                trials_new=1, trials_cum=trials,
            )
        elif candidate_id == "C6":
            trials += 6
            if four_hour is None:
                four_hour = fetch_bars(
                    cache_dir, "BTCUSDT", "4h", datetime(2021, 1, 1, tzinfo=timezone.utc),
                )
            record = run_lab_candidate(
                "C6", four_hour, strategy="sma_cross",
                grid={"fast": [7, 14], "slow": [25, 50, 100]},
                interval="4h", symbol="BTCUSDT", holdout_bars=2190,
                trials_new=6, trials_cum=trials,
            )
        elif candidate_id == "C7":
            trials += 2
            record = run_composite(cache_dir, trials)
        elif candidate_id == "C8":
            trials += 2
            record = run_logistic(
                cache_dir, "C8",
                features=[{"feature": "momentum", "period": 20},
                          {"feature": "rsi", "period": 14}],
                trials_new=2, trials_cum=trials,
            )
        elif candidate_id == "C9":
            trials += 2
            record = run_rotation_variant(
                cache_dir, "C9", absolute_filter=False, regime_sma=None,
                trials_new=2, trials_cum=trials,
            )
        elif candidate_id == "C10":
            trials += 1
            record = run_consensus(cache_dir, trials)
        elif candidate_id == "R1":
            trials += 2
            record = run_rotation_variant(
                cache_dir, "R1", absolute_filter=True, regime_sma=None,
                trials_new=2, trials_cum=trials,
            )
        elif candidate_id == "R2a":
            trials += 2
            record = run_rotation_variant(
                cache_dir, "R2a", absolute_filter=False, regime_sma=200,
                trials_new=2, trials_cum=trials,
            )
        elif candidate_id == "R2b":
            trials += 2
            record = run_rotation_variant(
                cache_dir, "R2b", absolute_filter=True, regime_sma=200,
                trials_new=2, trials_cum=trials,
            )
        elif candidate_id == "R3":
            trials += 2
            record = run_logistic(
                cache_dir, "R3",
                features=[{"feature": "momentum", "period": 20},
                          {"feature": "rsi", "period": 14},
                          {"feature": "taker_buy_ratio", "period": 20},
                          {"feature": "funding_rate", "period": 7}],
                trials_new=2, trials_cum=trials,
                include_taker=True, funding=True,
            )
        elif candidate_id in ("R4-2024", "R4-2025"):
            trials += 2
            selection = select_r4_variant(out_dir)
            year = int(candidate_id.split("-")[1])
            cutoff = datetime(year, 12, 9, tzinfo=timezone.utc)
            record = run_rotation_variant(
                cache_dir, candidate_id,
                absolute_filter=selection["absolute_filter"],
                regime_sma=selection["regime_sma"],
                trials_new=2, trials_cum=trials,
                end=cutoff, selected_from=selection,
            )
        elif candidate_id == "R5":
            # Round 3: inverse-volatility weighting (rest = R2b).
            trials += 2
            record = run_rotation_variant(
                cache_dir, "R5", absolute_filter=True, regime_sma=200,
                trials_new=2, trials_cum=trials, weighting="inverse_volatility",
            )
        elif candidate_id == "R6":
            # Round 3: top_k 3 (rest = R2b).
            trials += 2
            record = run_rotation_variant(
                cache_dir, "R6", absolute_filter=True, regime_sma=200,
                trials_new=2, trials_cum=trials, top_k=3,
            )
        elif candidate_id == "R7":
            # Round 3: ma_gap feature (rest = R2b).
            trials += 2
            record = run_rotation_variant(
                cache_dir, "R7", absolute_filter=True, regime_sma=200,
                trials_new=2, trials_cum=trials, feature="ma_gap",
            )
        elif candidate_id == "R8":
            # Round 3: top_k 3 + inverse-volatility weighting.
            trials += 2
            record = run_rotation_variant(
                cache_dir, "R8", absolute_filter=True, regime_sma=200,
                trials_new=2, trials_cum=trials,
                weighting="inverse_volatility", top_k=3,
            )
        elif candidate_id == "R9":
            # Round 3: ma_gap feature + inverse-volatility weighting.
            trials += 2
            record = run_rotation_variant(
                cache_dir, "R9", absolute_filter=True, regime_sma=200,
                trials_new=2, trials_cum=trials,
                feature="ma_gap", weighting="inverse_volatility",
            )
        elif candidate_id == "R10":
            # Round 3: ma_gap feature + top_k 3.
            trials += 2
            record = run_rotation_variant(
                cache_dir, "R10", absolute_filter=True, regime_sma=200,
                trials_new=2, trials_cum=trials, feature="ma_gap", top_k=3,
            )
        elif candidate_id in ("H1", "H2", "H3", "H4"):
            # Round 4: R2b base + short-BTC hedge (1 trial each, period frozen
            # at 60). Hedge size x confirm bars, stop 10% fixed, real
            # futures taker fee 0.0005, real funding prints.
            trials += 1
            hedge = {
                "H1": {"enabled": True, "hedge_pct": "0.25", "hedge_confirm_bars": 1},
                "H2": {"enabled": True, "hedge_pct": "0.25", "hedge_confirm_bars": 3},
                "H3": {"enabled": True, "hedge_pct": "0.5", "hedge_confirm_bars": 1},
                "H4": {"enabled": True, "hedge_pct": "0.5", "hedge_confirm_bars": 3},
            }[candidate_id]
            record = run_rotation_variant(
                cache_dir, candidate_id, absolute_filter=True, regime_sma=200,
                trials_new=1, trials_cum=trials, hedge=hedge,
            )
        elif candidate_id in ("I1", "I2", "I3", "I4"):
            # Round 5: H1 base (R2b + hedge 25%, confirm 1, stop 10%) with a
            # revised hedge EXIT only (1 trial each, period frozen at 60).
            # I1 trailing stop 10% (full close), I2 trailing 5% partial 50%
            # (one-shot), I3 overlay (longs allowed while a hedge is open),
            # I4 tighter stop 5%. Real futures taker fee 0.0005, real
            # funding prints — same protocol as round 4.
            trials += 1
            hedge = {
                "I1": {"enabled": True, "hedge_pct": "0.25", "hedge_confirm_bars": 1,
                       "hedge_trailing_pct": "0.10"},
                "I2": {"enabled": True, "hedge_pct": "0.25", "hedge_confirm_bars": 1,
                       "hedge_trailing_pct": "0.05", "hedge_partial_pct": "0.5"},
                "I3": {"enabled": True, "hedge_pct": "0.25", "hedge_confirm_bars": 1,
                       "hedge_allow_longs": True},
                "I4": {"enabled": True, "hedge_pct": "0.25", "hedge_confirm_bars": 1,
                       "hedge_stop_pct": "0.05"},
            }[candidate_id]
            record = run_rotation_variant(
                cache_dir, candidate_id, absolute_filter=True, regime_sma=200,
                trials_new=1, trials_cum=trials, hedge=hedge,
            )
        elif candidate_id in ("J1", "J2", "J3", "J4"):
            # Round 6: H1-H4 hedge configs (R2b + short-BTC hedge, stop 10%,
            # no trailing / overlay / tighter stop — round 5 measured those
            # exits already) with the long-leg period grid reopened to
            # [20, 60] like R2b (2 trials each). The deflated figure uses
            # each run's own grid trial variance, not the R2b proxy.
            trials += 2
            hedge = {
                "J1": {"enabled": True, "hedge_pct": "0.25", "hedge_confirm_bars": 1},
                "J2": {"enabled": True, "hedge_pct": "0.25", "hedge_confirm_bars": 3},
                "J3": {"enabled": True, "hedge_pct": "0.5", "hedge_confirm_bars": 1},
                "J4": {"enabled": True, "hedge_pct": "0.5", "hedge_confirm_bars": 3},
            }[candidate_id]
            record = run_rotation_variant(
                cache_dir, candidate_id, absolute_filter=True, regime_sma=200,
                trials_new=2, trials_cum=trials, hedge=hedge,
                grid_periods=(20, 60), use_own_variance=True,
            )
        else:
            raise ValueError(f"unknown candidate {candidate_id}")
        record["seconds"] = round(time.time() - started, 1)
        (out_dir / f"{candidate_id}.json").write_text(json.dumps(record, indent=2, default=str))
        results.append(record)
        print(
            f"{candidate_id}: oos_sharpe={record['oos_sharpe']} "
            f"holdout={record['holdout']['sharpe']} "
            f"deflated={record['robustness']['deflated_sharpe']} "
            f"(N={record['trials_cumulative']}) pass={record['passes_gate']} "
            f"{record['seconds']}s",
            flush=True,
        )
    (out_dir / "summary.json").write_text(json.dumps(results, indent=2, default=str))
    # Merge with per-candidate files already in the out dir (a resumed run
    # must not drop earlier candidates from the summary).
    merged = {}
    for path in sorted(out_dir.glob("*.json")):
        if path.name == "summary.json":
            continue
        try:
            record = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        merged[record.get("candidate", path.stem)] = record
    (out_dir / "summary.json").write_text(json.dumps(
        [merged[key] for key in sorted(merged)], indent=2, default=str,
    ))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
