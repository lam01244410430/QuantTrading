"""Cross-sectional long-only rotation on aligned public candles (ADR 023)."""
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_DOWN, ROUND_HALF_EVEN, localcontext
from hashlib import sha256
import math

import numpy as np

from quanttrading import metrics as pure
from quanttrading.engine import ACCOUNTING
from quanttrading.execution import FeeModel, SlippageModel, bar_fill, totals

from . import allocation as allocator, composite as composite_engine, portfolio_risk
from .coin_backtest import _DISCLAIMER, _QUANTITY_QUANTUM, _text, _timestamp, canonical_csv_bytes
from .features import compute
from .metrics import BARS_PER_YEAR, compute_metrics
from .portfolio import align, correlations
from .robustness import trade_returns
from .schemas import (
    INTERVAL_SECONDS, ROTATION_POLICY_MAX_SYMBOL_WEIGHT, ROTATION_POLICY_MAX_TOTAL_WEIGHT,
    BacktestResult, BacktestSummary, CompositeFoldReport, EquityPoint, PortfolioReport, PortfolioSymbol,
    RotationReport, RotationRequest, RotationRiskIntent, SimulatedFill, WalkForwardFold, WalkForwardReport,
    WalkForwardRequest, rotation_parameter_grid,
)
from .sizing import ATR_PERIOD, atr_share
from .walk_forward import _efficiency, _segment, _text as _walk_forward_text, fold_starts

_REPORT_QUANTUM = Decimal("0.0001")
_SIGNED_FEATURES = {"momentum", "vol_adj_momentum", "ma_gap"}

# Policy v2 offline breadth/cap enforcement (plan v3 §7.2.9, draft
# step-1b §5). These are research-policy constants, not strategy logic:
# breadth >= 8 symbols with finite components at the anchor and every
# rebalance, 45% of equity per symbol, 90% total long, 50% turnover per
# (rotation) rebalance. They only bite when RotationRequest
# .enforce_policy_caps is set; the default engine behaviour is unchanged.
_MIN_POLICY_BREADTH = 8
_MAX_POLICY_WEIGHT = ROTATION_POLICY_MAX_SYMBOL_WEIGHT
_MAX_POLICY_TOTAL_WEIGHT = ROTATION_POLICY_MAX_TOTAL_WEIGHT
_MAX_POLICY_TURNOVER = Decimal("0.50")
# A residual post-fill excess at or below this notional is rounding dust
# (quantity quantum), not a breach.
_POLICY_BREACH_DUST = Decimal("0.01")
_HISTORICAL_STRESS_DATES = ("2021-05-19", "2022-06-13", "2022-11-09")


@dataclass
class _Prepared:
    symbols: list[str]
    series: dict[str, Sequence[Mapping]]
    closes: dict[str, list[Decimal]]
    features: dict[tuple[str, int], list[float | None]]
    component_values: dict[tuple[str, int], dict[str, list[float | None]]]
    composite_zscores: list[dict[str, list[float | None]]]
    composite_scores: dict[str, list[float | None]]
    atr_shares: dict[str, list[Decimal | None]]
    regime_smas: list[Decimal | None]
    # Per-bar BTC funding buckets [(calc_time_ms, rate)] aligned with the
    # series; None when no funding data was supplied (hedge requires it).
    funding: list[list[tuple[int, Decimal]]] | None


@dataclass
class _Simulation:
    curve: list[EquityPoint]
    equities: list[Decimal]
    fills: list[SimulatedFill]
    fill_count: int
    total_fees: Decimal
    max_drawdown: Decimal
    max_peak_time: int | None
    max_trough_time: int | None
    net: dict[str, Decimal]
    positions: dict[str, Decimal]
    weight_sums: dict[str, Decimal]
    rebalances: int
    cash_rebalances: int
    held_rebalances: dict[str, int]
    last_selection: list[str]
    selected_count: int
    hedge_fills: int
    hedge_realized_pnl: Decimal
    hedge_funding_pnl: Decimal
    hedge_max_adverse_excursion_pct: Decimal
    hedge_bars_open: int
    # Policy v2 offline breadth/cap diagnostics (plan v3 §7.2.9); only
    # populated when enforce_policy_caps is set, defaults keep older
    # construction sites working.
    policy_caps_enforced: bool = False
    breadth_skipped_rebalances: int = 0
    breadth_skip_reasons: list[str] | None = None
    cap_breach_rebalances: int = 0
    turnover_breach_rebalances: int = 0
    breach_rebalances: int = 0
    max_pre_fill_drift: Decimal | None = None
    post_fill_reconciliation_sells: int = 0
    gate_eligible: bool | None = None
    policy_notes: list[str] | None = None
    allocation_solver_failures: int = 0
    allocation_fallback_rebalances: int = 0
    # Item 1 evidence: solver-block entries (solve-rate denominator) and
    # detailed-simulation spot risk intents; None intents = not recorded.
    allocation_eligible_rebalances: int = 0
    risk_intents: list[RotationRiskIntent] | None = None
    risk_halt_latched: bool = False
    # (equity-curve time, amount) of every hedge funding print, for per-fold cost reports.
    funding_events: list[tuple[int, Decimal]] | None = None


def _rounded(value: Decimal) -> str:
    return format(value.quantize(_REPORT_QUANTUM, rounding=ROUND_HALF_EVEN), "f")


def _weight_text(weight: float | Decimal) -> str:
    """Capital-fraction weight as plain decimal text (never exponent form)."""
    return format(Decimal(str(weight)).normalize(), "f")


def allocation_solve_rate(report: RotationReport) -> dict:
    """Offline solve-rate evidence from a rotation report (item 1).

    The denominator is the recorded count of rebalances that entered the
    solver block. Missing or inconsistent counts are missing evidence,
    an empty sample can never pass, and the 99% threshold is compared in
    integers so no float rounding decides the gate.
    """
    eligible = report.allocation_eligible_rebalances
    failures = report.allocation_solver_failures
    evidence = {"eligible": eligible, "failures": failures, "successes": None, "rate": None}
    if eligible is None or failures is None or eligible < 0 or failures < 0 or failures > eligible:
        return evidence | {"status": "missing_evidence"}
    if eligible == 0:
        return evidence | {"status": "no_eligible_rebalances", "successes": 0}
    successes = eligible - failures
    return evidence | {
        "status": "pass" if 100 * successes >= 99 * eligible else "fail",
        "successes": successes,
        "rate": _text(Decimal(successes) / Decimal(eligible)),
    }


def _rotation_request(rotation: RotationRequest | Mapping) -> RotationRequest:
    return rotation if isinstance(rotation, RotationRequest) else RotationRequest.model_validate(rotation)


def _prepare(
    series: Mapping[str, Sequence[Mapping]],
    rotation: RotationRequest,
    periods: set[int],
    funding_btc: Sequence[Sequence[tuple[int, str | Decimal]]] | None = None,
) -> _Prepared:
    symbols = list(rotation.symbols)
    if set(series) != set(symbols):
        raise ValueError("rotation series must match the request symbols")
    ordered = {symbol: series[symbol] for symbol in symbols}
    lengths = {len(bars) for bars in ordered.values()}
    if len(lengths) != 1 or not lengths or next(iter(lengths)) < 2:
        raise ValueError("insufficient_data")
    length = next(iter(lengths))
    clock = ordered[symbols[0]]
    if any(
        bars[index]["open_ts"] != clock[index]["open_ts"]
        for bars in ordered.values()
        for index in range(length)
    ):
        raise ValueError("rotation series must be aligned")

    closes = {
        symbol: [Decimal(bar["close"]) for bar in bars]
        for symbol, bars in ordered.items()
    }
    component_values = {}
    composite_zscores = []
    composite_scores = {}
    if rotation.feature == "composite":
        components = rotation.composite.components
        component_values = composite_engine.component_features(ordered, components)
        composite_zscores = composite_engine.cross_section_component_zscores(
            component_values, components, symbols, length,
        )
        composite_scores = composite_engine.cross_section_scores(
            composite_zscores,
            components,
            composite_engine.equal_weights(components),
            symbols,
            length,
        )
        features = {}
    else:
        features = {
            (symbol, period): compute(rotation.feature, period, bars)
            for symbol, bars in ordered.items()
            for period in periods
        }
    atr_shares = {
        symbol: [
            atr_share(bars[max(0, index - ATR_PERIOD):index + 1])
            for index in range(length)
        ]
        for symbol, bars in ordered.items()
    } if rotation.weighting == "inverse_volatility" else {}

    regime_smas: list[Decimal | None] = [None] * length
    if rotation.regime_sma is not None:
        btc = closes["BTCUSDT"]
        running = Decimal("0")
        for index, close in enumerate(btc):
            running += close
            if index >= rotation.regime_sma:
                running -= btc[index - rotation.regime_sma]
            if index >= rotation.regime_sma - 1:
                regime_smas[index] = running / rotation.regime_sma
    funding: list[list[tuple[int, Decimal]]] | None = None
    if funding_btc is not None:
        if len(funding_btc) != length:
            raise ValueError("funding series must match the rotation series length")
        funding = [
            [(int(timestamp), Decimal(rate)) for timestamp, rate in bucket]
            for bucket in funding_btc
        ]
    return _Prepared(
        symbols, ordered, closes, features, component_values, composite_zscores,
        composite_scores, atr_shares, regime_smas, funding,
    )


def _symbol_complete(
    prepared: _Prepared,
    rotation: RotationRequest,
    period: int | None,
    symbol: str,
    index: int,
) -> bool:
    """True when `symbol` has finite inputs at `index` (policy v2 breadth)."""
    if rotation.feature == "composite":
        for component in rotation.composite.components:
            value = prepared.component_values[(component.feature, component.period)][symbol][index]
            if value is None or not math.isfinite(value):
                return False
    else:
        value = prepared.features[symbol, period][index]
        if value is None or not math.isfinite(value):
            return False
    if rotation.weighting == "inverse_volatility":
        share = prepared.atr_shares[symbol][index]
        if share is None or not share.is_finite():
            return False
    return True


