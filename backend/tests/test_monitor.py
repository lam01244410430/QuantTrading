import asyncio
import copy
import random
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_EVEN
from os import environ
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import insert, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from backend import auth, bots, market, monitor, trading
from backend.alpha_study import _forward_returns, _spearman
from backend.composite import _time_series_scores_for_bars
from backend.database import (
    admins, backtests, candles, paper_balances, paper_bots, paper_bot_intents, paper_trade_orders,
)
from backend.main import app, session
from backend.metrics import BARS_PER_YEAR
from backend.schemas import Admin, CompositeSignalSpec, RotationRequest

STEP = timedelta(days=1)
ORIGIN = datetime(2024, 1, 1, tzinfo=timezone.utc)
RUN_ID = "monitor-run"


def _spec():
    return CompositeSignalSpec.model_validate({
        "components": [{"feature": "momentum", "period": 5}],
        "weights": ["0.1000"],
        "zscore_bars": 20,
        "entry": "3.00",
        "exit": "0.00",
    })


def _bars(closes):
    result = []
    for index, raw_close in enumerate(closes):
        close = Decimal(str(raw_close))
        open_price = close
        result.append({
            "open_ts": ORIGIN + STEP * index,
            "open": open_price,
            "high": max(open_price, close) + Decimal("1"),
            "low": min(open_price, close) - Decimal("1"),
            "close": close,
            "volume": Decimal("100"),
            "taker_buy_volume": Decimal("50"),
        })
    return result


def _random_bars(count, seed=17):
    rng = random.Random(seed)
    price = 100.0
    closes = []
    for _ in range(count):
        price = max(10, price + rng.uniform(-1, 1))
        closes.append(price)
    return _bars(closes)


def _planted_bars(*, live_direction, horizon=1, count=380):
    bars = _random_bars(count, seed=2401)
    spec = _spec()
    scores = _time_series_scores_for_bars(
        bars, spec.components, [float(weight) for weight in spec.weights], spec.zscore_bars,
    )
    research_start, research_end, live_start = 40, 160, 180
    rng = random.Random(5)
    opens = [Decimal("100")] * count
    for index in range(count - horizon - 1):
        score = scores[index]
        if score is None:
            target = Decimal(str(rng.uniform(-0.5, 0.5))) / Decimal("10000")
        elif research_start <= index < research_end:
            target = Decimal(str(score)) / Decimal("1000")
        elif index >= live_start:
            direction = live_direction
            target = Decimal(str(score)) * Decimal(direction) / Decimal("1000")
        else:
            target = Decimal(str(rng.uniform(-0.5, 0.5))) / Decimal("10000")
        opens[index + horizon + 1] = opens[index + 1] * (Decimal("1") + target)
    for bar, open_price in zip(bars, opens, strict=True):
        bar["open"] = open_price
        bar["high"] = max(open_price, bar["close"]) + Decimal("1")
        bar["low"] = min(open_price, bar["close"]) - Decimal("1")
    return bars, spec, research_start, research_end, live_start


def _run(strategy, start, end, *, horizon=1, research_sharpe="0.0000"):
    request = {
        "walk_forward": {"train_bars": 100},
        "strategy": strategy,
        "allocation_pct": "100",
        "fee_rate": "0",
        "slippage_bps": "0",
        "starting_capital": "1000",
    }
    if strategy == "composite":
        request.pop("strategy")
        request["composite"] = {
            "score": {
                "components": [{"feature": "momentum", "period": 5}],
                "ic_horizon": horizon,
            },
            "zscore_bars": 20,
            "entry": "3.00",
            "exit": "0.00",
        }
    return {
        "status": "succeeded",
        "request": request,
        "result": {
            "walk_forward": {
                "folds": [{"test_start": start, "test_end": end}],
                "out_of_sample_sharpe": research_sharpe,
            },
        },
    }


def _bot(strategy, created_at, *, params=None, signal_spec=None, research_run_id=RUN_ID):
    return {
        "id": uuid4(),
        "research_run_id": research_run_id,
        "strategy": strategy,
        "symbol": "BTCUSDT",
        "interval": "1d",
        "params": params or {"fast": 2, "slow": 4},
        "signal_spec": signal_spec,
        "created_at": created_at,
    }


ROTATION_SYMBOLS = ("BTCUSDT", "ETHUSDT", "BNBUSDT")


def _rotation_spec(*, hedge=False):
    return {
        "symbols": list(ROTATION_SYMBOLS),
        "feature": "momentum",
        "period": 2,
        "direction": "high",
        "top_k": 1,
        "rebalance_bars": 1,
        "weighting": "equal",
        "absolute_filter": False,
        "regime_sma": 3 if hedge else None,
        "composite": None,
        "hedge": {
            "enabled": True,
            "hedge_pct": "0.25",
            "hedge_confirm_bars": 1,
            "hedge_stop_pct": "0.8",
            "hedge_symbol": "BTCUSDT",
            "futures_fee_rate": "0",
        } if hedge else None,
        "enforce_policy_caps": False,
    }


def _rotation_bot(created_at, *, hedge=False, research_run_id=RUN_ID):
    spec = _rotation_spec(hedge=hedge)
    bot = _bot(
        "rotation",
        created_at,
        params={"period": 2, "top_k": 1, "rebalance_bars": 1},
        research_run_id=research_run_id,
    )
    return bot | {"rotation_spec": spec}


def _rotation_run(spec, start, end, *, research_sharpe="0.0000"):
    rotation = RotationRequest.model_validate(spec).model_dump(mode="json")
    start = start.isoformat() if isinstance(start, datetime) else start
    end = end.isoformat() if isinstance(end, datetime) else end
    return {
        "status": "succeeded",
        "request": {
            "symbol": "BTCUSDT",
            "interval": "1d",
            "rotation": rotation,
            "walk_forward": {"train_bars": 20},
            "allocation_pct": "100",
            "fee_rate": "0",
            "slippage_bps": "0",
            "starting_capital": "1000",
        },
        "result": {
            "walk_forward": {
                "folds": [{"test_start": start, "test_end": end}],
                "out_of_sample_sharpe": research_sharpe,
            },
        },
    }


