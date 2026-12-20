"""Offline walk-forward research with frozen configurations and separate holdouts."""

from bisect import bisect_left
from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import date, datetime, time, timezone
from decimal import Decimal, localcontext
from hashlib import sha256
from itertools import product

from quanttrading.engine import ACCOUNTING

from .coin_backtest import canonical_csv_bytes, simulate_coin
from .metrics import BARS_PER_YEAR
from .research_data import canonical_json_bytes, decimal_text
from .research_governance import finalize_artifact, verify_artifact
from .rotation import simulate_rotation, walk_forward_rotation
from .schemas import (
    BacktestResult, ResearchLabCostScenario, ResearchLabHoldout, ResearchLabReport, WalkForwardRequest,
)
from .sizing import ATR_PERIOD
from .walk_forward import _segment, fold_starts, walk_forward


def _model_data(value):
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    if isinstance(value, Mapping):
        return {key: _model_data(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_model_data(item) for item in value]
    if isinstance(value, Decimal):
        return decimal_text(value)
    return value


def _bar_open_ms(bar: Mapping) -> int:
    if "open_ms" in bar:
        return int(bar["open_ms"])
    return int(bar["open_ts"].timestamp() * 1000)


def series_fingerprint_v2(series: Mapping[str, Sequence[Mapping]], *, interval: str) -> str:
    """Fingerprint the exact research-series inputs used by rotation artifacts."""
    rows = []
    for symbol, bars in series.items():
        for bar in bars:
            open_ms = _bar_open_ms(bar)
            funding = []
            for item in bar.get("funding", []) or []:
                funding.append([int(item[0]), decimal_text(item[1])])
            rows.append({
                "symbol": symbol,
                "open_ms": open_ms,
                "open": decimal_text(bar["open"]),
                "high": decimal_text(bar["high"]),
                "low": decimal_text(bar["low"]),
                "close": decimal_text(bar["close"]),
                "volume": decimal_text(bar["volume"]),
                "taker_buy_volume": (
                    decimal_text(bar["taker_buy_volume"])
                    if bar.get("taker_buy_volume") is not None else None
                ),
                "close_ms": int(bar["close_ms"]) if "close_ms" in bar else None,
                "funding_first_ms": (
                    int(bar["funding_first_ms"])
                    if bar.get("funding_first_ms") is not None else None
                ),
                "funding": funding,
            })
    payload = {
        "schema_version": 2,
        "artifact_type": "rotation_series_fingerprint",
        "timeframe": interval,
        "symbols": list(series),
        "rows": rows,
    }
    return sha256(canonical_json_bytes(payload)).hexdigest()


def _selection_counts(folds) -> list[dict]:
    tuples = [tuple(sorted(fold.params.items())) for fold in folds]
    counts = Counter(tuples)
    return [
        {"params": dict(values), "count": counts[values]}
        for values in sorted(counts, key=lambda item: (-counts[item], item))
    ]


def freeze_rotation_lab(
    series: Mapping[str, Sequence[Mapping]],
    *,
    rotation,
    search: WalkForwardRequest,
    costs: Mapping,
    interval: str = "1d",
    policy_version: str = "rotation-policy-v2",
    comparator: Mapping | None = None,
    input_fingerprints: Mapping | None = None,
) -> tuple[dict, BacktestResult]:
    """Freeze rotation parameters from a pre-holdout prefix.

    The artifact is deterministic for the same inputs/code path: it intentionally
    has no wall-clock field, so retrying the same freeze is byte-identical and can
    reuse the same ledger trial. The caller must pass only pre-holdout data.
    """
    result = walk_forward_rotation(
        series,
        rotation=rotation,
        search=search,
        interval=interval,
        funding_btc=costs.get("funding_btc"),
        **{key: value for key, value in costs.items() if key != "funding_btc"},
    )
    report = result.walk_forward
    fold_params = [tuple(sorted(fold.params.items())) for fold in report.folds]
    selections = Counter(fold_params)
    frozen_params = dict(max(reversed(fold_params), key=selections.__getitem__))
    length = len(next(iter(series.values())))
    starts = fold_starts(length, search.train_bars, search.test_bars)
    clock = series[next(iter(series))]
    first_test = starts[0] + search.train_bars
    fingerprint = series_fingerprint_v2(series, interval=interval)
    policy_payload = {
        "rotation": _model_data(rotation),
        "search": _model_data(search),
        "costs": _model_data({key: value for key, value in costs.items() if key != "funding_btc"}),
        "policy_version": policy_version,
        "comparator": _model_data(comparator) if comparator is not None else None,
    }
    artifact = finalize_artifact({
        "schema_version": 1,
        "artifact_type": "frozen_rotation_lab",
        "rotation": policy_payload["rotation"],
        "search": policy_payload["search"],
        "costs": policy_payload["costs"],
        "interval": interval,
        "policy_version": policy_version,
        "policy_sha256": sha256(canonical_json_bytes(policy_payload)).hexdigest(),
        "comparator": policy_payload["comparator"],
        "frozen_params": frozen_params,
        "selection_counts": _selection_counts(report.folds),
        "input_fingerprints": dict(input_fingerprints or {}),
        "prefix_sha256": fingerprint,
        "prefix_bars": length,
        "train_test_clock": {
            "train_bars": search.train_bars,
            "test_bars": search.test_bars,
            "fold_starts": starts,
            "first_test_index": first_test,
            "first_test_open_ms": _bar_open_ms(clock[first_test]),
            "last_open_ms": _bar_open_ms(clock[-1]),
        },
        "rebalance_anchor": {
            "rule": "fold_test_open",
            "phase": "reset_each_fold",
            "expression": "fold_start + train_bars",
        },
    })
    return artifact, result


def _utc_milliseconds(value) -> int:
    if isinstance(value, datetime):
        moment = value
    elif isinstance(value, date):
        moment = datetime.combine(value, time.min, tzinfo=timezone.utc)
    elif isinstance(value, str):
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    else:
        return int(value)
    if moment.tzinfo is None:
        raise ValueError("holdout bounds must include UTC timezone")
    return int(moment.timestamp() * 1000)


def _bound_index(clock: Sequence[Mapping], value, *, exclusive_end: bool) -> int:
    if isinstance(value, int) and abs(value) < 1_000_000_000_000:
        return value
    opens = [_bar_open_ms(bar) for bar in clock]
    return bisect_left(opens, _utc_milliseconds(value))


def _slice_series(series: Mapping[str, Sequence[Mapping]], end: int) -> dict[str, Sequence[Mapping]]:
    return {symbol: bars[:end] for symbol, bars in series.items()}


def _is_explicit_index(value) -> bool:
    return isinstance(value, int) and abs(value) < 1_000_000_000_000


def _exclusive_series_end_ms(clock: Sequence[Mapping]) -> int:
    last = clock[-1]
    if last.get("close_ms") is not None:
        return int(last["close_ms"]) + 1
    if len(clock) >= 2:
        return 2 * _bar_open_ms(last) - _bar_open_ms(clock[-2])
    return _bar_open_ms(last)


def _validate_holdout_boundaries(clock: Sequence[Mapping], start, end, start_index: int, end_index: int) -> None:
    if not _is_explicit_index(start):
        start_ms = _utc_milliseconds(start)
        if start_index >= len(clock) or _bar_open_ms(clock[start_index]) != start_ms:
            raise ValueError("invalid holdout bounds")
    if not _is_explicit_index(end):
        end_ms = _utc_milliseconds(end)
        if end_index < len(clock):
            if _bar_open_ms(clock[end_index]) != end_ms:
                raise ValueError("invalid holdout bounds")
        elif end_index == len(clock) and end_ms != _exclusive_series_end_ms(clock):
            raise ValueError("invalid holdout bounds")


def evaluate_rotation_holdout(
    series: Mapping[str, Sequence[Mapping]],
    *,
    frozen: Mapping,
    start,
    end,
) -> tuple[dict, BacktestResult]:
    """Evaluate exactly one frozen rotation tuple on a bounded holdout window."""
    errors = verify_artifact(frozen)
    if errors:
        raise ValueError(f"invalid frozen rotation artifact: {'; '.join(errors)}")
    symbols = list(series)
    if not symbols:
        raise ValueError("insufficient_data")
    clock = series[symbols[0]]
    start_index = _bound_index(clock, start, exclusive_end=False)
    end_index = _bound_index(clock, end, exclusive_end=True)
    end_index = min(len(clock), end_index)
    prefix_bars = int(frozen["prefix_bars"])
    if end_index <= start_index or start_index < prefix_bars:
        raise ValueError("invalid holdout bounds")
    _validate_holdout_boundaries(clock, start, end, start_index, end_index)
    prefix = _slice_series(series, prefix_bars)
    actual_prefix = series_fingerprint_v2(prefix, interval=frozen["interval"])
    if actual_prefix != frozen["prefix_sha256"]:
        raise ValueError("frozen rotation prefix hash mismatch")
    bounded = _slice_series(series, end_index)
    frozen_params = dict(frozen["frozen_params"])

    def params_at(_index):
        return frozen_params

    result = simulate_rotation(
        bounded,
        rotation=frozen["rotation"],
        start=start_index,
        anchor=start_index,
        params_at=params_at,
        interval=frozen["interval"],
        **frozen["costs"],
    )
    result_payload = result.model_dump(mode="json")
    artifact = finalize_artifact({
        "schema_version": 1,
        "artifact_type": "rotation_holdout_evaluation",
        "frozen_sha256": frozen["sha256"],
        "frozen_params": frozen_params,
        "prefix_sha256": actual_prefix,
        "start_index": start_index,
        "end_index": end_index,
        "start_open_ms": _bar_open_ms(clock[start_index]),
        "end_open_ms": _bar_open_ms(clock[end_index - 1]),
        "result_sha256": sha256(canonical_json_bytes(result_payload)).hexdigest(),
    })
    return artifact, result


def research_lab(
    bars: Sequence[Mapping],
    *,
    strategy: str,
    params: Mapping[str, int],
    search: WalkForwardRequest,
    interval: str,
    holdout_bars: int,
    cost_scenarios: Sequence[Mapping[str, Decimal | str | int]] | None = None,
    **simulation,
) -> BacktestResult:
    """Freeze the most frequent fold parameters, breaking ties by the latest tied fold.

    The result contains the walk-forward test curve and a report on the single
    holdout run. Custom cost scenarios supply `fee_rate` and `slippage_bps`.
    Each break-even is computed on the grid without interpolation, holding the
    other cost at its original value. Use the largest non-losing value, even
    when all values qualify, or None when none qualify or the slice is absent.
    """
    if holdout_bars <= 0:
        raise ValueError("insufficient_data")
    if cost_scenarios is not None and len(cost_scenarios) > 20:
        raise ValueError("too_many_cost_scenarios")

    training_and_test = bars[:-holdout_bars]
    result = walk_forward(
        training_and_test, strategy=strategy, params=params, search=search, interval=interval, **simulation,
    )
    report = result.walk_forward
    fold_params = [tuple(sorted(fold.params.items())) for fold in report.folds]
    selections = Counter(fold_params)
    frozen_params = dict(max(reversed(fold_params), key=selections.__getitem__))
    frozen_data_sha256 = sha256(canonical_csv_bytes(training_and_test)).hexdigest()
    frozen_at = datetime.now(timezone.utc).isoformat()

    warmup = min(ATR_PERIOD, len(bars) - holdout_bars)
    holdout = simulate_coin(
        bars[len(bars) - holdout_bars - warmup:], strategy=strategy, params=frozen_params,
        start=warmup, **simulation,
    )
    bars_per_year = BARS_PER_YEAR[interval]
    grid = (
        product(("0.0005", "0.001", "0.002"), (0, 5, 10)) if cost_scenarios is None
        else ((scenario["fee_rate"], scenario["slippage_bps"]) for scenario in cost_scenarios)
    )
    base_fee = Decimal(simulation["fee_rate"])
    base_slippage = Decimal(simulation.get("slippage_bps", 0))
    scenarios = []
    with localcontext(ACCOUNTING):
        holdout_segment = _segment(
            [Decimal(point.equity) for point in holdout.equity_curve], len(holdout.fills), bars_per_year,
        )
        for fee_rate, slippage_bps in grid:
            fee, slippage = Decimal(fee_rate), Decimal(slippage_bps)
            scenario = simulate_coin(
                training_and_test, strategy=strategy, params=frozen_params,
                **{**simulation, "fee_rate": fee, "slippage_bps": slippage},
            )
            segment = _segment(
                [Decimal(point.equity) for point in scenario.equity_curve], len(scenario.fills), bars_per_year,
            )
            scenarios.append(ResearchLabCostScenario(
                **segment.model_dump(), fee_rate=format(fee, "f"), slippage_bps=format(slippage, "f"),
            ))

    break_even_fee = max((
        Decimal(row.fee_rate) for row in scenarios
        if Decimal(row.slippage_bps) == base_slippage and Decimal(row.return_pct) >= 0
    ), default=None)
    break_even_slippage = max((
        Decimal(row.slippage_bps) for row in scenarios
        if Decimal(row.fee_rate) == base_fee and Decimal(row.return_pct) >= 0
    ), default=None)
    return result.model_copy(update={"research_lab": ResearchLabReport(
        walk_forward=report,
        holdout=ResearchLabHoldout(
            **holdout_segment.model_dump(), bars=holdout.summary.bars,
            start_time=holdout.equity_curve[0].time, end_time=holdout.equity_curve[-1].time,
        ),
        frozen_params=frozen_params,
        frozen_data_sha256=frozen_data_sha256,
        frozen_at=frozen_at,
        cost_scenarios=scenarios,
        break_even_fee_rate=format(break_even_fee, "f") if break_even_fee is not None else None,
        break_even_slippage_bps=format(break_even_slippage, "f") if break_even_slippage is not None else None,
    )})