def _breadth_count(
    prepared: _Prepared,
    rotation: RotationRequest,
    period: int | None,
    index: int,
) -> int:
    """Symbols with finite inputs at `index` (policy v2 breadth, plan v3 §7.2.9)."""
    return sum(
        _symbol_complete(prepared, rotation, period, symbol, index)
        for symbol in prepared.symbols
    )


def _regime_bearish(prepared: _Prepared, rotation: RotationRequest, index: int) -> bool:
    """True when the BTC SMA regime gate is bearish at `index`."""
    if rotation.regime_sma is None:
        return False
    average = prepared.regime_smas[index]
    return average is not None and prepared.closes["BTCUSDT"][index] < average


def _iso_date(open_ts) -> str:
    return datetime.fromtimestamp(_timestamp(open_ts), timezone.utc).strftime("%Y-%m-%d")


def _next_open_marks(
    prepared: _Prepared, index: int, *, finite_first: bool = False,
) -> dict[str, Decimal | None]:
    """Next-open marks O[t+1] for the post-fill reconciliation (draft step-1b §5).

    A mark is None when the next open is missing or not a positive finite
    price; policy v2 forbids increasing exposure on such a symbol.
    """
    marks: dict[str, Decimal | None] = {}
    for symbol in prepared.symbols:
        try:
            price = Decimal(prepared.series[symbol][index + 1]["open"])
        except (IndexError, InvalidOperation, KeyError, TypeError, ValueError):
            price = None
        if finite_first and price is not None and not price.is_finite():
            price = None
        marks[symbol] = price if price is not None and price > 0 and price.is_finite() else None
    return marks


def _close_returns(
    prepared: _Prepared, index: int, count: int, interval_seconds: int,
) -> np.ndarray | None:
    """Use a contiguous, aligned window ending at the decision close."""
    if index < count:
        return None
    start = index - count
    clock = prepared.series[prepared.symbols[0]]
    times = [_timestamp(bar["open_ts"]) for bar in clock[start:index + 1]]
    if any(after - before != interval_seconds for before, after in zip(times, times[1:])):
        return None
    columns = []
    for symbol in prepared.symbols:
        closes = prepared.closes[symbol][start:index + 1]
        if any(not close.is_finite() or close <= 0 for close in closes):
            return None
        columns.append([float(after / before - 1) for before, after in zip(closes, closes[1:])])
    return np.column_stack(columns)


def _first_anchor(prepared: _Prepared, rotation: RotationRequest, period: int | None) -> int | None:
    for index in range(len(prepared.closes[prepared.symbols[0]])):
        if rotation.regime_sma is not None and prepared.regime_smas[index] is None:
            continue
        # Policy v2 (plan v3 §7.2.9): the anchor is the first bar with
        # breadth >= 8, not the first bar where every symbol is defined.
        if rotation.enforce_policy_caps:
            if _breadth_count(prepared, rotation, period, index) >= _MIN_POLICY_BREADTH:
                return index
            continue
        if rotation.feature == "composite":
            if any(
                prepared.component_values[(component.feature, component.period)][symbol][index] is None
                for component in rotation.composite.components
                for symbol in prepared.symbols
            ):
                continue
        elif any(prepared.features[symbol, period][index] is None for symbol in prepared.symbols):
            continue
        if rotation.weighting == "inverse_volatility" and any(
            prepared.atr_shares[symbol][index] is None for symbol in prepared.symbols
        ):
            continue
        return index
    return None


def rotation_anchor(series, rotation: RotationRequest | Mapping) -> int | None:
    """Return the first bar where all inputs needed by a plain rotation are defined."""
    rotation = _rotation_request(rotation)
    periods = {rotation.period} if rotation.period is not None else set()
    prepared = _prepare(series, rotation, periods)
    return _first_anchor(prepared, rotation, rotation.period)


def _aligned_close_returns(aligned, symbols, count: int) -> np.ndarray | None:
    if any(len(aligned.get(symbol, ())) < count + 1 for symbol in symbols):
        return None
    columns = []
    for symbol in symbols:
        bars = aligned[symbol][-count - 1:]
        columns.append([float(bar["close"]) for bar in bars])
    return np.array([
        [column[index + 1] / column[index] - 1 for column in columns]
        for index in range(count)
    ])


def _cap_policy_targets(weights: Mapping[str, Decimal]) -> dict[str, Decimal]:
    capped = {
        symbol: min(Decimal(weight), _MAX_POLICY_WEIGHT)
        for symbol, weight in weights.items()
        if weight > 0
    }
    total = sum(capped.values(), Decimal("0"))
    if total > _MAX_POLICY_TOTAL_WEIGHT:
        scale = _MAX_POLICY_TOTAL_WEIGHT / total
        capped = {symbol: weight * scale for symbol, weight in capped.items()}
    return capped


def rotation_selection(
    spec, params, series_by_symbol, latest_open_ts, interval,
    previous_weights: Mapping[str, float] | None = None,
    allocation_diagnostics: dict | None = None,
):
    """Rank the latest aligned bars and report which symbols can be rebalanced.

    The third value names why the target is empty: "insufficient_data" when
    no symbol has enough aligned history, "btc_regime" when the regime gate
    emptied the target, "no_eligible_targets" when no usable symbol passed
    selection, and None when the target is non-empty.
    """
    period = params["period"]
    feature_bars = period if spec.feature in ("ma_gap", "range_position") else period + 1
    minimum = max(feature_bars, spec.regime_sma or 0)
    if spec.weighting == "inverse_volatility":
        minimum = max(minimum, ATR_PERIOD + 1)
    eligible = {}
    bearish = False
    for symbol in spec.symbols:
        bars = [bar for bar in series_by_symbol.get(symbol, ()) if bar["open_ts"] <= latest_open_ts]
        if not bars or bars[-1]["open_ts"] != latest_open_ts:
            continue
        start = len(bars) - 1
        while start > 0 and bars[start]["open_ts"] - bars[start - 1]["open_ts"] == interval:
            start -= 1
        if symbol == "BTCUSDT" and spec.regime_sma is not None and len(bars) - start >= spec.regime_sma:
            closes = [Decimal(bar["close"]) for bar in bars[-spec.regime_sma:]]
            bearish = closes[-1] < sum(closes) / spec.regime_sma
        if len(bars) - start >= minimum:
            eligible[symbol] = bars[start:]
    if not eligible:
        return {}, set(), "insufficient_data"

    aligned = align(eligible)
    usable, candidates, shares = set(), [], {}
    for symbol, bars in aligned.items():
        value = compute(spec.feature, period, bars)[-1]
        if value is None:
            continue
        if spec.weighting == "inverse_volatility":
            share = atr_share(bars)
            if share is None or share <= 0:
                continue
            shares[symbol] = share
        usable.add(symbol)
        if _passes_absolute_filter(spec, value):
            candidates.append((symbol, value))

    if bearish:
        return {}, usable, "btc_regime"
    previous = {
        symbol: float((previous_weights or {}).get(symbol, 0.0))
        for symbol in spec.symbols
    }

    def previous_targets():
        return {
            symbol: Decimal(str(weight))
            for symbol, weight in previous.items()
            if weight > 0
        }

    if spec.enforce_policy_caps and len(usable) < _MIN_POLICY_BREADTH:
        return previous_targets(), usable, "breadth_skip"
    if not candidates:
        return {}, usable, "no_eligible_targets"
    if spec.allocation == "mean_variance":
        scores = {
            symbol: float(value)
            for symbol, value in candidates
            if math.isfinite(float(value))
        }
        returns = _aligned_close_returns(aligned, list(spec.symbols), allocator.LOOKBACK)
        if returns is None:
            if allocation_diagnostics is not None:
                allocation_diagnostics.update({
                    "solver_status": "fallback:missing_close_history",
                    "solver_attempted": False,
                    "solver_success": False,
                    "fallback": True,
                    "mandatory_exit": False,
                    "solver_message": "missing contiguous close history",
                })
            return previous_targets(), usable, "missing_close_history"
        weights_float, diagnostics = allocator.allocate_mean_variance(
            scores, returns, list(spec.symbols), previous,
            risk_aversion=params.get("risk_aversion", spec.risk_aversion),
            top_k=params["top_k"],
        )
        if allocation_diagnostics is not None:
            allocation_diagnostics.update(diagnostics)
        return {
            symbol: Decimal(str(weight))
            for symbol, weight in weights_float.items()
            if weight > 0
        }, usable, None
    with localcontext(ACCOUNTING):
        _, weights = _rank(spec, params["top_k"], candidates, shares)
    if spec.enforce_policy_caps:
        weights = _cap_policy_targets(weights)
    return weights, usable, None if weights else "no_eligible_targets"


def _passes_absolute_filter(rotation, value):
    return not rotation.absolute_filter or (value > 0 if rotation.direction == "high" else value < 0)


def _rank(rotation, top_k, candidates, shares):
    candidates.sort(key=lambda item: item[1], reverse=rotation.direction == "high")
    selected = [symbol for symbol, _ in candidates[:top_k]]
    if rotation.weighting == "equal":
        weights = {symbol: Decimal("1") / top_k for symbol in selected}
    elif selected:
        inverse = {symbol: Decimal("1") / shares[symbol] for symbol in selected}
        total = sum(inverse.values(), Decimal("0"))
        share = Decimal(len(selected)) / top_k
        weights = {symbol: share * value / total for symbol, value in inverse.items()}
    else:
        weights = {}
    return selected, weights