def _rotation_bars(count=100, *, downtrend=False, hedge=False):
    result = {}
    for symbol in ROTATION_SYMBOLS:
        if downtrend:
            closes = {
                "BTCUSDT": [Decimal("150") - Decimal(index) / 10 for index in range(count)],
                "ETHUSDT": [Decimal("120") - Decimal(index) / 2 for index in range(count)],
                "BNBUSDT": [Decimal("100") - Decimal(index) / 4 for index in range(count)],
            }[symbol]
        else:
            closes = {
                "BTCUSDT": [Decimal("100") + Decimal(index) / 2 for index in range(count)],
                "ETHUSDT": [Decimal("50") + Decimal(index) for index in range(count)],
                "BNBUSDT": [Decimal("80") + Decimal(index) / 4 for index in range(count)],
            }[symbol]
        rows = []
        for index, close in enumerate(closes):
            open_price = closes[index - 1] if index else close
            row = {
                "open_ts": ORIGIN + STEP * index,
                "open": open_price,
                "high": max(open_price, close) + Decimal("1"),
                "low": min(open_price, close) - Decimal("1"),
                "close": close,
                "volume": Decimal("100"),
                "taker_buy_volume": Decimal("50"),
            }
            if hedge:
                row["funding"] = []
            rows.append(row)
        result[symbol] = rows
    return result


def _rotation_regime_bars(count=45):
    result = {symbol: [] for symbol in ROTATION_SYMBOLS}
    closes_by_symbol = {symbol: [] for symbol in ROTATION_SYMBOLS}
    for index in range(count):
        if index < 8:
            btc = Decimal("100") + 2 * index
            eth = Decimal("50") + 2 * index
            bnb = Decimal("80") + index
        elif index < 18:
            btc = Decimal("108") - 5 * (index - 8)
            eth = Decimal("60") - 4 * (index - 8)
            bnb = Decimal("85") - 2 * (index - 8)
        else:
            btc = Decimal("63") + 5 * (index - 18)
            eth = Decimal("20") + 3 * (index - 18)
            bnb = Decimal("65") + 2 * (index - 18)
        closes_by_symbol["BTCUSDT"].append(btc)
        closes_by_symbol["ETHUSDT"].append(eth)
        closes_by_symbol["BNBUSDT"].append(bnb)
    for symbol in ROTATION_SYMBOLS:
        closes = closes_by_symbol[symbol]
        for index, close in enumerate(closes):
            open_price = closes[index - 1] if index else close
            result[symbol].append({
                "open_ts": ORIGIN + STEP * index,
                "open": open_price,
                "high": max(open_price, close) + Decimal("1"),
                "low": min(open_price, close) - Decimal("1"),
                "close": close,
                "volume": Decimal("100"),
                "taker_buy_volume": Decimal("50"),
                "funding": [],
            })
    return result


