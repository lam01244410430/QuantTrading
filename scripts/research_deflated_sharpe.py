"""Offline deflated-Sharpe study runner (pre-registered plan).

See docs/research-deflated-sharpe-plan.md. Reads real Binance Spot public
klines (no key, no live orders), runs each pre-registered candidate through
the repo's own Research Lab / walk-forward pipeline, and records one JSON
manifest per candidate under --out-dir.

Trial accounting: cumulative N starts at 6 (the published SMA baseline) and
grows by each candidate's grid combinations in registration order, including
failures. Deflated Sharpe is computed with robustness.analyse() on the
walk-forward OUT-OF-SAMPLE equity curve, exactly as backend/worker.py does,
except trials is the cumulative N instead of the single run's combinations.

Usage (from the repo root on Oregon):
    .venv/bin/python scripts/research_deflated_sharpe.py --out-dir research/deflated-sharpe-2026-12
    .venv/bin/python scripts/research_deflated_sharpe.py --candidates C0 --out-dir research/deflated-sharpe-2026-12
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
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
BASELINE_TRIALS = 6
GATE = 0.6
CAPITAL = Decimal("10000")
FEE = Decimal("0.001")
SLIPPAGE = Decimal("5")
ALLOCATION = Decimal("100")
HOLDOUT_DAYS = 365
END = datetime(2026, 12, 10, tzinfo=timezone.utc)  # exclusive; last closed bar opens 2026-12-09
ROTATION_SYMBOLS = (
    "BTCUSDT", "ETHUSDT", "BNBUSDT", "SOLUSDT", "XRPUSDT",
    "DOGEUSDT", "ADAUSDT", "TRXUSDT", "LINKUSDT", "AVAXUSDT",
)


def fetch_bars(cache_dir: Path, symbol: str, interval: str, start: datetime) -> list[dict]:
    """Closed Binance Spot klines from `start` (inclusive) to END (exclusive)."""
    cache = cache_dir / f"{symbol}-{interval}-{start.date()}-2026-12-09.json"
    if cache.exists():
        rows = json.loads(cache.read_text())
        return [_bar(row) for row in rows]
    rows: list[dict] = []
    start_ms = int(start.timestamp() * 1000)
    end_ms = int(END.timestamp() * 1000)
    with httpx.Client(timeout=30) as client:
        while start_ms < end_ms:
            response = client.get(API_URL, params={
                "symbol": symbol, "interval": interval,
                "startTime": start_ms, "endTime": end_ms, "limit": 1000,
            })
            response.raise_for_status()
            parsed, _skipped = parse_klines(response.json(), symbol, interval)
            closed = [row for row in parsed if row["is_closed"] and row["open_ts"] < END]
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


def _dump(row: dict) -> dict:
    return {
        "open_ts": row["open_ts"].isoformat(),
        "open": str(row["open"]), "high": str(row["high"]), "low": str(row["low"]),
        "close": str(row["close"]), "volume": str(row["volume"]),
    }


def _bar(row: dict) -> dict:
    return {
        "open_ts": datetime.fromisoformat(row["open_ts"]),
        "open": Decimal(row["open"]), "high": Decimal(row["high"]), "low": Decimal(row["low"]),
        "close": Decimal(row["close"]), "volume": Decimal(row["volume"]),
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


def run_logistic(cache_dir: Path, trials_cum: int) -> dict:
    bars = fetch_bars(cache_dir, "BTCUSDT", "1d", datetime(2021, 1, 1, tzinfo=timezone.utc))
    holdout = HOLDOUT_DAYS
    strategy = LogisticStrategy.model_validate({
        "features": [{"feature": "momentum", "period": 20}, {"feature": "rsi", "period": 14}],
        "horizon": 5, "l2": "0.1", "entry": "0.55", "exit": "0.50",
    })
    config = {
        "candidate": "C8", "strategy": "logistic",
        "features": strategy.model_dump(mode="json"),
        "grid": {"zscore_bars": [50, 100]},
        "symbol": "BTCUSDT", "interval": "1d", "holdout_bars": holdout,
        "fee_rate": str(FEE), "slippage_bps": str(SLIPPAGE),
        "train_bars": 300, "test_bars": 100, "objective": "sharpe",
    }
    record = base_record("C8", config, bars, 2, trials_cum)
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
    first_test = starts[0] + 900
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


def run_rotation(cache_dir: Path, trials_cum: int) -> dict:
    start = datetime(2021, 1, 1, tzinfo=timezone.utc)
    series = {symbol: fetch_bars(cache_dir, symbol, "1d", start) for symbol in ROTATION_SYMBOLS}
    holdout = HOLDOUT_DAYS
    rotation = RotationRequest.model_validate({
        "symbols": list(ROTATION_SYMBOLS), "feature": "momentum", "period": 20,
        "direction": "high", "top_k": 2, "rebalance_bars": 7, "weighting": "equal",
    })
    config = {
        "candidate": "C9", "strategy": "rotation",
        "rotation": rotation.model_dump(mode="json"),
        "grid": {"period": [20, 60]},
        "symbols": list(ROTATION_SYMBOLS), "interval": "1d", "holdout_bars": holdout,
        "fee_rate": str(FEE), "slippage_bps": str(SLIPPAGE),
        "train_bars": 300, "test_bars": 100, "objective": "sharpe",
    }
    record = base_record("C9", config, series["BTCUSDT"], 2, trials_cum)
    record["data"]["symbols"] = list(ROTATION_SYMBOLS)
    record["data"]["data_sha256"] = sha256(
        b"".join(canonical_csv_bytes(series[symbol]) for symbol in ROTATION_SYMBOLS),
    ).hexdigest()
    rotation_costs = {
        "allocation_pct": ALLOCATION, "fee_rate": FEE,
        "starting_capital": CAPITAL, "slippage_bps": SLIPPAGE,
    }
    pre = {symbol: rows[:-holdout] for symbol, rows in series.items()}
    result = walk_forward_rotation(
        pre, rotation=rotation, search=wf_search({"period": [20, 60]}),
        interval="1d", **rotation_costs,
    )
    report = result.walk_forward
    frozen = frozen_params(report)
    holdout_start = len(series["BTCUSDT"]) - holdout
    holdout_result = simulate_rotation(
        series, rotation={**rotation.model_dump(mode="json"), "period": frozen["period"]},
        start=holdout_start, anchor=holdout_start,
        params_at=lambda _index: frozen,
        interval="1d", **rotation_costs,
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


CANDIDATES = ("C0", "C1", "C2", "C3", "C4", "C5", "C6", "C7", "C8", "C9", "C10")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cache-dir", default="/tmp/quanttrade-deflated-sharpe")
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--candidates", default=",".join(CANDIDATES))
    parser.add_argument(
        "--trials-start", type=int, default=BASELINE_TRIALS,
        help="Cumulative trial count BEFORE the first candidate in this run "
             "(6 = the published baseline; use 29 to resume at C9 after C0-C8).",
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
            record = run_logistic(cache_dir, trials)
        elif candidate_id == "C9":
            trials += 2
            record = run_rotation(cache_dir, trials)
        elif candidate_id == "C10":
            trials += 1
            record = run_consensus(cache_dir, trials)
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
    for path in sorted(out_dir.glob("C*.json")):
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