def _select(
    prepared: _Prepared,
    rotation: RotationRequest,
    params: Mapping[str, int],
    index: int,
    composite_weights: Sequence[float] | None = None,
    *,
    regime_bypass: bool = False,
) -> tuple[list[str], dict[str, Decimal], dict[str, float]]:
    # Round-5 overlay (I3): when a hedge is open and hedge_allow_longs is
    # set, longs may be selected in a bad regime (hedged by the short). The
    # absolute filter and momentum ranking still apply; only the regime gate
    # is bypassed, and only while a hedge position is actually open.
    if rotation.regime_sma is not None and not regime_bypass:
        average = prepared.regime_smas[index]
        if average is None or prepared.closes["BTCUSDT"][index] < average:
            return [], {}, {}
    atrs = prepared.atr_shares
    if rotation.feature == "composite":
        components = rotation.composite.components
        weights = composite_weights or composite_engine.equal_weights(components)
        if math.fsum(weights) <= 0:
            return [], {}, {}
        equal = composite_engine.equal_weights(components)
        candidates = []
        for symbol in prepared.symbols:
            if rotation.weighting == "inverse_volatility":
                share = atrs[symbol][index]
                if share is None or share <= 0:
                    continue
            value = (
                prepared.composite_scores[symbol][index]
                if list(weights) == equal
                else composite_engine.cross_section_score_at(
                    prepared.composite_zscores, components, weights, symbol, index,
                )
            )
            if value is not None:
                candidates.append((symbol, value))
    else:
        values = prepared.features
        atrs = prepared.atr_shares
        candidates = []
        for symbol in prepared.symbols:
            value = values[symbol, params["period"]][index]
            if value is None:
                continue
            if rotation.weighting == "inverse_volatility":
                share = atrs[symbol][index]
                if share is None or share <= 0:
                    continue
            if _passes_absolute_filter(rotation, value):
                candidates.append((symbol, value))
    shares = {symbol: atrs[symbol][index] for symbol, _ in candidates} if atrs else {}
    scores = {}
    if rotation.allocation == "mean_variance":
        candidates = sorted(
            ((symbol, value) for symbol, value in candidates if math.isfinite(value)),
            key=lambda candidate: candidate[0],
        )
        scores = dict(candidates)
    selected, weights = _rank(rotation, params["top_k"], candidates, shares)
    return selected, weights, scores


