"""Cross-sectional long-only rotation on aligned public candles (ADR 023)."""
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_EVEN, localcontext
from hashlib import sha256
import math

from quanttrading import metrics as pure
from quanttrading.engine import ACCOUNTING
from quanttrading.execution import FeeModel, SlippageModel, bar_fill, totals

from . import composite as composite_engine
from .coin_backtest import _DISCLAIMER, _QUANTITY_QUANTUM, _text, _timestamp, canonical_csv_bytes
from .features import compute
from .metrics import BARS_PER_YEAR, compute_metrics
from .portfolio import align, correlations
from .robustness import trade_returns
from .schemas import (
    BacktestResult, BacktestSummary, CompositeFoldReport, EquityPoint, PortfolioReport, PortfolioSymbol,
    RotationReport, RotationRequest, SimulatedFill, WalkForwardFold, WalkForwardReport, WalkForwardRequest,
    rotation_parameter_grid,
)
from .sizing import ATR_PERIOD, atr_share
from .walk_forward import _efficiency, _segment, _text as _walk_forward_text, fold_starts

_REPORT_QUANTUM = Decimal("0.0001")
_SIGNED_FEATURES = {"momentum", "vol_adj_momentum", "ma_gap"}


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


def _rounded(value: Decimal) -> str:
    return format(value.quantize(_REPORT_QUANTUM, rounding=ROUND_HALF_EVEN), "f")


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


def _first_anchor(prepared: _Prepared, rotation: RotationRequest, period: int | None) -> int | None:
    for index in range(len(prepared.closes[prepared.symbols[0]])):
        if rotation.feature == "composite":
            if any(
                prepared.component_values[(component.feature, component.period)][symbol][index] is None
                for component in rotation.composite.components
                for symbol in prepared.symbols
            ):
                continue
        elif any(prepared.features[symbol, period][index] is None for symbol in prepared.symbols):
            continue
        if rotation.regime_sma is not None and prepared.regime_smas[index] is None:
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


def rotation_selection(spec, params, series_by_symbol, latest_open_ts, interval):
    """Rank the latest aligned bars and report which symbols can be rebalanced."""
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
        return {}, set()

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
        return {}, usable
    with localcontext(ACCOUNTING):
        _, weights = _rank(spec, params["top_k"], candidates, shares)
    return weights, usable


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
) -> tuple[list[str], dict[str, Decimal]]:
    # Round-5 overlay (I3): when a hedge is open and hedge_allow_longs is
    # set, longs may be selected in a bad regime (hedged by the short). The
    # absolute filter and momentum ranking still apply; only the regime gate
    # is bypassed, and only while a hedge position is actually open.
    if rotation.regime_sma is not None and not regime_bypass:
        average = prepared.regime_smas[index]
        if average is None or prepared.closes["BTCUSDT"][index] < average:
            return [], {}
    atrs = prepared.atr_shares
    if rotation.feature == "composite":
        components = rotation.composite.components
        weights = composite_weights or composite_engine.equal_weights(components)
        if math.fsum(weights) <= 0:
            return [], {}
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
    return _rank(rotation, params["top_k"], candidates, shares)


def _simulate_core(
    prepared: _Prepared,
    rotation: RotationRequest,
    *,
    allocation_pct: Decimal,
    fee_rate: Decimal,
    starting_capital: Decimal,
    slippage_bps: Decimal,
    start: int,
    end: int,
    anchor: int | Callable[[int], int],
    params_at: Callable[[int], Mapping[str, int]] | None,
    detailed: bool,
    composite_weights_at: Callable[[int], Sequence[float] | None] | None = None,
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

        def trade(symbol: str, side: str, quantity: Decimal, price: Decimal, index: int) -> None:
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
            if hedge_enabled and hedge_qty > 0:
                # Funding accrues on every bar the short is open, print by
                # print: a positive rate pays the short, a negative rate
                # charges it. Checked every bar, like the stop.
                for _timestamp_ms, rate in prepared.funding[index]:
                    amount = hedge_notional * rate
                    cash += amount
                    hedge_funding += amount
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
                if high >= hedge_entry * (Decimal("1") + hedge.hedge_stop_pct):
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
                    hedge_qty > 0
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
            if index < base or (index - base) % params["rebalance_bars"]:
                record_equity(index + 1)
                continue

            composite_weights = (
                composite_weights_at(index) if composite_weights_at is not None else None
            )
            selected, weights = _select(
                prepared, rotation, params, index, composite_weights,
                regime_bypass=bool(
                    hedge_enabled
                    and hedge is not None
                    and hedge.hedge_allow_longs
                    and hedge_qty > 0
                ),
            )
            rebalances += 1
            if not selected:
                cash_rebalances += 1
            selected_count += len(selected)
            last_selection = selected
            for symbol in selected:
                held_rebalances[symbol] += 1

            equity = cash + invested(index)
            targets = {
                symbol: equity * weights[symbol] * allocation
                for symbol in selected
            }
            drift = {
                symbol: targets[symbol] - positions[symbol] * prepared.closes[symbol][index]
                for symbol in selected
            }
            for symbol in symbols:
                position = positions[symbol]
                if position <= 0:
                    continue
                if symbol not in targets:
                    trade(symbol, "SELL", position, fill_price(symbol, "SELL", index), index)
                elif drift[symbol] < 0:
                    price = fill_price(symbol, "SELL", index)
                    quantity = min(
                        position,
                        (-drift[symbol] / price).quantize(
                            _QUANTITY_QUANTUM, rounding=ROUND_DOWN,
                        ),
                    )
                    if quantity > 0:
                        trade(symbol, "SELL", quantity, price, index)
            # Round 5 (overlay): a short posted at 1x isolated margin ties
            # up its full notional — that cash is not available for spot
            # longs. Without this reserve, fully-invested longs leave no
            # cash for the hedge's funding prints or close loss, and the
            # shared cash pool goes negative (I3 crashed on its first run:
            # cash -0.07 tipped by a funding print, then -58.96 at a hedge
            # close). The reserve never binds without an open hedge, so
            # H1-H4 and the non-overlay candidates are unaffected.
            hedge_reserve = hedge_notional if hedge_qty > 0 else Decimal("0")
            for symbol in selected:
                price = fill_price(symbol, "BUY", index)
                gap = drift[symbol]
                spendable = cash - hedge_reserve
                if gap > 0 and spendable > 0:
                    quantity = quantity_for(min(spendable, gap), price)
                    if quantity > 0:
                        trade(symbol, "BUY", quantity, price, index)
            if hedge_enabled and hedge_qty <= 0:
                # Open only at a rebalance bar, only with no longs left
                # (the sells above already closed them in a bad regime),
                # and only after enough consecutive bearish closes.
                longs_open = any(positions[symbol] > 0 for symbol in symbols)
                if not longs_open and bearish_streak(index) >= hedge.hedge_confirm_bars:
                    open_hedge(index)
            record_equity(index + 1)

    return _Simulation(
        curve, equities, fills, fill_count, total_fees, max_drawdown, max_peak_time, max_trough_time,
        net, positions, weight_sums, rebalances, cash_rebalances, held_rebalances, last_selection,
        selected_count, hedge_fill_count, hedge_realized, hedge_funding, hedge_mae, hedge_bars_open,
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
            start=first_test,
            end=length,
            anchor=anchor_at,
            params_at=params_at,
            detailed=True,
            composite_weights_at=(
                composite_weights_at if composite_score is not None else None
            ),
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
                    sum(times[low] <= fill.fill_time <= times[high] for fill in simulation.fills),
                    bars_per_year,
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