def _runtime_rotation_shadow_intents(bot, bars):
    aligned = monitor.align(bars)
    clock = aligned[bot["symbol"]]
    interval = monitor.INTERVALS[bot["interval"]]
    first_live_open = monitor._floor_utc(bot["created_at"], interval)
    live = [row for row in clock if row["open_ts"] >= first_live_open][-monitor.MONITOR_MAX_LIVE_BARS:]
    start = next(
        index for index, row in enumerate(clock)
        if row["open_ts"] == live[0]["open_ts"]
    )
    rebalance_bars = bot["params"]["rebalance_bars"]
    offset = int((live[0]["open_ts"] - first_live_open).total_seconds() // interval.total_seconds()) % rebalance_bars
    shift = (rebalance_bars - offset) % rebalance_bars
    spec = RotationRequest.model_validate({
        **bot["rotation_spec"],
        "period": bot["params"]["period"],
        "top_k": bot["params"]["top_k"],
        "rebalance_bars": rebalance_bars,
    })
    expected = monitor._runtime_rotation_spot_expected(
        aligned,
        clock,
        spec,
        bot["params"],
        [],
        start=start,
        first_rebalance=start + shift,
        interval=bot["interval"],
        total_budget=Decimal("1000"),
        fee_rate=monitor.FEE_RATE,
    )
    return [
        {
            "open_ts": timestamp,
            "action": action,
            "symbol": symbol,
            "market": market.MARKET,
            "detail": "rotation",
            "status": "placed",
        }
        for timestamp, action, symbol, _leg in expected
    ]


def _assert_gated(result, status):
    assert result.status == status
    assert result.reasons == []
    for name in (
        "live_start", "live_bars", "gap", "live_return_pct", "live_sharpe", "research_sharpe",
        "sharpe_z", "live_fills", "live_ic", "research_ic", "ic_z", "ic_pairs", "ic_horizon",
        "decisions_matched", "decisions_missed", "decisions_extra", "hedge_actions", "risk_exits",
    ):
        assert getattr(result, name) is None
    assert result.differences == []


@pytest.mark.parametrize("strategy,run,linked,status", [
    ("sma_cross", None, RUN_ID, "no_research"),
    ("sma_cross", "valid", None, "no_research"),
    ("consensus", "valid", RUN_ID, "no_research"),
])
def test_missing_deleted_and_consensus_research_are_gated(strategy, run, linked, status):
    bars = _random_bars(100)
    actual_run = _run("sma_cross", bars[5]["open_ts"], bars[20]["open_ts"]) if run == "valid" else run
    bot = _bot(strategy, bars[30]["open_ts"], research_run_id=linked)
    _assert_gated(monitor.compute_monitor(bot, actual_run, bars, bars, []), status)


def test_rotation_monitor_without_research_is_no_research():
    bars = _random_bars(100)
    bot = _rotation_bot(bars[30]["open_ts"], research_run_id=None)
    _assert_gated(monitor.compute_monitor(bot, None, bars, bars, []), "no_research")


def test_rotation_alignment_gap_flags_missing_non_clock_live_candle():
    bars = _rotation_bars(60)
    bars["ETHUSDT"] = [
        row for index, row in enumerate(bars["ETHUSDT"]) if index != 20
    ]
    spec = _rotation_spec()
    bot = _rotation_bot(ORIGIN + STEP * 20)
    run = _rotation_run(spec, bars["BTCUSDT"][5]["open_ts"], bars["BTCUSDT"][15]["open_ts"])

    intents = _runtime_rotation_shadow_intents(bot, bars)
    result = monitor.compute_monitor(bot, run, bars, bars["BTCUSDT"], intents[1:])

    assert result.gap is True
    assert result.live_start == int(bars["BTCUSDT"][21]["open_ts"].timestamp())
    assert result.live_bars == len(bars["BTCUSDT"]) - 21
    assert result.decisions_missed == 1
    assert result.decisions_extra == 0
    assert result.differences[0].time == int(bars["BTCUSDT"][23]["open_ts"].timestamp())


def test_rotation_capped_aligned_history_does_not_flag_gap(monkeypatch):
    bars = _rotation_bars(60)
    monkeypatch.setattr(monitor, "MONITOR_MAX_LIVE_BARS", 10)
    spec = _rotation_spec()
    bot = _rotation_bot(ORIGIN + STEP * 20)
    run = _rotation_run(spec, bars["BTCUSDT"][5]["open_ts"], bars["BTCUSDT"][15]["open_ts"])

    result = monitor.compute_monitor(bot, run, bars, bars["BTCUSDT"], [])

    assert result.gap is False
    assert result.live_start == int(bars["BTCUSDT"][-10]["open_ts"].timestamp())
    assert result.live_bars == 10


def test_rotation_missing_buy_reports_the_symbol_and_spot_leg():
    bars = _rotation_bars()
    spec = _rotation_spec()
    bot = _rotation_bot(ORIGIN + STEP * 20)
    run = _rotation_run(spec, bars["BTCUSDT"][5]["open_ts"], bars["BTCUSDT"][15]["open_ts"])

    intents = _runtime_rotation_shadow_intents(bot, bars)
    result = monitor.compute_monitor(bot, run, bars, bars["BTCUSDT"], intents[1:])

    assert result.decisions_missed == 1
    assert result.decisions_extra == 0
    assert len(result.differences) == 1
    assert result.differences[0].expected == "BUY"
    assert result.differences[0].actual is None
    assert result.differences[0].symbol == "ETHUSDT"
    assert result.differences[0].leg == "spot"


def test_rotation_extra_hedge_intent_is_reported_as_hedge_leg():
    bars = _rotation_bars(hedge=True)
    spec = _rotation_spec(hedge=True)
    bot = _rotation_bot(ORIGIN + STEP * 20, hedge=True)
    run = _rotation_run(spec, bars["BTCUSDT"][5]["open_ts"], bars["BTCUSDT"][15]["open_ts"])
    baseline = monitor.compute_monitor(bot, run, bars, bars["BTCUSDT"], [])
    assert baseline.hedge_actions == 0
    strategy_intents = _runtime_rotation_shadow_intents(bot, bars)
    extra_time = bars["BTCUSDT"][-2]["open_ts"]

    result = monitor.compute_monitor(
        bot,
        run,
        bars,
        bars["BTCUSDT"],
        strategy_intents + [{
            "open_ts": extra_time,
            "action": "SELL",
            "symbol": "BTCUSDT",
            "market": bots.HEDGE_MARKET,
            "detail": bots.HEDGE_OPEN_DETAIL,
            "status": "placed",
        }],
    )

    assert result.decisions_missed == 0
    assert result.decisions_extra == 1
    assert result.hedge_actions == 1
    assert any(
        difference.expected is None
        and difference.actual == "SELL"
        and difference.symbol == "BTCUSDT"
        and difference.leg == "hedge"
        for difference in result.differences
    )


def test_rotation_without_hedge_has_null_hedge_action_count():
    bars = _rotation_bars()
    spec = _rotation_spec()
    bot = _rotation_bot(ORIGIN + STEP * 20)
    run = _rotation_run(spec, bars["BTCUSDT"][5]["open_ts"], bars["BTCUSDT"][15]["open_ts"])
    result = monitor.compute_monitor(bot, run, bars, bars["BTCUSDT"], [])
    assert result.hedge_actions is None


def test_rotation_sharpe_decay_uses_shadow_equity():
    bars = _rotation_bars(downtrend=True)
    spec = _rotation_spec()
    bot = _rotation_bot(ORIGIN + STEP * 20)
    run = _rotation_run(
        spec,
        bars["BTCUSDT"][5]["open_ts"],
        bars["BTCUSDT"][15]["open_ts"],
        research_sharpe="10.0000",
    )

    result = monitor.compute_monitor(bot, run, bars, bars["BTCUSDT"], [])

    assert result.live_bars >= 30
    assert Decimal(result.live_return_pct) < 0
    assert result.status == "decay"
    assert "sharpe" in result.reasons


def test_rotation_shadow_uses_exchange_filled_quantity(monkeypatch):
    bars = _rotation_bars(8)
    spec = RotationRequest.model_validate(_rotation_spec())
    clock = bars["BTCUSDT"]
    captured = {}

    def selection(*_args, **_kwargs):
        return {}, set(spec.symbols), None

    def overlay(_spec, _params, _series, positions, weights, _budget, _interval, required_latest=None):
        captured.update(positions)
        return weights, None

    monkeypatch.setattr(monitor, "rotation_selection", selection)
    monkeypatch.setattr(monitor, "_rotation_risk_overlay", overlay)
    monitor._runtime_rotation_spot_expected(
        bars,
        clock,
        spec,
        {"period": 20, "top_k": 2, "rebalance_bars": 1},
        [{
            "open_ts": clock[1]["open_ts"], "action": "BUY", "symbol": "BTCUSDT",
            "detail": "rotation", "status": "placed", "exchange_filled_quantity": Decimal("2"),
        }],
        start=2,
        first_rebalance=2,
        interval="1d",
        total_budget=Decimal("1000"),
        fee_rate=monitor.FEE_RATE,
    )

    assert captured["BTCUSDT"] == Decimal("2")


def test_rotation_monitor_warmup_tracks_model_lookback():
    spec = RotationRequest.model_validate(_rotation_spec(hedge=True))
    assert monitor.rotation_monitor_warmup_bars(spec, {"period": 2}) == 4
    assert monitor.rotation_monitor_warmup_bars(spec, {"period": 9}) == 10

    inverse = _rotation_spec()
    inverse["weighting"] = "inverse_volatility"
    assert monitor.rotation_monitor_warmup_bars(
        RotationRequest.model_validate(inverse), {"period": 2},
    ) == monitor.ATR_PERIOD + 2

    symbols = list(market.SYMBOLS[:8])
    risk = _rotation_spec() | {
        "symbols": symbols,
        "enforce_policy_caps": True,
        "allocation": "mean_variance",
        "risk_aversion": 5,
        "risk_gate": {"var_limit": 0.03, "cvar_limit": 0.03, "stress_limit": 0.12},
    }
    assert monitor.rotation_monitor_warmup_bars(
        RotationRequest.model_validate(risk), {"period": 2},
    ) == 251


def test_rotation_monitor_preserves_rebalance_phase_when_window_slides(monkeypatch):
    bars = _rotation_bars(100)
    for index, row in enumerate(bars["ETHUSDT"]):
        close = Decimal("50") + Decimal(min(index, 70)) / 2
        previous_close = Decimal("50") + Decimal(min(index - 1, 70)) / 2 if index else close
        row.update(
            open=previous_close,
            close=close,
            high=max(previous_close, close) + Decimal("1"),
            low=min(previous_close, close) - Decimal("1"),
        )
    for index, row in enumerate(bars["BNBUSDT"]):
        close = Decimal("80") if index < 71 else Decimal("100") + Decimal(index - 71)
        previous_close = Decimal("80") if index <= 71 else Decimal("100") + Decimal(index - 72)
        row.update(
            open=previous_close,
            close=close,
            high=max(previous_close, close) + Decimal("1"),
            low=min(previous_close, close) - Decimal("1"),
        )
    def btc_close(index):
        return (
            Decimal("100") - Decimal(index) / 10
            if index <= 70
            else Decimal("100") + Decimal(index - 71)
        )

    for index, row in enumerate(bars["BTCUSDT"]):
        close = btc_close(index)
        previous_close = btc_close(index - 1) if index else close
        row.update(
            open=previous_close,
            close=close,
            high=max(previous_close, close) + Decimal("1"),
            low=min(previous_close, close) - Decimal("1"),
        )
    monkeypatch.setattr(monitor, "MONITOR_MAX_LIVE_BARS", 30)
    spec = _rotation_spec()
    spec["rebalance_bars"] = 3
    spec["regime_sma"] = 3
    params = {"period": 2, "top_k": 1, "rebalance_bars": 3}
    bot = _bot("rotation", ORIGIN + STEP * 20, params=params) | {"rotation_spec": spec}
    run = _rotation_run(spec, bars["BTCUSDT"][0]["open_ts"], bars["BTCUSDT"][-1]["open_ts"])
    intents = _runtime_rotation_shadow_intents(bot, bars)

    expected_signal_time = int(bars["BTCUSDT"][71]["open_ts"].timestamp())
    assert any(int(intent["open_ts"].timestamp()) == expected_signal_time for intent in intents)
    result = monitor.compute_monitor(bot, run, bars, bars["BTCUSDT"], intents)
    assert result.decisions_missed == result.decisions_extra == 0


def test_rotation_monitor_passes_tuned_params_at(monkeypatch):
    bars = _rotation_bars(60)
    spec = _rotation_spec()
    bot = _rotation_bot(ORIGIN + STEP * 20)
    bot["params"]["risk_aversion"] = 15
    run = _rotation_run(spec, bars["BTCUSDT"][5]["open_ts"], bars["BTCUSDT"][15]["open_ts"])
    original_simulate_rotation = monitor.simulate_rotation
    observed = {}

    def simulate_rotation_spy(*args, **kwargs):
        observed["params"] = kwargs["params_at"](kwargs["start"])
        return original_simulate_rotation(*args, **kwargs)

    monkeypatch.setattr(monitor, "simulate_rotation", simulate_rotation_spy)
    monitor.compute_monitor(bot, run, bars, bars["BTCUSDT"], [])

    assert observed["params"] == bot["params"]


def test_fewer_than_thirty_live_bars_is_insufficient_data():
    bars = _random_bars(60)
    bot = _bot("sma_cross", bars[31]["open_ts"])
    run = _run("sma_cross", bars[5]["open_ts"], bars[20]["open_ts"])
    result = monitor.compute_monitor(bot, run, bars, bars, [])
    assert result.status == "insufficient_data"
    assert result.live_bars == 29


@pytest.mark.parametrize(("live_direction", "expected_status"), [(-1, "decay"), (1, "ok")])
def test_composite_ic_decay_and_no_decay_twin(live_direction, expected_status):
    bars, spec, research_start, research_end, live_start = _planted_bars(
        live_direction=live_direction,
    )
    bot = _bot("composite", bars[live_start - 1]["open_ts"], signal_spec=spec.model_dump(mode="json"))
    run = _run(
        "composite", bars[research_start]["open_ts"], bars[research_end]["open_ts"],
        horizon=1, research_sharpe="0.0000",
    )
    result = monitor.compute_monitor(bot, run, bars, bars, [])
    assert result.live_ic is not None
    assert result.research_ic is not None
    assert result.ic_pairs >= 30
    if live_direction < 0:
        assert result.status == "decay"
        assert "ic" in result.reasons
        assert Decimal(result.ic_z) < Decimal("-2")
    else:
        assert result.status == expected_status
        assert "ic" not in result.reasons
        assert float(result.research_ic) == pytest.approx(float(result.live_ic), abs=0.03)


def test_sma_sharpe_decay_matches_the_hand_calculation():
    closes = [Decimal(120 - index) for index in range(30)]
    closes.extend(map(Decimal, [90, 89, 90, 92, 95, 99, 102, 104, 70, 60, 55, 52]))
    closes.extend(
        Decimal("50") - Decimal(index) / Decimal("2") + Decimal(index % 3) / Decimal("10")
        for index in range(60)
    )
    bars = _bars(closes)
    bot = _bot("sma_cross", bars[29]["open_ts"], params={"fast": 2, "slow": 4})
    run = _run(
        "sma_cross", bars[5]["open_ts"], bars[20]["open_ts"], research_sharpe="10.0000",
    )
    result = monitor.compute_monitor(bot, run, bars, bars, [])
    assert result.live_bars >= 30
    assert Decimal(result.live_return_pct) < 0
    assert result.status == "decay"
    assert "sharpe" in result.reasons
    live_sharpe = Decimal(result.live_sharpe or "0")
    expected = (live_sharpe - Decimal(result.research_sharpe)) * (
        Decimal(result.live_bars) / Decimal(BARS_PER_YEAR["1d"])
    ).sqrt()
    assert Decimal(result.sharpe_z) == expected.quantize(Decimal("0.0001"), rounding=ROUND_HALF_EVEN)


def _capture_expected(monkeypatch, bot, run, bars):
    captured = []
    original = monitor.simulate_coin

    def simulate_with_recording(simulation_bars, **kwargs):
        decide_at = kwargs["decide_at"]

        def record(index, position_open):
            action = decide_at(index, position_open)
            if action is not None:
                captured.append((simulation_bars[index]["open_ts"], action))
            return action

        kwargs["decide_at"] = record
        return original(simulation_bars, **kwargs)

    monkeypatch.setattr(monitor, "simulate_coin", simulate_with_recording)
    return captured


def _swing_bars():
    closes = [Decimal(120 - index) for index in range(30)]
    closes.extend(map(Decimal, [90, 89, 90, 92, 95, 99, 102, 104]))
    closes.extend(map(Decimal, [70, 60, 55, 52, 50, 49, 48, 47]))
    closes.extend(map(Decimal, [48, 50, 52, 54, 56, 58, 60, 62]))
    closes.extend(map(Decimal, [50, 45, 40, 38, 37, 36, 35, 34]))
    closes.extend(Decimal("34") - Decimal(index) / Decimal("4") for index in range(55))
    return _bars(closes)


def test_strategy_intent_parity_excludes_risk_and_off_candle_intents(monkeypatch):
    bars = _swing_bars()
    bot = _bot("sma_cross", bars[29]["open_ts"], params={"fast": 2, "slow": 4})
    run = _run("sma_cross", bars[5]["open_ts"], bars[20]["open_ts"])
    captured = _capture_expected(monkeypatch, bot, run, bars)
    monitor.compute_monitor(bot, run, bars, bars, [])
    expected = list(captured)
    assert expected
    expected_times = {timestamp for timestamp, _ in expected}
    spurious_time = next(
        bar["open_ts"] for bar in bars if bar["open_ts"] > bot["created_at"]
        and bar["open_ts"] not in expected_times
    )
    risk_time = bars[-2]["open_ts"]
    strategy_intents = [
        {"open_ts": timestamp, "action": action, "detail": None}
        for timestamp, action in expected
    ]
    ignored_intents = [
        {"open_ts": risk_time, "action": "SELL", "detail": "stop_loss"},
        {"open_ts": bars[-2]["open_ts"], "action": "SELL", "detail": "btc_guard"},
        {"open_ts": bars[-2]["open_ts"] + timedelta(hours=1), "action": "BUY", "detail": None},
    ]

    captured.clear()
    matched = monitor.compute_monitor(bot, run, bars, bars, strategy_intents + ignored_intents)
    assert matched.decisions_matched == len(expected)
    assert matched.decisions_missed == matched.decisions_extra == 0
    assert matched.risk_exits == 2

    captured.clear()
    missing_intents = strategy_intents[1:] + ignored_intents
    missed = monitor.compute_monitor(bot, run, bars, bars, missing_intents)
    missing_time, missing_action = expected[0]
    assert missed.decisions_missed == 1
    assert missed.decisions_extra == 0
    assert any(
        difference.time == int(missing_time.timestamp())
        and difference.expected == missing_action and difference.actual is None
        for difference in missed.differences
    )

    captured.clear()
    extra = monitor.compute_monitor(
        bot,
        run,
        bars,
        bars,
        strategy_intents + ignored_intents + [
            {"open_ts": spurious_time, "action": "BUY", "detail": None},
        ],
    )
    assert extra.decisions_missed == 0
    assert extra.decisions_extra == 1
    assert extra.risk_exits == 2
    assert len(extra.differences) <= 10


def test_exchange_filled_and_rejected_intents_count_as_strategy_decisions(monkeypatch):
    bars = _swing_bars()
    bot = _bot("sma_cross", bars[29]["open_ts"], params={"fast": 2, "slow": 4})
    run = _run("sma_cross", bars[5]["open_ts"], bars[20]["open_ts"])
    captured = _capture_expected(monkeypatch, bot, run, bars)
    monitor.compute_monitor(bot, run, bars, bars, [])
    expected = list(captured)
    assert len(expected) >= 2

    intents = []
    for index, (timestamp, action) in enumerate(expected):
        detail = "exchange" if index == 0 else "insufficient_balance" if index == 1 else None
        status = "placed" if index == 0 else "rejected" if index == 1 else "pending"
        intents.append({
            "open_ts": timestamp,
            "action": action,
            "detail": detail,
            "status": status,
        })

    result = monitor.compute_monitor(bot, run, bars, bars, intents)

    assert result.decisions_matched == len(expected)
    assert result.decisions_missed == 0
    assert result.decisions_extra == 0


@pytest.mark.parametrize("created_at", [ORIGIN - STEP, ORIGIN + STEP * 38])
def test_newest_live_bar_strategy_intent_is_not_counted(created_at):
    bars = _bars([Decimal("100")] * 39 + [Decimal("110")])
    bot = _bot("sma_cross", created_at, params={"fast": 2, "slow": 4})
    run = _run("sma_cross", bars[5]["open_ts"], bars[20]["open_ts"])
    values = monitor.indicators("sma_cross", bot["params"], [bar["close"] for bar in bars])
    action = monitor.decide("sma_cross", bot["params"], values[-1], bars[-1]["close"], False)
    assert action == "BUY"

    result = monitor.compute_monitor(
        bot,
        run,
        bars,
        bars,
        [{"open_ts": bars[-1]["open_ts"], "action": action, "detail": None}],
    )

    assert result.decisions_matched == 0
    assert result.decisions_missed == 0
    assert result.decisions_extra == 0
    assert result.risk_exits == 0
    assert result.differences == []


def test_mid_candle_creation_includes_first_decision_candle_in_shadow(monkeypatch):
    bars = _bars([Decimal("100")] * 38 + [Decimal("110")] * 5)
    first_live = bars[38]["open_ts"]
    bot = _bot("sma_cross", first_live + timedelta(hours=12), params={"fast": 2, "slow": 4})
    run = _run("sma_cross", bars[5]["open_ts"], bars[20]["open_ts"])
    captured = _capture_expected(monkeypatch, bot, run, bars)
    result = monitor.compute_monitor(
        bot,
        run,
        bars,
        bars,
        [{"open_ts": first_live, "action": "BUY", "detail": None}],
    )

    assert (first_live, "BUY") in captured
    assert result.live_start == int(first_live.timestamp())
    assert result.live_bars == len(bars) - 38
    assert result.live_fills == 1
    assert result.decisions_matched == 1
    assert result.decisions_missed == 0
    assert result.decisions_extra == 0


def test_live_ic_uses_only_defined_forward_targets_and_research_is_bounded():
    bars, spec, research_start, research_end, live_start = _planted_bars(live_direction=1)
    bot = _bot("composite", bars[live_start - 1]["open_ts"], signal_spec=spec.model_dump(mode="json"))
    run = _run(
        "composite", bars[research_start]["open_ts"], bars[research_end]["open_ts"],
        horizon=1,
    )
    baseline = monitor.compute_monitor(bot, run, bars, bars, [])
    assert baseline.live_ic is not None and baseline.research_ic is not None
    changed_live = copy.deepcopy(bars)
    last_defined_signal = len(changed_live) - 1 - 1 - 1
    for row in changed_live[last_defined_signal + 1:]:
        row["close"] = Decimal("9000")
        row["high"] = max(row["open"], row["close"]) + Decimal("1")
        row["low"] = min(row["open"], row["close"]) - Decimal("1")
    changed = monitor.compute_monitor(bot, run, changed_live, changed_live, [])
    assert changed.live_ic == baseline.live_ic

    changed_research = copy.deepcopy(bars)
    for row in changed_research[research_end + 1:]:
        row["open"] = Decimal("1") if row["open"] > 1 else Decimal("10000")
        row["close"] = Decimal("1") if row["close"] > 1 else Decimal("10000")
        row["high"] = max(row["open"], row["close"]) + Decimal("1")
        row["low"] = min(row["open"], row["close"]) - Decimal("1")
    bounded = monitor.compute_monitor(bot, run, bars, changed_research, [])
    assert bounded.research_ic == baseline.research_ic


def test_ic_overlap_correction_uses_live_pairs_divided_by_horizon():
    bars = _random_bars(360, seed=99)
    spec = _spec()
    bot = _bot("composite", bars[179]["open_ts"], signal_spec=spec.model_dump(mode="json"))
    run = _run("composite", bars[30]["open_ts"], bars[150]["open_ts"], horizon=4)
    result = monitor.compute_monitor(bot, run, bars, bars, [])
    assert result.live_ic is not None and result.research_ic is not None
    assert result.ic_pairs >= 30
    live_scores = monitor._composite_scores(bars, spec)
    live_targets = _forward_returns(bars, result.ic_horizon)
    live_pairs = [
        (live_scores[index], live_targets[index])
        for index in range(179, len(bars))
        if live_scores[index] is not None and live_targets[index] is not None
    ]
    research_bars = bars[:151]
    research_scores = monitor._composite_scores(research_bars, spec)
    research_targets = _forward_returns(research_bars, result.ic_horizon)
    research_pairs = [
        (research_scores[index], research_targets[index])
        for index in range(30, len(research_bars))
        if research_scores[index] is not None and research_targets[index] is not None
    ]
    live_ic = _spearman(
        [score for score, _ in live_pairs], [target for _, target in live_pairs],
    )
    research_ic = _spearman(
        [score for score, _ in research_pairs], [target for _, target in research_pairs],
    )
    expected = Decimal(str(live_ic - research_ic)) * (
        Decimal(result.ic_pairs) / Decimal(result.ic_horizon)
    ).sqrt()
    assert Decimal(result.ic_z) == expected.quantize(Decimal("0.0001"), rounding=ROUND_HALF_EVEN)


def test_newest_gap_free_live_run_is_used_and_gap_is_reported():
    bars = _random_bars(140, seed=31)
    del bars[60]
    bot = _bot("sma_cross", ORIGIN + STEP * 19)
    run = _run("sma_cross", bars[5]["open_ts"], bars[15]["open_ts"])
    result = monitor.compute_monitor(bot, run, bars, bars, [])
    expected_live = [bar for bar in bars if bar["open_ts"] >= bot["created_at"]]
    gap_index = next(
        index for index in range(1, len(expected_live))
        if expected_live[index]["open_ts"] - expected_live[index - 1]["open_ts"] != STEP
    )
    newest = expected_live[gap_index:]
    assert result.gap is True
    assert result.live_bars == len(newest)
    assert result.live_start == int(newest[0]["open_ts"].timestamp())


@pytest.mark.skipif(not environ.get("QT_TEST_API_URL"), reason="requires the Compose backend")
def test_monitor_api_is_owner_scoped_and_read_only(replay_database, monkeypatch):
    owner = environ["QT_ADMIN_USERNAME"]
    other = f"monitor_other_{uuid4().hex[:8]}"
    owned_id, other_id, missing_id = uuid4(), uuid4(), uuid4()
    research_id = uuid4()
    bars = _bars([Decimal("100")] * 38 + [Decimal("110")] * 5)
    first_live = bars[38]["open_ts"]
    created_at = first_live + timedelta(hours=12)

    async def scenario():
        engine = create_async_engine(replay_database, poolclass=NullPool)

        async def snapshot():
            async with engine.connect() as connection:
                snapshots = []
                for table in (paper_bots, paper_bot_intents, paper_trade_orders):
                    result = await connection.execute(
                        select(table).order_by(*table.primary_key.columns),
                    )
                    snapshots.append([dict(row) for row in result.mappings()])
                return tuple(snapshots)

        try:
            async with engine.begin() as connection:
                await connection.execute(pg_insert(admins).values([
                    {"username": owner, "password_hash": "test"},
                    {"username": other, "password_hash": "test"},
                ]).on_conflict_do_nothing())
                await connection.execute(insert(backtests).values(
                    id=research_id,
                    username=owner,
                    status="succeeded",
                    request={
                        "walk_forward": {"train_bars": 100},
                        "strategy": "sma_cross",
                        "allocation_pct": "100",
                        "fee_rate": "0",
                        "slippage_bps": "0",
                        "starting_capital": "1000",
                    },
                    result={"walk_forward": {
                        "folds": [{
                            "test_start": bars[5]["open_ts"].isoformat(),
                            "test_end": bars[20]["open_ts"].isoformat(),
                        }],
                        "out_of_sample_sharpe": "0.0000",
                    }},
                ))
                await connection.execute(insert(paper_bots), [
                    {
                        "id": owned_id, "username": owner, "name": "Owned monitor test",
                        "symbol": "BTCUSDT", "interval": "1d", "strategy": "sma_cross",
                        "params": {"fast": 2, "slow": 4}, "order_notional_usdt": Decimal("100"),
                        "status": "stopped", "created_at": created_at, "research_run_id": research_id,
                    },
                    {
                        "id": other_id, "username": other, "name": "Other monitor test",
                        "symbol": "BTCUSDT", "interval": "1d", "strategy": "sma_cross",
                        "params": {"fast": 2, "slow": 4}, "order_notional_usdt": Decimal("100"),
                        "status": "stopped", "created_at": ORIGIN, "research_run_id": None,
                    },
                ])
                await connection.execute(insert(candles), [
                    {
                        **bar,
                        "exchange": market.EXCHANGE,
                        "market": market.MARKET,
                        "symbol": "BTCUSDT",
                        "timeframe": "1d",
                        "is_closed": True,
                        "signal": 0,
                    }
                    for bar in bars
                ])
                await connection.execute(insert(paper_bot_intents).values(
                    id=uuid4(),
                    bot_id=owned_id,
                    exchange=market.EXCHANGE,
                    market=market.MARKET,
                    symbol="BTCUSDT",
                    timeframe="1d",
                    open_ts=first_live,
                    action="BUY",
                    status="placed",
                    detail="exchange",
                ))
            before = await snapshot()
            monkeypatch.setattr(app.state, "engine", engine, raising=False)
            monkeypatch.setitem(
                app.dependency_overrides,
                session,
                lambda: auth.Session(id="monitor-test", admin=Admin(username=owner)),
            )
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test",
            ) as client:
                owned = await client.get(f"/api/v1/paper/bots/{owned_id}/monitor")
                other_response = await client.get(f"/api/v1/paper/bots/{other_id}/monitor")
                missing = await client.get(f"/api/v1/paper/bots/{missing_id}/monitor")
            assert owned.status_code == 200
            assert owned.json()["live_start"] == int(first_live.timestamp())
            assert owned.json()["decisions_matched"] == 1
            assert owned.json()["live_fills"] == 1
            assert other_response.status_code == missing.status_code == 404
            after = await snapshot()
            return before, after
        finally:
            await engine.dispose()

    before, after = asyncio.run(scenario())
    assert before == after
    assert (len(after[0]), len(after[1]), len(after[2])) == (2, 1, 0)