def _simulate_core(
    prepared: _Prepared,
    rotation: RotationRequest,
    *,
    allocation_pct: Decimal,
    fee_rate: Decimal,
    starting_capital: Decimal,
    slippage_bps: Decimal,
    interval: str,
    start: int,
    end: int,
    anchor: int | Callable[[int], int],
    params_at: Callable[[int], Mapping[str, int]] | None,
    detailed: bool,
    composite_weights_at: Callable[[int], Sequence[float] | None] | None = None,
    fold_at: Callable[[int], int] | None = None,
) -> _Simulation:
    symbols = prepared.symbols
    clock = prepared.series[symbols[0]]
    if end - start < 2 or start < 0 or end > len(clock):
        raise ValueError("insufficient_data")

    with localcontext(ACCOUNTING):
        capital = Decimal(starting_capital)
        allocation = Decimal(allocation_pct) / Decimal("100")
        fee_rate = Decimal(fee_rate)
        slippage_bps = Decimal(slippage_bps)
        slippage = SlippageModel("fixed_bps", slippage_bps) if slippage_bps else SlippageModel()
        fees = FeeModel(fee_rate, fee_rate)
        positions = {symbol: Decimal("0") for symbol in symbols}
        cash = capital
        total_fees = Decimal("0")
        curve: list[EquityPoint] = []
        equities: list[Decimal] = []
        fills: list[SimulatedFill] = []
        fill_count = 0
        peak = capital
        peak_time = _timestamp(clock[start]["open_ts"])
        max_drawdown = Decimal("0")
        max_peak_time = max_trough_time = None
        net = {symbol: Decimal("0") for symbol in symbols}
        weight_sums = {symbol: Decimal("0") for symbol in symbols}
        rebalances = cash_rebalances = selected_count = 0
        held_rebalances = {symbol: 0 for symbol in symbols}
        last_selection: list[str] = []
        # Policy v2 offline breadth/cap diagnostics (plan v3 §7.2.9); only
        # populated when rotation.enforce_policy_caps is set.
        policy = bool(rotation.enforce_policy_caps)
        skipped_rebalances = 0
        skip_reasons: list[str] = []
        policy_notes: list[str] = []
        cap_breaches = turnover_breaches = breach_rebalances = 0
        max_pre_fill_drift: Decimal | None = None
        reconciliation_sells = 0
        gate_eligible: bool | None = True if policy else None
        mean_variance = rotation.allocation == "mean_variance"
        risk_gate = rotation.risk_gate if mean_variance else None
        risk_state = portfolio_risk.RiskState(float(capital)) if risk_gate else None
        interval_seconds = INTERVAL_SECONDS[interval] if mean_variance else 0
        allocation_solver_failures = allocation_fallback_rebalances = 0
        allocation_eligible_rebalances = 0
        # Item 1 intent evidence: detailed mean-variance simulations only,
        # at most one row per decision bar, spot allocator/gate scope.
        record_intents = detailed and mean_variance
        risk_intents: list[RotationRiskIntent] = []
        intent_state: dict = {"pending": None, "fill_start": 0}

        def start_intent(
            index: int,
            pre_weights: Mapping[str, float],
            proposed_weights: Mapping[str, Decimal] | None,
            reason: str | None,
        ) -> None:
            if not record_intents or intent_state["pending"] is not None:
                return
            proposed = (
                None if proposed_weights is None
                else {symbol: _weight_text(proposed_weights.get(symbol, Decimal("0"))) for symbol in symbols}
            )
            increases = [
                symbol for symbol in symbols
                if proposed is not None
                and Decimal(proposed[symbol]) > Decimal(str(pre_weights.get(symbol, 0.0))) + Decimal("1e-12")
            ]
            intent_state["pending"] = {
                "decision_bar_open_ts": _timestamp(clock[index]["open_ts"]),
                "fold_index": fold_at(index) if fold_at is not None else None,
                "halted_before": bool(risk_state and risk_state.halted),
                "reduce_only_before": bool(risk_state and risk_state.reduce_only),
                "pre_weights": {
                    symbol: _weight_text(pre_weights.get(symbol, 0.0)) for symbol in symbols
                },
                "proposed_weights": proposed,
                "increase_symbols": increases,
                "reason": reason,
            }

        def add_intent_reason(reason: str | None) -> None:
            pending = intent_state["pending"]
            if pending is None or not reason:
                return
            reasons = pending["reason"].split("+") if pending["reason"] else []
            if reason not in reasons:
                pending["reason"] = "+".join([*reasons, reason])

        def finish_intent() -> None:
            pending = intent_state["pending"]
            if pending is None:
                return
            intent_state["pending"] = None
            bought = {
                fill.symbol for fill in fills[intent_state["fill_start"]:]
                if fill.side == "BUY" and fill.kind in ("signal", "rebalance")
            }
            risk_intents.append(RotationRiskIntent(
                **pending,
                executed_increase_symbols=[
                    symbol for symbol in pending["increase_symbols"] if symbol in bought
                ],
            ))
        stress_indices = {}
        if risk_gate and interval == "1d":
            for bar_index, bar in enumerate(clock[:end]):
                date = _iso_date(bar["open_ts"])
                if date in _HISTORICAL_STRESS_DATES:
                    stress_indices.setdefault(date, bar_index)
        firsts = {symbol: prepared.closes[symbol][start] for symbol in symbols}
        # Hedge overlay (design/short-hedge §6): one short BTCUSDT perpetual,
        # 1x isolated, its own ledger — never mixed into the long ledger.
        hedge = rotation.hedge if rotation.hedge is not None else None
        hedge_enabled = bool(hedge and hedge.enabled)
        if hedge_enabled and prepared.funding is None:
            raise ValueError("hedge requires funding data")
        futures_fees = (
            FeeModel(hedge.futures_fee_rate, hedge.futures_fee_rate)
            if hedge_enabled else None
        )
        hedge_qty = Decimal("0")
        hedge_entry = Decimal("0")
        hedge_notional = Decimal("0")
        hedge_realized = Decimal("0")
        hedge_funding = Decimal("0")
        funding_events: list[tuple[int, Decimal]] = []
        hedge_fill_count = 0
        hedge_mae = Decimal("0")
        hedge_bars_open = 0
        # Round 5: lowest BTC close since the current short opened (the
        # trailing-stop reference) and whether its one-shot partial close
        # already fired for this position.
        hedge_trough = Decimal("0")
        hedge_partial_done = False

        def hedge_unrealized(index: int) -> Decimal:
            if hedge_qty <= 0:
                return Decimal("0")
            return hedge_qty * (hedge_entry - prepared.closes["BTCUSDT"][index])

        def bearish_streak(index: int) -> int:
            count = 0
            for position in range(index, -1, -1):
                average = prepared.regime_smas[position]
                if average is None or prepared.closes["BTCUSDT"][position] >= average:
                    break
                count += 1
            return count

        def invested(index: int) -> Decimal:
            return sum(
                (positions[symbol] * prepared.closes[symbol][index] for symbol in symbols),
                Decimal("0"),
            )

        def record_equity(index: int) -> None:
            nonlocal peak, peak_time, max_drawdown, max_peak_time, max_trough_time
            held = invested(index)
            equity = cash + held + hedge_unrealized(index)
            rounded_equity = Decimal(_text(equity))
            time = _timestamp(clock[index]["open_ts"])
            if equity > peak:
                peak = equity
                peak_time = time
            drawdown = peak - equity
            if drawdown > max_drawdown:
                max_drawdown = drawdown
                max_peak_time = peak_time
                max_trough_time = time
            equities.append(rounded_equity)
            if detailed:
                close = sum(
                    (prepared.closes[symbol][index] / firsts[symbol] for symbol in symbols),
                    Decimal("0"),
                ) / len(symbols)
                units = held / close
                curve.append(EquityPoint(
                    time=time,
                    cash=_text(cash),
                    position_units=_text(units),
                    close=_text(close),
                    equity=_text(equity),
                    peak=_text(peak),
                    drawdown=_text(drawdown),
                ))
                if equity > 0:
                    for symbol in symbols:
                        weight_sums[symbol] += (
                            positions[symbol] * prepared.closes[symbol][index] / equity
                        )

        def fill_price(symbol: str, side: str, index: int) -> Decimal:
            price = Decimal(prepared.series[symbol][index + 1]["open"])
            if price <= 0:
                raise ValueError("invalid candle price")
            return slippage.price(side, price)

        def quantity_for(budget: Decimal, price: Decimal) -> Decimal:
            return (
                budget / (Decimal("1") + fee_rate) / price
            ).quantize(_QUANTITY_QUANTUM, rounding=ROUND_DOWN)

        def trade(symbol: str, side: str, quantity: Decimal, price: Decimal, index: int) -> Decimal:
            nonlocal cash, total_fees, fill_count
            previous = positions[symbol]
            _, notional, fee = totals(bar_fill(side, quantity, price), fees)
            if side == "BUY":
                cash -= notional + fee
                positions[symbol] += quantity
                if detailed:
                    net[symbol] -= notional + fee
                kind = "signal" if previous == 0 else "rebalance"
            else:
                cash += notional - fee
                positions[symbol] = max(Decimal("0"), previous - quantity)
                if detailed:
                    net[symbol] += notional - fee
                kind = "signal" if quantity >= previous else "rebalance"
            total_fees += fee
            fill_count += 1
            if detailed:
                fills.append(SimulatedFill(
                    id=fill_count,
                    signal_time=_timestamp(clock[index]["open_ts"]),
                    fill_time=_timestamp(clock[index + 1]["open_ts"]),
                    side=side,
                    units=_text(quantity),
                    price=_text(price),
                    notional=_text(notional),
                    fee=_text(fee),
                    cash_after=_text(cash),
                    symbol=symbol,
                    kind=kind,
                ))
            return notional

        def safe_fill_price(symbol: str, side: str, index: int) -> Decimal | None:
            """fill_price, or None when the next-open mark is unusable.

            Policy v2 (plan v3 §7.2.9): a missing mark forbids increasing
            exposure and leaves the position held for this bar instead of
            aborting the run. Only used on the policy path.
            """
            try:
                price = fill_price(symbol, side, index)
            except ValueError:
                return None
            except (InvalidOperation, KeyError, TypeError):
                if mean_variance:
                    return None
                raise
            return price if price.is_finite() and price > 0 else None

        def policy_values(marks: Mapping[str, Decimal | None]) -> dict[str, Decimal]:
            """Position values at next-open marks (symbols without a mark excluded)."""
            return {
                symbol: positions[symbol] * marks[symbol]
                for symbol in symbols
                if positions[symbol] > 0 and marks[symbol] is not None
            }

        def policy_equity(marks: Mapping[str, Decimal | None]) -> Decimal:
            """Cash plus positions at next-open marks (policy v2 equity)."""
            return cash + sum(policy_values(marks).values(), Decimal("0"))

        def stress_scenarios(index: int) -> dict[str, np.ndarray]:
            scenarios = {}
            omitted = []
            for date in _HISTORICAL_STRESS_DATES:
                event = stress_indices.get(date)
                vector = (
                    _close_returns(prepared, event, 1, interval_seconds)
                    if event is not None and event <= index else None
                )
                if vector is None:
                    omitted.append(date)
                else:
                    scenarios[date] = vector[0]
            if omitted:
                policy_notes.append(f"{_iso_date(clock[index]['open_ts'])}: stress events omitted: {', '.join(omitted)}")
            return scenarios

        def forecast_decision(
            weights: Mapping[str, float], history: np.ndarray | None,
            scenarios: Mapping[str, np.ndarray], cvar_limit: float | None = None,
        ) -> dict:
            # The CVaR95 limit is a per-fold grid value (cvar_limit_pct): the
            # OOS run switches it when the fold changes, like risk_aversion.
            snapshot = (
                {"valid": False, "reason": "missing_close_history"} if history is None
                else portfolio_risk.risk_snapshot(weights, history, symbols, stress_scenarios=scenarios)
            )
            return portfolio_risk.risk_decision(
                snapshot, var_limit=risk_gate.var_limit,
                cvar_limit=risk_gate.cvar_limit if cvar_limit is None else cvar_limit,
                stress_limit=risk_gate.stress_limit,
            )

        def reconcile_caps(
            marks: Mapping[str, Decimal | None],
            index: int,
            fill_at: Callable[[str, str, int], Decimal | None],
        ) -> bool:
            """SELL down positions over the policy caps at next-open marks.

            Policy v2 post-fill reconciliation (plan v3 §7.2.9): the 45%
            per-symbol cap first, then the 90% total (largest position
            first). Runs before BUYs and again as the post-fill check.
            Returns True when a position was over a cap (whether or not the
            SELL-down fully cleared it).
            """
            nonlocal rebalance_sell_notional, reconciliation_sells
            found = False
            equity_now = policy_equity(marks)
            if equity_now <= 0:
                return found
            for symbol in symbols:
                if positions[symbol] <= 0 or marks[symbol] is None:
                    continue
                value = positions[symbol] * marks[symbol]
                if value <= _MAX_POLICY_WEIGHT * equity_now + _POLICY_BREACH_DUST:
                    continue
                found = True
                price = fill_at(symbol, "SELL", index)
                if price is None:
                    policy_notes.append(
                        f"{_iso_date(clock[index]['open_ts'])}: no usable mark for {symbol}, "
                        "cap SELL held"
                    )
                    continue
                excess = value - _MAX_POLICY_WEIGHT * equity_now
                quantity = min(
                    positions[symbol],
                    (excess / price).quantize(_QUANTITY_QUANTUM, rounding=ROUND_DOWN),
                )
                if quantity > 0:
                    rebalance_sell_notional += trade(symbol, "SELL", quantity, price, index)
                    reconciliation_sells += 1
                    equity_now = policy_equity(marks)
            while True:
                equity_now = policy_equity(marks)
                if equity_now <= 0:
                    return found
                values = policy_values(marks)
                total = sum(values.values(), Decimal("0"))
                if total <= _MAX_POLICY_TOTAL_WEIGHT * equity_now + _POLICY_BREACH_DUST:
                    return found
                found = True
                symbol = max(values, key=values.get)
                price = fill_at(symbol, "SELL", index)
                if price is None:
                    policy_notes.append(
                        f"{_iso_date(clock[index]['open_ts'])}: no usable mark for {symbol}, "
                        "cap SELL held"
                    )
                    return found
                excess = total - _MAX_POLICY_TOTAL_WEIGHT * equity_now
                quantity = min(
                    positions[symbol],
                    (excess / price).quantize(_QUANTITY_QUANTUM, rounding=ROUND_DOWN),
                )
                if quantity <= 0:
                    return found
                rebalance_sell_notional += trade(symbol, "SELL", quantity, price, index)
                reconciliation_sells += 1

        def open_hedge(index: int) -> None:
            """Open the single short at the next open; notional is fixed at open."""
            nonlocal cash, total_fees, fill_count
            nonlocal hedge_qty, hedge_entry, hedge_notional, hedge_fill_count
            nonlocal hedge_trough, hedge_partial_done
            equity = cash + invested(index)
            price = fill_price(hedge.hedge_symbol, "SELL", index)
            quantity = (
                equity * hedge.hedge_pct / price
            ).quantize(_QUANTITY_QUANTUM, rounding=ROUND_DOWN)
            if quantity <= 0:
                return
            _, notional, fee = totals(bar_fill("SELL", quantity, price), futures_fees)
            cash -= fee
            hedge_qty = quantity
            hedge_entry = price
            hedge_notional = notional
            # Trailing reference starts at the signal bar's close; it only
            # ever moves down while the position is open.
            hedge_trough = prepared.closes["BTCUSDT"][index]
            hedge_partial_done = False
            total_fees += fee
            fill_count += 1
            hedge_fill_count += 1
            if detailed:
                fills.append(SimulatedFill(
                    id=fill_count,
                    signal_time=_timestamp(clock[index]["open_ts"]),
                    fill_time=_timestamp(clock[index + 1]["open_ts"]),
                    side="SELL",
                    units=_text(quantity),
                    price=_text(price),
                    notional=_text(notional),
                    fee=_text(fee),
                    cash_after=_text(cash),
                    symbol=hedge.hedge_symbol,
                    kind="hedge_open",
                ))

        def close_hedge(index: int, fraction: Decimal = Decimal("1")) -> None:
            """Close the short (whole, or `fraction` of it) at the next open.

            Realised P&L flows to cash. A partial close shrinks the position
            and its notional; funding keeps accruing on what remains, and the
            entry price (hence the stop) is unchanged for the remainder.
            """
            nonlocal cash, total_fees, fill_count
            nonlocal hedge_qty, hedge_entry, hedge_notional, hedge_realized, hedge_fill_count
            if fraction >= 1:
                quantity = hedge_qty
            else:
                quantity = (hedge_qty * fraction).quantize(
                    _QUANTITY_QUANTUM, rounding=ROUND_DOWN,
                )
            if quantity <= 0:
                return
            price = fill_price(hedge.hedge_symbol, "BUY", index)
            _, notional, fee = totals(bar_fill("BUY", quantity, price), futures_fees)
            realised = quantity * (hedge_entry - price) - fee
            cash += realised
            hedge_realized += realised
            total_fees += fee
            fill_count += 1
            hedge_fill_count += 1
            if detailed:
                fills.append(SimulatedFill(
                    id=fill_count,
                    signal_time=_timestamp(clock[index]["open_ts"]),
                    fill_time=_timestamp(clock[index + 1]["open_ts"]),
                    side="BUY",
                    units=_text(quantity),
                    price=_text(price),
                    notional=_text(notional),
                    fee=_text(fee),
                    cash_after=_text(cash),
                    symbol=hedge.hedge_symbol,
                    kind="hedge_close",
                ))
            hedge_qty -= quantity
            if hedge_qty <= 0:
                hedge_qty = Decimal("0")
                hedge_entry = Decimal("0")
                hedge_notional = Decimal("0")
            else:
                hedge_notional -= notional

        record_equity(start)
        for index in range(start, end - 1):
            intent_state["fill_start"] = len(fills)
            if risk_state and risk_state.halted and not any(positions.values()) and hedge_qty <= 0:
                record_equity(index + 1)
                continue
            hedge_can_close = True
            if mean_variance and hedge_qty > 0:
                hedge_can_close = safe_fill_price(hedge.hedge_symbol, "BUY", index) is not None
            if hedge_enabled and hedge_qty > 0:
                # Funding accrues on every bar the short is open, print by
                # print: a positive rate pays the short, a negative rate
                # charges it. Checked every bar, like the stop.
                for _timestamp_ms, rate in prepared.funding[index]:
                    amount = hedge_notional * rate
                    cash += amount
                    hedge_funding += amount
                    funding_events.append((_timestamp(clock[index + 1]["open_ts"]), amount))
            if mean_variance:
                decision_equity = cash + invested(index)
            if risk_state and not risk_state.halted:
                at = datetime.fromtimestamp(_timestamp(clock[index]["open_ts"]), timezone.utc).isoformat()
                events = risk_state.update(float(decision_equity), at=at)
                if "reduce_only" in events:
                    policy_notes.append(f"{at}: risk reduce_only, drawdown={risk_state.last_dd:.8f}")
                if "halt" in events:
                    policy_notes.append(
                        f"{at}: risk halt latched, equity={risk_state.halt_trigger_equity}, "
                        f"drawdown={risk_state.halt_trigger_dd:.8f}; exit at next open"
                    )
            liquidating = bool(risk_state and risk_state.halted)
            if hedge_enabled and hedge_qty > 0:
                hedge_bars_open += 1
                close = prepared.closes["BTCUSDT"][index]
                if hedge_trough <= 0 or close < hedge_trough:
                    hedge_trough = close
                high = Decimal(prepared.series["BTCUSDT"][index]["high"])
                excursion = (high - hedge_entry) / hedge_entry * 100
                if excursion > hedge_mae:
                    hedge_mae = excursion
                average = prepared.regime_smas[index]
                # Stop first (design §4.3 priority), then trailing, then
                # reclaim. The stop uses the bar high as the mark-price
                # proxy: the backtest only has daily candles, and the high
                # is the closest intra-day evidence that the stop level
                # traded. The trailing exit (round 5) fires on the daily
                # close rising above the position's trough; a partial
                # trailing close is one-shot per position, and the remainder
                # then waits for stop/reclaim — so reclaim is checked in its
                # own `if`, never swallowed by a spent trailing trigger.
                if not hedge_can_close or liquidating:
                    pass
                elif high >= hedge_entry * (Decimal("1") + hedge.hedge_stop_pct):
                    close_hedge(index)
                elif (
                    hedge.hedge_trailing_pct is not None
                    and hedge_trough > 0
                    and close
                    >= hedge_trough * (Decimal("1") + hedge.hedge_trailing_pct)
                ):
                    if hedge.hedge_partial_pct is None:
                        close_hedge(index)
                    elif not hedge_partial_done:
                        close_hedge(index, hedge.hedge_partial_pct)
                        hedge_partial_done = True
                if (
                    hedge_can_close
                    and not liquidating
                    and hedge_qty > 0
                    and average is not None
                    and close >= average
                ):
                    close_hedge(index)
            params = params_at(index) if params_at is not None else {
                "period": rotation.period,
                "top_k": rotation.top_k,
                "rebalance_bars": rotation.rebalance_bars,
            }
            base = anchor(index) if callable(anchor) else anchor
            scheduled = not liquidating and index >= base and (index - base) % params["rebalance_bars"] == 0
            risk_monitoring = bool(risk_gate and any(positions.values()))
            if not scheduled and not liquidating and not risk_monitoring:
                record_equity(index + 1)
                continue

            # Policy v2 breadth gate (plan v3 §7.2.9, draft step-1b §5): a
            # rebalance needs >= 8 symbols with finite components. When
            # breadth is short the rebalance is skipped and positions are
            # held, except a verified bearish regime exit, which still runs
            # (risk reduction takes priority over the breadth gate).
            if policy and scheduled:
                breadth = _breadth_count(prepared, rotation, params.get("period"), index)
                if breadth < _MIN_POLICY_BREADTH and not _regime_bearish(prepared, rotation, index):
                    skipped_rebalances += 1
                    skip_reasons.append(
                        f"{_iso_date(clock[index]['open_ts'])}: breadth {breadth} < "
                        f"{_MIN_POLICY_BREADTH}, rebalance skipped, positions held"
                    )
                    if mean_variance:
                        # A block that skips a due rebalance is intent
                        # evidence with no target formed.
                        pre = (
                            {
                                symbol: float(
                                    positions[symbol] * prepared.closes[symbol][index] / decision_equity
                                )
                                for symbol in symbols
                            }
                            if decision_equity > 0 else {}
                        )
                        start_intent(index, pre, None, "breadth_skip")
                    if not risk_monitoring:
                        finish_intent()
                        record_equity(index + 1)
                        continue
                    scheduled = False
            fill_at = safe_fill_price if policy else fill_price

            selected, weights, scores = [], {}, {}
            regime_bypass = False
            if scheduled:
                composite_weights = (
                    composite_weights_at(index) if composite_weights_at is not None else None
                )
                regime_bypass = bool(
                    hedge_enabled
                    and hedge is not None
                    and hedge.hedge_allow_longs
                    and hedge_qty > 0
                )
                selected, weights, scores = _select(
                    prepared, rotation, params, index, composite_weights, regime_bypass=regime_bypass,
                )
                rebalances += 1
                if not selected:
                    cash_rebalances += 1
                selected_count += len(selected)
                last_selection = selected
                for symbol in selected:
                    held_rebalances[symbol] += 1

            equity = decision_equity if mean_variance else cash + invested(index)
            targets = {
                symbol: equity * weights[symbol] * allocation
                for symbol in selected
            }
            block_buys = mandatory_reduction = False
            risk_history = None
            scenarios = {}
            if mean_variance:
                date = _iso_date(clock[index]["open_ts"])
                close_values = {
                    symbol: positions[symbol] * prepared.closes[symbol][index] for symbol in symbols
                }
                previous = {symbol: float(value / equity) for symbol, value in close_values.items()} if equity > 0 else {}
                mv_weights = previous
                hold = False
                regime_exit = scheduled and not regime_bypass and _regime_bearish(prepared, rotation, index)
                if liquidating or regime_exit or equity <= 0:
                    mv_weights = {}
                    block_buys = mandatory_reduction = True
                    if scheduled or liquidating:
                        start_intent(
                            index, previous, {},
                            "risk_halt" if liquidating
                            else "regime_exit" if regime_exit else "insufficient_equity",
                        )
                elif scheduled:
                    history = _close_returns(prepared, index, allocator.LOOKBACK, interval_seconds)
                    if history is None:
                        hold = block_buys = True
                        allocation_fallback_rebalances += 1
                        policy_notes.append(f"{date}: allocation fallback: missing close history; increases blocked")
                        start_intent(index, previous, None, "missing_close_history")
                    else:
                        mv_weights, diagnostics = allocator.allocate_mean_variance(
                            {symbol: scores[symbol] for symbol in selected}, history, symbols, previous,
                            # risk_aversion is a per-fold grid value: the OOS
                            # run switches it when the fold changes, so the
                            # allocator must read it from the current params,
                            # not from the fixed request. Falls back to the
                            # request value when the params carry no grid key.
                            risk_aversion=params.get("risk_aversion", rotation.risk_aversion),
                            top_k=params["top_k"],
                        )
                        if diagnostics["solver_attempted"]:
                            allocation_eligible_rebalances += 1
                        # Raw target after the allocation coefficient,
                        # before VaR scale / reduce-only / next-open gates.
                        start_intent(
                            index, previous,
                            {
                                symbol: Decimal(str(weight)) * allocation
                                for symbol, weight in mv_weights.items()
                            },
                            diagnostics["solver_status"]
                            if diagnostics["fallback"] or diagnostics["mandatory_exit"] else None,
                        )
                        if diagnostics["fallback"]:
                            allocation_fallback_rebalances += 1
                            allocation_solver_failures += diagnostics["solver_status"] in {
                                "fallback:solver_exception", "fallback:solver_failure",
                                "fallback:invalid_solution", "fallback:constraint_residual",
                            }
                            block_buys = True
                            policy_notes.append(
                                f"{date}: allocation {diagnostics['solver_status']}: {diagnostics['solver_message']}"
                            )
                        if diagnostics["mandatory_exit"]:
                            block_buys = mandatory_reduction = True
                            policy_notes.append(
                                f"{date}: allocation mandatory_exit, mandatory_turnover="
                                f"{diagnostics['mandatory_turnover']:.8f}, cap_breach={diagnostics['cap_breach']}"
                            )

                if risk_gate and not liquidating:
                    if portfolio_risk.var_history_ready(index + 1):
                        risk_history = _close_returns(prepared, index, portfolio_risk.LOOKBACK, interval_seconds)
                    if risk_history is not None:
                        scenarios = stress_scenarios(index)
                    # cvar_limit_pct is a per-fold grid value (3 or 4 percent);
                    # resolve it from the current params like risk_aversion.
                    cvar_limit = (
                        float(params["cvar_limit_pct"]) / 100
                        if "cvar_limit_pct" in params else risk_gate.cvar_limit
                    )
                    decision = forecast_decision(mv_weights, risk_history, scenarios, cvar_limit=cvar_limit)
                    scale = decision["scale"]
                    if not scheduled and scale == 1:
                        finish_intent()
                        record_equity(index + 1)
                        continue
                    if not scheduled and scale < 1:
                        # Forced mid-period reduction: the pre-scale target
                        # is the held book, so no increase is proposed.
                        start_intent(
                            index, previous,
                            {symbol: Decimal(str(previous.get(symbol, 0.0))) for symbol in symbols},
                            "risk_scale",
                        )
                    if scale < 1:
                        add_intent_reason("risk_scale")
                    if not decision["allow_increase"]:
                        add_intent_reason(decision["reason"] or "risk_gate_block")
                    if risk_state.reduce_only:
                        add_intent_reason("reduce_only")
                    mv_weights = portfolio_risk.apply_scale(mv_weights, scale)
                    mandatory_reduction |= scale < 1
                    block_buys |= not decision["allow_increase"] or risk_state.reduce_only or not scheduled
                    policy_notes.append(
                        f"{date}: risk scale={scale:.12g}, binding={decision['binding']}, "
                        f"allow_increase={not block_buys}, reason={decision['reason']}"
                    )
                if block_buys:
                    mv_weights = portfolio_risk.apply_reduce_only(mv_weights, previous)
                weight_fraction = allocation if scheduled and not hold else Decimal("1")
                targets = {
                    symbol: equity * Decimal(str(weight)) * weight_fraction
                    for symbol, weight in mv_weights.items() if weight > 0
                }
                if hold and not mandatory_reduction:
                    targets = close_values
            drift = {
                symbol: targets[symbol] - positions[symbol] * prepared.closes[symbol][index]
                for symbol in targets
            }
            rebalance_sell_notional = Decimal("0")
            rebalance_buy_notional = Decimal("0")
            breached_position = False
            marks: dict[str, Decimal | None] = {}
            if mean_variance:
                marks = _next_open_marks(prepared, index, finite_first=True)
                has_gap = _timestamp(clock[index + 1]["open_ts"]) - _timestamp(clock[index]["open_ts"]) != interval_seconds
                if has_gap or any(mark is None for mark in marks.values()):
                    block_buys = True
                    policy_notes.append(f"{date}: next-open gap or missing mark; increases blocked")
                    add_intent_reason("next_open_gap")
                open_values = policy_values(marks)
                open_equity = cash + sum(open_values.values(), Decimal("0"))
                if open_equity > 0 and (
                    max(open_values.values(), default=Decimal("0")) > _MAX_POLICY_WEIGHT * open_equity + _POLICY_BREACH_DUST
                    or sum(open_values.values(), Decimal("0")) > _MAX_POLICY_TOTAL_WEIGHT * open_equity + _POLICY_BREACH_DUST
                ):
                    breached_position = block_buys = mandatory_reduction = True
                    policy_notes.append(f"{date}: next-open cap drift; increases deferred")
                    add_intent_reason("next_open_cap_drift")
            # Only read on the policy path (turnover budget + verification).
            had_positions = policy and any(positions[symbol] > 0 for symbol in symbols)
            # Policy v2: record the pre-fill drift (close targets vs close
            # values) before any fill moves the book.
            if policy and equity > 0 and drift:
                pre_fill_drift = max(
                    (abs(value) / equity for value in drift.values()),
                    default=Decimal("0"),
                )
                if max_pre_fill_drift is None or pre_fill_drift > max_pre_fill_drift:
                    max_pre_fill_drift = pre_fill_drift
            for symbol in symbols:
                position = positions[symbol]
                if position <= 0:
                    continue
                if mean_variance:
                    gap = drift.get(symbol, -close_values[symbol])
                    if gap >= 0:
                        continue
                    price = fill_at(symbol, "SELL", index)
                    if price is None:
                        policy_notes.append(f"{date}: no usable mark for {symbol}, SELL held")
                        continue
                    quantity = position if symbol not in targets else min(position, -gap / price)
                    if not mandatory_reduction:
                        budget_left = max(Decimal("0"), _MAX_POLICY_TURNOVER * equity - rebalance_sell_notional)
                        quantity = min(quantity, budget_left / price)
                    quantity = quantity.quantize(_QUANTITY_QUANTUM, rounding=ROUND_DOWN)
                    if quantity > 0:
                        rebalance_sell_notional += trade(symbol, "SELL", quantity, price, index)
                        if liquidating:
                            policy_notes.append(f"{date}: risk halt exit SELL {symbol}, quantity={quantity}, price={price}")
                elif symbol not in targets:
                    price = fill_at(symbol, "SELL", index)
                    if price is None:
                        policy_notes.append(
                            f"{_iso_date(clock[index]['open_ts'])}: no usable mark for {symbol}, "
                            "exit SELL held"
                        )
                        continue
                    rebalance_sell_notional += trade(symbol, "SELL", position, price, index)
                elif drift[symbol] < 0:
                    price = fill_at(symbol, "SELL", index)
                    if price is None:
                        policy_notes.append(
                            f"{_iso_date(clock[index]['open_ts'])}: no usable mark for {symbol}, "
                            "trim SELL held"
                        )
                        continue
                    quantity = min(
                        position,
                        (-drift[symbol] / price).quantize(
                            _QUANTITY_QUANTUM, rounding=ROUND_DOWN,
                        ),
                    )
                    if quantity > 0:
                        rebalance_sell_notional += trade(symbol, "SELL", quantity, price, index)
            # Policy v2 post-fill reconciliation (plan v3 §7.2.9): marks are
            # the next-open prices, equity is the cash actually left after
            # the fills above plus positions at those marks. Positions the
            # drift pushed over the caps are sold down BEFORE any BUY.
            turnover_budget: Decimal | None = None
            if policy:
                if not mean_variance:
                    marks = _next_open_marks(prepared, index)
                if reconcile_caps(marks, index, fill_at):
                    breached_position = True
                    if mean_variance:
                        block_buys = mandatory_reduction = True
                        add_intent_reason("cap_reconciliation")
                # The 50% turnover budget covers this rebalance's sells +
                # buys; mandatory sells already spent part of it, so BUYs
                # are deferred when the sells alone used it up. Forming a
                # portfolio from cash is entry, not rotation, so it has no
                # turnover budget (the 45%/90% position caps still apply).
                if mean_variance or had_positions:
                    turnover_budget = max(
                        Decimal("0"),
                        _MAX_POLICY_TURNOVER * equity - rebalance_sell_notional,
                    )
            # Round 5 (overlay): a short posted at 1x isolated margin ties
            # up its full notional — that cash is not available for spot
            # longs. Without this reserve, fully-invested longs leave no
            # cash for the hedge's funding prints or close loss, and the
            # shared cash pool goes negative (I3 crashed on its first run:
            # cash -0.07 tipped by a funding print, then -58.96 at a hedge
            # close). The reserve never binds without an open hedge, so
            # H1-H4 and the non-overlay candidates are unaffected.
            hedge_reserve = hedge_notional if hedge_qty > 0 else Decimal("0")
            for symbol in selected if not block_buys else ():
                gap = drift.get(symbol, Decimal("0"))
                spendable = cash - hedge_reserve
                if gap <= 0 or spendable <= 0:
                    continue
                price = fill_at(symbol, "BUY", index)
                if price is None:
                    if policy:
                        policy_notes.append(
                            f"{_iso_date(clock[index]['open_ts'])}: no usable mark for {symbol}, "
                            "BUY skipped (exposure not increased)"
                        )
                    continue
                budget = min(spendable, gap)
                if policy:
                    # Clip the BUY to the headroom the expected post-fill
                    # equity leaves (45% per symbol, 90% total, marks are
                    # next-open prices) plus the 50% turnover budget.
                    # A missing mark forbids increasing exposure.
                    if marks.get(symbol) is None:
                        policy_notes.append(
                            f"{_iso_date(clock[index]['open_ts'])}: no usable mark for {symbol}, "
                            "BUY skipped (exposure not increased)"
                        )
                        continue
                    equity_now = policy_equity(marks)
                    if equity_now <= 0:
                        continue
                    values = policy_values(marks)
                    headroom = min(
                        _MAX_POLICY_WEIGHT * equity_now - values.get(symbol, Decimal("0")),
                        _MAX_POLICY_TOTAL_WEIGHT * equity_now - sum(values.values(), Decimal("0")),
                    )
                    if mean_variance:
                        mark = marks[symbol]
                        unit_cost = price * (1 + fee_rate)
                        unit_loss = unit_cost - mark
                        total_value = sum(values.values(), Decimal("0"))
                        headroom = min(
                            (_MAX_POLICY_WEIGHT * equity_now - values.get(symbol, Decimal("0")))
                            / (mark + _MAX_POLICY_WEIGHT * unit_loss),
                            (_MAX_POLICY_TOTAL_WEIGHT * equity_now - total_value)
                            / (mark + _MAX_POLICY_TOTAL_WEIGHT * unit_loss),
                        ) * unit_cost
                    budget = min(budget, headroom)
                    if turnover_budget is not None:
                        budget = min(budget, turnover_budget)
                    if budget <= 0:
                        continue
                quantity = quantity_for(budget, price)
                if quantity > 0:
                    if risk_gate:
                        values[symbol] = values.get(symbol, Decimal("0")) + quantity * mark
                        equity_after = equity_now - quantity * unit_loss
                        if equity_after <= 0:
                            continue
                        proposed = {name: float(value / equity_after) for name, value in values.items()}
                        pretrade = forecast_decision(proposed, risk_history, scenarios)
                        if not pretrade["allow_increase"] or pretrade["scale"] < 1 - 1e-12:
                            policy_notes.append(
                                f"{date}: pending BUY {symbol} blocked after SELL reconciliation, "
                                f"binding={pretrade['binding']}, reason={pretrade['reason']}"
                            )
                            add_intent_reason("pretrade_risk_block")
                            continue
                    spent = trade(symbol, "BUY", quantity, price, index)
                    rebalance_buy_notional += spent
                    if policy and turnover_budget is not None:
                        turnover_budget -= spent
            if policy:
                # Post-fill verification (plan v3 §7.2.9): re-mark every
                # position at the next open with the cash actually left.
                # Anything still over a cap is sold down once more; a breach
                # that survives the correction pass leaves the run not
                # gate-eligible. Turnover breaches are reported but do not
                # fail the gate on their own: they arise from mandatory
                # sells (exits / cap restoration), which the BUY clip cannot
                # undo, while BUYs were already kept inside the budget.
                equity_post = policy_equity(marks)
                if equity_post > 0:
                    values = policy_values(marks)
                    total = sum(values.values(), Decimal("0"))
                    if (
                        any(
                            value > _MAX_POLICY_WEIGHT * equity_post + _POLICY_BREACH_DUST
                            for value in values.values()
                        )
                        or total > _MAX_POLICY_TOTAL_WEIGHT * equity_post + _POLICY_BREACH_DUST
                    ):
                        breached_position = True
                        reconcile_caps(marks, index, fill_at)
                        equity_post = policy_equity(marks)
                        values = policy_values(marks)
                        total = sum(values.values(), Decimal("0"))
                        if (
                            any(
                                value > _MAX_POLICY_WEIGHT * equity_post + _POLICY_BREACH_DUST
                                for value in values.values()
                            )
                            or total > _MAX_POLICY_TOTAL_WEIGHT * equity_post + _POLICY_BREACH_DUST
                        ):
                            gate_eligible = False
                            policy_notes.append(
                                f"{_iso_date(clock[index]['open_ts'])}: residual post-fill cap "
                                "breach after reconciliation; run not gate-eligible"
                            )
                if breached_position and scheduled:
                    cap_breaches += 1
                turnover = (
                    (rebalance_sell_notional + rebalance_buy_notional) / equity
                    if equity > 0 else Decimal("0")
                )
                breached_turnover = (mean_variance or had_positions) and turnover > _MAX_POLICY_TURNOVER
                if breached_turnover:
                    turnover_breaches += 1
                if scheduled and (breached_position or breached_turnover):
                    breach_rebalances += 1
                if mean_variance and (scheduled or mandatory_reduction):
                    policy_notes.append(
                        f"{date}: turnover={turnover:.8f}, mandatory_reduction={mandatory_reduction}"
                    )
            if liquidating and hedge_qty > 0:
                if hedge_can_close:
                    close_hedge(index)
                    policy_notes.append(f"{date}: risk halt exit hedge {hedge.hedge_symbol}")
                else:
                    policy_notes.append(f"{date}: risk halt exit hedge held for usable next-open mark")
            if scheduled and hedge_enabled and hedge_qty <= 0:
                # Open only at a rebalance bar, only with no longs left
                # (the sells above already closed them in a bad regime),
                # and only after enough consecutive bearish closes.
                longs_open = any(positions[symbol] > 0 for symbol in symbols)
                hedge_can_open = not mean_variance or safe_fill_price(hedge.hedge_symbol, "SELL", index) is not None
                if hedge_can_open and not longs_open and bearish_streak(index) >= hedge.hedge_confirm_bars:
                    open_hedge(index)
            finish_intent()
            record_equity(index + 1)

    return _Simulation(
        curve, equities, fills, fill_count, total_fees, max_drawdown, max_peak_time, max_trough_time,
        net, positions, weight_sums, rebalances, cash_rebalances, held_rebalances, last_selection,
        selected_count, hedge_fill_count, hedge_realized, hedge_funding, hedge_mae, hedge_bars_open,
        policy_caps_enforced=policy,
        breadth_skipped_rebalances=skipped_rebalances,
        breadth_skip_reasons=skip_reasons,
        cap_breach_rebalances=cap_breaches,
        turnover_breach_rebalances=turnover_breaches,
        breach_rebalances=breach_rebalances,
        max_pre_fill_drift=max_pre_fill_drift,
        post_fill_reconciliation_sells=reconciliation_sells,
        gate_eligible=gate_eligible,
        policy_notes=policy_notes,
        allocation_solver_failures=allocation_solver_failures,
        allocation_fallback_rebalances=allocation_fallback_rebalances,
        allocation_eligible_rebalances=allocation_eligible_rebalances,
        risk_intents=risk_intents if record_intents else None,
        risk_halt_latched=bool(risk_state and risk_state.halted),
        funding_events=funding_events,
    )


def _result(
    prepared: _Prepared,
    rotation: RotationRequest,
    simulation: _Simulation,
    *,
    start: int,
    end: int,
    interval: str,
    starting_capital: Decimal,
    slippage_bps: Decimal,
) -> BacktestResult:
    symbols = prepared.symbols
    final_equity = Decimal(simulation.curve[-1].equity)
    total_fees = simulation.total_fees
    # Hedge fills are a separate short ledger: pairing a hedge SELL-open
    # with a later long BUY would corrupt the long round trips, so the
    # long-only metrics use long fills only. Hedge fills stay in
    # `simulation.fills` (and in `fills`) for the audit trail.
    long_fills = [
        fill for fill in simulation.fills
        if fill.kind not in ("hedge_open", "hedge_close")
    ]
    summary = BacktestSummary(
        contract_id="coin-rotation/v1",
        disclaimer=_DISCLAIMER,
        bars=end - start,
        fills=simulation.fill_count,
        final_equity=_text(final_equity),
        final_position_units=simulation.curve[-1].position_units,
        gross_pnl=_text(final_equity - starting_capital + total_fees),
        net_pnl=_text(final_equity - starting_capital),
        total_fees=_text(total_fees),
        max_drawdown=_text(simulation.max_drawdown),
        max_drawdown_peak_time=simulation.max_peak_time,
        max_drawdown_trough_time=simulation.max_trough_time,
        input_file=f"binance-spot:{'+'.join(symbols)}:{interval}",
        input_sha256=sha256(
            b"".join(canonical_csv_bytes(prepared.series[symbol]) for symbol in symbols)
        ).hexdigest(),
        execution_model=(
            "next_open" + (f"+fixed_bps:{_text(slippage_bps.normalize())}" if slippage_bps else "")
        ),
    )
    metrics = compute_metrics(simulation.curve, long_fills, interval, starting_capital)
    returns = trade_returns(long_fills)
    metrics = metrics.model_copy(update={
        "round_trips": len(returns),
        "win_rate": (
            _rounded(Decimal(sum(value > 0 for value in returns)) / len(returns) * 100)
            if returns else None
        ),
    })
    firsts = {symbol: prepared.closes[symbol][start] for symbol in symbols}
    report = PortfolioReport(
        weighting=rotation.weighting,
        rebalance_bars=rotation.rebalance_bars,
        rebalances=sum(fill.kind == "rebalance" for fill in simulation.fills),
        symbols=[
            PortfolioSymbol(
                symbol=symbol,
                fills=sum(fill.symbol == symbol for fill in simulation.fills),
                net_pnl=_text(
                    simulation.net[symbol] + simulation.positions[symbol] * prepared.closes[symbol][end - 1]
                ),
                average_weight_pct=_rounded(
                    simulation.weight_sums[symbol] / len(simulation.curve) * 100,
                ),
                buy_hold_return_pct=_rounded(
                    (prepared.closes[symbol][end - 1] / firsts[symbol] - 1) * 100,
                ),
            )
            for symbol in symbols
        ],
        correlation=correlations(
            {symbol: prepared.series[symbol][:end] for symbol in symbols}, start,
        ),
    )
    rotation_report = RotationReport(
        feature=rotation.feature,
        period=rotation.period,
        direction=rotation.direction,
        top_k=rotation.top_k,
        absolute_filter=rotation.absolute_filter,
        regime_sma=rotation.regime_sma,
        decisions=simulation.rebalances,
        average_holdings=_rounded(
            Decimal(simulation.selected_count) / simulation.rebalances
            if simulation.rebalances else Decimal("0")
        ),
        cash_rebalances=simulation.cash_rebalances,
        held_rebalances=simulation.held_rebalances,
        last_selection=simulation.last_selection,
        hedge_fills=(
            simulation.hedge_fills
            if rotation.hedge is not None and rotation.hedge.enabled else None
        ),
        hedge_realized_pnl=(
            _text(simulation.hedge_realized_pnl)
            if rotation.hedge is not None and rotation.hedge.enabled else None
        ),
        hedge_funding_pnl=(
            _text(simulation.hedge_funding_pnl)
            if rotation.hedge is not None and rotation.hedge.enabled else None
        ),
        hedge_max_adverse_excursion_pct=(
            _text(simulation.hedge_max_adverse_excursion_pct)
            if rotation.hedge is not None and rotation.hedge.enabled else None
        ),
        hedge_bars_open=(
            simulation.hedge_bars_open
            if rotation.hedge is not None and rotation.hedge.enabled else None
        ),
        # Policy v2 offline breadth/cap diagnostics (plan v3 §7.2.9).
        policy_caps_enforced=simulation.policy_caps_enforced,
        breadth_skipped_rebalances=simulation.breadth_skipped_rebalances,
        breadth_skip_reasons=simulation.breadth_skip_reasons or [],
        policy_notes=simulation.policy_notes or [],
        cap_breach_rebalances=simulation.cap_breach_rebalances,
        turnover_breach_rebalances=simulation.turnover_breach_rebalances,
        post_fill_breach_pct=(
            _rounded(
                Decimal(simulation.breach_rebalances) / simulation.rebalances * 100
            )
            if simulation.policy_caps_enforced and simulation.rebalances else None
        ),
        max_pre_fill_drift_pct=(
            _rounded(simulation.max_pre_fill_drift * 100)
            if simulation.max_pre_fill_drift is not None else None
        ),
        post_fill_reconciliation_sells=simulation.post_fill_reconciliation_sells,
        gate_eligible=simulation.gate_eligible,
        **({
            "allocation": rotation.allocation,
            "allocation_solver_failures": simulation.allocation_solver_failures,
            "allocation_fallback_rebalances": simulation.allocation_fallback_rebalances,
            "allocation_eligible_rebalances": simulation.allocation_eligible_rebalances,
            "risk_intents": simulation.risk_intents,
            "risk_halt_latched": simulation.risk_halt_latched,
        } if rotation.allocation == "mean_variance" else {}),
    )
    return BacktestResult(
        summary=summary,
        equity_curve=simulation.curve,
        fills=simulation.fills,
        metrics=metrics,
        portfolio=report,
        rotation=rotation_report,
    )