def _database_candle(symbol, row, timeframe="1d"):
    return {
        "exchange": market.EXCHANGE,
        "market": market.MARKET,
        "symbol": symbol,
        "timeframe": timeframe,
        "open_ts": row["open_ts"],
        "is_closed": True,
        "signal": 0,
        "open": row["open"],
        "high": row["high"],
        "low": row["low"],
        "close": row["close"],
        "volume": row["volume"],
        "taker_buy_volume": row["taker_buy_volume"],
    }


@pytest.mark.skipif(not environ.get("QT_TEST_API_URL"), reason="requires the Compose backend")
def test_rotation_monitor_matches_real_bot_decisions_and_hedge_lifecycle(replay_database, monkeypatch):
    owner = f"monitor_rotation_{uuid4().hex[:8]}"
    bot_id, research_id = uuid4(), uuid4()
    spec = _rotation_spec(hedge=True)
    attached_symbols = []
    original_attach_funding = monitor.attach_funding

    async def attach_funding_spy(connection, symbol, interval, rows):
        attached_symbols.append(symbol)
        return await original_attach_funding(connection, symbol, interval, rows)

    monkeypatch.setattr(monitor, "attach_funding", attach_funding_spy)
    series = _rotation_regime_bars()
    live_start_index = 5
    created_at = series["BTCUSDT"][live_start_index]["open_ts"]
    run = _rotation_run(
        spec,
        series["BTCUSDT"][0]["open_ts"],
        series["BTCUSDT"][-1]["open_ts"],
    )

    async def scenario():
        engine = create_async_engine(replay_database, poolclass=NullPool)
        try:
            async with engine.begin() as connection:
                await connection.execute(insert(admins).values(username=owner, password_hash="test"))
                await connection.execute(insert(backtests).values(
                    id=research_id,
                    username=owner,
                    status="succeeded",
                    request=run["request"],
                    result=run["result"],
                ))
                await connection.execute(insert(paper_bots).values(
                    id=bot_id,
                    username=owner,
                    name="Rotation monitor parity",
                    symbol="BTCUSDT",
                    interval="1d",
                    strategy="rotation",
                    rotation_spec=spec,
                    params={"period": 2, "top_k": 1, "rebalance_bars": 1},
                    order_notional_usdt=Decimal("1000"),
                    position_qty=Decimal("0"),
                    status="running",
                    venue="paper",
                    created_at=created_at,
                    research_run_id=research_id,
                    last_candle_open_ts=series["BTCUSDT"][live_start_index - 1]["open_ts"],
                    state={"positions": {}, "target": {}},
                ))
                await connection.execute(insert(paper_balances), [
                    {"username": owner, "asset": market.QUOTE_ASSET, "free": Decimal("100000"), "locked": Decimal("0")},
                    *[
                        {
                            "username": owner,
                            "asset": market.base_asset(symbol),
                            "free": Decimal("0"),
                            "locked": Decimal("0"),
                        }
                        for symbol in ROTATION_SYMBOLS
                    ],
                ])
                await connection.execute(insert(candles), [
                    _database_candle(symbol, series[symbol][index])
                    for symbol in ROTATION_SYMBOLS
                    for index in range(live_start_index)
                ])

            for index in range(live_start_index, len(series["BTCUSDT"])):
                now = series["BTCUSDT"][index]["open_ts"] + STEP
                prices = {
                    symbol: series[symbol][index]["close"]
                    for symbol in ROTATION_SYMBOLS
                }
                async with engine.begin() as connection:
                    await connection.execute(insert(candles), [
                        *[
                            _database_candle(symbol, series[symbol][index])
                            for symbol in ROTATION_SYMBOLS
                        ],
                        *[
                            _database_candle(symbol, {
                                **series[symbol][index],
                                "open_ts": now,
                            }, "1m")
                            for symbol in ROTATION_SYMBOLS
                        ],
                    ])
                    await bots.decide(connection, bot_id, now)
                books = trading.Books(books={
                    symbol: {
                        "bids": [(prices[symbol], Decimal("10000"))],
                        "asks": [(prices[symbol], Decimal("10000"))],
                    }
                    for symbol in ROTATION_SYMBOLS
                })
                for _ in range(3):
                    await bots.execute_intents(engine, now, books=books)
                    async with engine.connect() as connection:
                        pending_intent = await connection.scalar(select(paper_bot_intents.c.id).where(
                            paper_bot_intents.c.bot_id == bot_id,
                            paper_bot_intents.c.status == "pending",
                        ).limit(1))
                    if pending_intent is None:
                        break
                assert pending_intent is None

            result = await monitor.bot_monitor(engine, owner, bot_id)
            async with engine.connect() as connection:
                intents = (await connection.execute(select(
                    paper_bot_intents.c.action,
                    paper_bot_intents.c.detail,
                    paper_bot_intents.c.market,
                    paper_bot_intents.c.symbol,
                    paper_bot_intents.c.open_ts,
                    paper_bot_intents.c.status,
                ).where(paper_bot_intents.c.bot_id == bot_id))).mappings().all()
            return result, intents
        finally:
            await engine.dispose()

    result, intents = asyncio.run(scenario())

    assert result.status != "unsupported"
    assert attached_symbols == ["BTCUSDT"]
    assert result.decisions_missed == result.decisions_extra == 0
    assert result.decisions_matched > 0
    assert result.hedge_actions is not None and result.hedge_actions >= 1
    assert {
        intent["detail"] for intent in intents if intent["market"] == bots.HEDGE_MARKET
    } >= {bots.HEDGE_OPEN_DETAIL, bots.HEDGE_CLOSE_DETAIL}
    assert {intent["action"] for intent in intents if intent["detail"] == "rotation"} >= {"BUY", "SELL"}