def simulate_rotation(
    series,
    *,
    rotation,
    allocation_pct,
    fee_rate,
    starting_capital,
    interval,
    slippage_bps,
    start=0,
    anchor=None,
    params_at=None,
    funding_btc=None,
) -> BacktestResult:
    rotation = _rotation_request(rotation)
    periods = {rotation.period} if rotation.period is not None else set()
    if params_at is not None:
        length = len(next(iter(series.values()))) if series else 0
        for index in range(start, length - 1):
            params = params_at(index)
            if "period" in params:
                periods.add(params["period"])
    prepared = _prepare(series, rotation, periods, funding_btc)
    with localcontext(ACCOUNTING):
        if anchor is None:
            anchor = _first_anchor(prepared, rotation, rotation.period)
            if anchor is None:
                raise ValueError("insufficient_data")
        if not callable(anchor) and (anchor < 0 or anchor > len(prepared.closes[prepared.symbols[0]]) - 2):
            raise ValueError("insufficient_data")
        simulation = _simulate_core(
            prepared,
            rotation,
            allocation_pct=Decimal(allocation_pct),
            fee_rate=Decimal(fee_rate),
            starting_capital=Decimal(starting_capital),
            slippage_bps=Decimal(slippage_bps),
            interval=interval,
            start=start,
            end=len(prepared.closes[prepared.symbols[0]]),
            anchor=anchor,
            params_at=params_at,
            detailed=True,
        )
        result = _result(
            prepared, rotation, simulation, start=start,
            end=len(prepared.closes[prepared.symbols[0]]), interval=interval,
            starting_capital=Decimal(starting_capital), slippage_bps=Decimal(slippage_bps),
        )
        if rotation.feature == "composite":
            if rotation.composite.weighting == "ic":
                raise ValueError("composite: IC weighting requires walk-forward")
            result = result.model_copy(update={
                "composite": composite_engine.build_report(
                    rotation.composite,
                    "cross_section",
                    composite_engine.equal_weights(rotation.composite.components),
                ),
            })
        return result