@pytest.mark.skipif(not environ.get("QT_TEST_API_URL"), reason="requires the Compose backend")
def test_rotation_monitor_api_is_owner_scoped(replay_database, monkeypatch):
    owner = f"monitor_rotation_api_{uuid4().hex[:8]}"
    other = f"monitor_rotation_other_{uuid4().hex[:8]}"
    owned_id, other_id, missing_id, research_id = (uuid4() for _ in range(4))
    spec = _rotation_spec()
    series = _rotation_bars(40)
    created_at = series["BTCUSDT"][5]["open_ts"]
    run = _rotation_run(
        spec,
        series["BTCUSDT"][0]["open_ts"],
        series["BTCUSDT"][-1]["open_ts"],
    )

    async def scenario():
        engine = create_async_engine(replay_database, poolclass=NullPool)
        try:
            async with engine.begin() as connection:
                await connection.execute(insert(admins), [
                    {"username": owner, "password_hash": "test"},
                    {"username": other, "password_hash": "test"},
                ])
                await connection.execute(insert(backtests).values(
                    id=research_id,
                    username=owner,
                    status="succeeded",
                    request=run["request"],
                    result=run["result"],
                ))
                await connection.execute(insert(paper_bots), [
                    {
                        "id": owned_id,
                        "username": owner,
                        "name": "Owned rotation monitor",
                        "symbol": "BTCUSDT",
                        "interval": "1d",
                        "strategy": "rotation",
                        "rotation_spec": spec,
                        "params": {"period": 2, "top_k": 1, "rebalance_bars": 1},
                        "order_notional_usdt": Decimal("100"),
                        "status": "stopped",
                        "created_at": created_at,
                        "research_run_id": research_id,
                    },
                    {
                        "id": other_id,
                        "username": other,
                        "name": "Other rotation monitor",
                        "symbol": "BTCUSDT",
                        "interval": "1d",
                        "strategy": "rotation",
                        "rotation_spec": spec,
                        "params": {"period": 2, "top_k": 1, "rebalance_bars": 1},
                        "order_notional_usdt": Decimal("100"),
                        "status": "stopped",
                        "created_at": created_at,
                        "research_run_id": None,
                    },
                ])
                await connection.execute(insert(candles), [
                    _database_candle(symbol, series[symbol][index])
                    for symbol in ROTATION_SYMBOLS
                    for index in range(40)
                ])
            monkeypatch.setattr(app.state, "engine", engine, raising=False)
            monkeypatch.setitem(
                app.dependency_overrides,
                session,
                lambda: auth.Session(id="rotation-monitor-test", admin=Admin(username=owner)),
            )
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test",
            ) as client:
                owned = await client.get(f"/api/v1/paper/bots/{owned_id}/monitor")
                other_response = await client.get(f"/api/v1/paper/bots/{other_id}/monitor")
                missing = await client.get(f"/api/v1/paper/bots/{missing_id}/monitor")
            return owned, other_response, missing
        finally:
            await engine.dispose()

    owned, other_response, missing = asyncio.run(scenario())
    assert owned.status_code == 200
    assert owned.json()["status"] != "unsupported"
    assert other_response.status_code == missing.status_code == 404


@pytest.mark.skipif(not environ.get("QT_TEST_API_URL"), reason="requires the Compose backend")
def test_rotation_monitor_handles_per_symbol_live_start(replay_database, monkeypatch):
    owner = f"monitor_rotation_window_{uuid4().hex[:8]}"
    bot_id, research_id = uuid4(), uuid4()
    spec = _rotation_spec()
    series = _rotation_bars(40)
    created_at = series["BTCUSDT"][5]["open_ts"]
    run = _rotation_run(
        spec,
        series["BTCUSDT"][0]["open_ts"],
        series["BTCUSDT"][-1]["open_ts"],
    )

    async def scenario():
        engine = create_async_engine(replay_database, poolclass=NullPool)
        try:
            async with engine.begin() as connection:
                await connection.execute(insert(admins).values(username=owner, password_hash="test"))
                await connection.execute(insert(backtests).values(
                    id=research_id,
                    username=owner,
                    status="succeeded",
                    request=run["request"],
                    result=run["result"],
                ))
                await connection.execute(insert(paper_bots).values(
                    id=bot_id,
                    username=owner,
                    name="Staggered rotation monitor",
                    symbol="BTCUSDT",
                    interval="1d",
                    strategy="rotation",
                    rotation_spec=spec,
                    params={"period": 2, "top_k": 1, "rebalance_bars": 1},
                    order_notional_usdt=Decimal("100"),
                    status="stopped",
                    created_at=created_at,
                    research_run_id=research_id,
                ))
                await connection.execute(insert(candles), [
                    _database_candle(symbol, row)
                    for symbol in ROTATION_SYMBOLS
                    for index, row in enumerate(series[symbol])
                    if not (symbol == "BTCUSDT" and index == 5)
                ])
            monkeypatch.setattr(app.state, "engine", engine, raising=False)
            monkeypatch.setitem(
                app.dependency_overrides,
                session,
                lambda: auth.Session(
                    id="rotation-monitor-window-test",
                    admin=Admin(username=owner),
                ),
            )
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test",
            ) as client:
                return await client.get(f"/api/v1/paper/bots/{bot_id}/monitor")
        finally:
            await engine.dispose()

    response = asyncio.run(scenario())
    assert response.status_code == 200
    assert response.json()["status"] != "unsupported"