def walk_forward_rotation(
    series,
    *,
    rotation,
    search: WalkForwardRequest,
    interval: str,
    funding_btc=None,
    **costs,
) -> BacktestResult:
    rotation = _rotation_request(rotation)
    length = len(next(iter(series.values()))) if series else 0
    starts = fold_starts(length, search.train_bars, search.test_bars)
    if not starts:
        raise ValueError("insufficient_data")
    grid = rotation_parameter_grid(rotation, search.grid)
    periods = {candidate["period"] for candidate in grid if "period" in candidate}
    prepared = _prepare(series, rotation, periods, funding_btc)
    first_test = starts[0] + search.train_bars
    if rotation.feature == "composite":
        first_anchor = _first_anchor(prepared, rotation, None)
        if first_anchor is None or first_anchor >= first_test:
            raise ValueError("insufficient_data")
    elif any(
        first_anchor is None or first_anchor >= first_test
        for first_anchor in (_first_anchor(prepared, rotation, period) for period in periods)
    ):
        raise ValueError("insufficient_data")
    bars_per_year = BARS_PER_YEAR[interval]
    chosen = []
    variances = []
    composite_score = rotation.composite if rotation.feature == "composite" else None
    ic_targets = None
    signed_component_values = None
    if composite_score is not None and composite_score.weighting == "ic":
        ic_targets = composite_engine._targets(prepared.series, composite_score.ic_horizon)
        signed_component_values = composite_engine._signed_component_values(
            prepared.component_values, composite_score.components,
        )
    with localcontext(ACCOUNTING):
        for start in starts:
            end = start + search.train_bars
            best = None
            tried = []
            if composite_score is not None:
                if composite_score.weighting == "ic":
                    ics = composite_engine.estimate_cross_section_ics(
                        prepared.series,
                        prepared.component_values,
                        composite_score.components,
                        start=start,
                        end=end,
                        horizon=composite_score.ic_horizon,
                        targets=ic_targets,
                        signed_values=signed_component_values,
                    )
                    composite_weights = composite_engine.weights_from_ics(ics)
                else:
                    ics = [None] * len(composite_score.components)
                    composite_weights = composite_engine.equal_weights(composite_score.components)
            else:
                ics = None
                composite_weights = None
            for candidate in grid:
                simulation = _simulate_core(
                    prepared,
                    rotation,
                    allocation_pct=Decimal(costs["allocation_pct"]),
                    fee_rate=Decimal(costs["fee_rate"]),
                    starting_capital=Decimal(costs["starting_capital"]),
                    slippage_bps=Decimal(costs["slippage_bps"]),
                    interval=interval,
                    start=start,
                    end=end,
                    anchor=start,
                    params_at=lambda _index, values=candidate: values,
                    detailed=False,
                    composite_weights_at=(
                        (lambda _index, values=composite_weights: values)
                        if composite_score is not None else None
                    ),
                )
                curve = simulation.equities
                gain = curve[-1] / curve[0]
                sharpe = pure.sharpe(curve, bars_per_year)
                score = (
                    (gain, Decimal("0")) if search.objective == "return"
                    else (sharpe or Decimal("0"), gain)
                )
                tried.append(sharpe or Decimal("0"))
                if best is None or score > best[0]:
                    best = (
                        score,
                        candidate,
                        _segment(curve, simulation.fill_count, bars_per_year),
                        sharpe,
                        ics,
                        composite_weights,
                    )
            chosen.append(best)
            mean = sum(tried, Decimal("0")) / len(tried)
            variances.append(
                sum(((value - mean) ** 2 for value in tried), Decimal("0")) / (len(tried) - 1)
                if len(tried) > 1 else Decimal("0")
            )

        def fold_for_decision(index: int) -> int:
            return min((index - first_test) // search.test_bars, len(starts) - 1)

        def params_at(index: int) -> Mapping[str, int]:
            return chosen[fold_for_decision(index)][1]

        def anchor_at(index: int) -> int:
            return starts[fold_for_decision(index)] + search.train_bars

        def composite_weights_at(index: int):
            return chosen[fold_for_decision(index)][5]

        simulation = _simulate_core(
            prepared,
            rotation,
            allocation_pct=Decimal(costs["allocation_pct"]),
            fee_rate=Decimal(costs["fee_rate"]),
            starting_capital=Decimal(costs["starting_capital"]),
            slippage_bps=Decimal(costs["slippage_bps"]),
            interval=interval,
            start=first_test,
            end=length,
            anchor=anchor_at,
            params_at=params_at,
            detailed=True,
            composite_weights_at=(
                composite_weights_at if composite_score is not None else None
            ),
            fold_at=lambda index: fold_for_decision(index) + 1,
        )
        curve = simulation.equities
        times = [point.time for point in simulation.curve]
        folds = []
        composite_folds = []
        for number, (start, selected) in enumerate(zip(starts, chosen, strict=True)):
            _, candidate, in_sample, _, ics, weights = selected
            low = number * search.test_bars
            high = low + search.test_bars - 1
            folds.append(WalkForwardFold(
                train_start=_timestamp(prepared.series[prepared.symbols[0]][start]["open_ts"]),
                test_start=times[low],
                test_end=times[high],
                params=candidate,
                in_sample=in_sample,
                out_of_sample=_segment(
                    curve[max(low - 1, 0):high + 1],
                    [fill for fill in simulation.fills if times[low] <= fill.fill_time <= times[high]],
                    bars_per_year,
                    slippage_bps=costs["slippage_bps"],
                    funding_pnl=(
                        sum(
                            (amount for at, amount in simulation.funding_events if times[low] <= at <= times[high]),
                            Decimal("0"),
                        )
                        if prepared.funding is not None else None
                    ),
                ),
            ))
            if composite_score is not None:
                composite_folds.append(CompositeFoldReport(
                    test_start=times[low],
                    ics=composite_engine._format_values(ics),
                    weights=composite_engine._format_weights(weights),
                ))
        fitted = [selected[3] for selected in chosen if selected[3] is not None]
        in_sample_sharpe = sum(fitted, Decimal("0")) / len(fitted) if fitted else None
        out_of_sample_sharpe = pure.sharpe(curve, bars_per_year)
        report = WalkForwardReport(
            train_bars=search.train_bars,
            test_bars=search.test_bars,
            objective=search.objective,
            combinations=len(grid),
            folds=folds,
            in_sample_sharpe=(
                _walk_forward_text(in_sample_sharpe) if in_sample_sharpe is not None else None
            ),
            out_of_sample_sharpe=(
                _walk_forward_text(out_of_sample_sharpe)
                if out_of_sample_sharpe is not None else None
            ),
            efficiency=_efficiency(in_sample_sharpe, out_of_sample_sharpe),
            profitable_folds=sum(Decimal(fold.out_of_sample.return_pct) > 0 for fold in folds),
            sharpe_variance=_walk_forward_text(
                sum(variances, Decimal("0")) / len(variances),
            ),
        )
        result = _result(
            prepared, rotation, simulation, start=first_test, end=length, interval=interval,
            starting_capital=Decimal(costs["starting_capital"]),
            slippage_bps=Decimal(costs["slippage_bps"]),
        )
        update = {"walk_forward": report}
        if composite_score is not None:
            update["composite"] = composite_engine.build_report(
                composite_score,
                "cross_section",
                chosen[-1][5],
                composite_folds,
            )
        return result.model_copy(update=update)
