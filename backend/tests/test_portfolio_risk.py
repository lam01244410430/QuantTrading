"""Synthetic portfolio-risk fixtures."""

# Registration §11: exact tail mass, cash-only, halt latch and restart,
# wrong artifact hash and tampered state, as-of forecast, 51 warm-up closes,
# partial fill, pending BUY, reducing SELL, stale snapshot, unknown positions,
# and retained peak.
# Phase 1 also verifies stress, scale, Kupiec and replay halt execution.

from decimal import Decimal
import math

import numpy as np
import pytest

from backend.portfolio_risk import (
    RiskState, apply_reduce_only, apply_scale, artifact_sha256, drawdown, exceedance,
    kupiec_test, risk_decision, risk_snapshot, var_history_ready, verify_artifact_hash,
    warmup_bars_remaining,
)
from backend.tests.test_rotation_policy_caps import SYMBOLS10, bars, growing, request10, simulate10

BTC = "BTCUSDT"
SYMBOLS = [BTC, "ETHUSDT"]


def test_exact_fractional_tail_mass_and_strict_exceedances():
    losses = np.arange(1, 251) / 1024
    snapshot = risk_snapshot({BTC: 1.0}, -losses[:, None], [BTC])
    assert snapshot["var95"] == 238 / 1024
    assert snapshot["cvar95"] == (sum(range(239, 251)) + 0.5 * 238) / (12.5 * 1024)
    assert snapshot["var99"] == 248 / 1024
    assert snapshot["n_above_var95"] == 12
    assert snapshot["n_above_var99"] == 2
    assert not exceedance(238 / 1024, snapshot["var95"])
    assert exceedance(239 / 1024, snapshot["var95"])


def test_cash_only_has_zero_risk():
    snapshot = risk_snapshot({}, np.full((250, 2), -0.99), SYMBOLS)
    assert snapshot["var95"] == snapshot["cvar95"] == snapshot["worst_stress"] == 0
    assert risk_decision(snapshot)["scale"] == 1


def test_halt_is_latched_and_resume_only_clears_reduce_only():
    state = RiskState(100)
    assert state.update(92) == ["reduce_only"]
    assert state.reduce_only is True
    assert state.update(88, at="2026-01-01T00:00:00Z") == ["halt"]
    assert state.halt_trigger_equity == 88
    assert state.halt_trigger_dd == pytest.approx(0.12)
    assert state.halt_triggered_at == "2026-01-01T00:00:00Z"
    assert state.update(120) == []
    state.approve_resume()
    assert state.reduce_only is False
    assert state.halted is True
    assert state.update(100) == ["reduce_only"]
    assert state.halted is True


def test_halt_survives_restart():
    state = RiskState(100)
    state.update(85, at="2026-01-01")
    restored = RiskState.from_dict(state.to_dict())
    assert restored == state
    assert restored.update(140) == []
    assert restored.halted is True


def test_wrong_artifact_hash_and_tampered_state_are_rejected():
    payload = b'{"risk_aversion":5}'
    assert verify_artifact_hash(payload, artifact_sha256(payload))
    assert not verify_artifact_hash(payload, artifact_sha256(payload + b" "))
    data = RiskState(100).to_dict()
    with pytest.raises(ValueError):
        RiskState.from_dict(data | {"peak_equity": 10})
    with pytest.raises(ValueError):
        RiskState.from_dict({key: value for key, value in data.items() if key != "_sha256"})
    with pytest.raises(ValueError):
        RiskState.from_dict({key: value for key, value in data.items() if key != "halted"})


def test_all_51_signal_bars_before_var_warmup_fail_closed():
    for closes in range(200, 251):
        assert not var_history_ready(closes)
        assert warmup_bars_remaining(closes) == 251 - closes
    assert var_history_ready(251)
    assert warmup_bars_remaining(251) == 0


def test_as_of_forecast_ignores_future_rows_and_uses_last_250():
    returns = np.linspace(-0.05, 0.04, 270)[:, None]
    cutoff = 260
    before = risk_snapshot({BTC: 0.4}, returns[:cutoff], [BTC])
    assert before == risk_snapshot({BTC: 0.4}, returns[10:cutoff], [BTC])
    modified = np.concatenate((returns[:cutoff], -10 * returns[cutoff:], [[0.99]]))
    assert before == risk_snapshot({BTC: 0.4}, modified[:cutoff], [BTC])


def test_pretrade_forecast_includes_pending_buy():
    returns = np.full((250, 1), -0.10)
    current, pending = {BTC: 0.20}, {BTC: 0.20}
    target = {BTC: current[BTC] + pending[BTC]}
    assert risk_decision(risk_snapshot(current, returns, [BTC]))["scale"] == 1
    decision = risk_decision(risk_snapshot(target, returns, [BTC]))
    assert decision["scale"] == pytest.approx(0.75)
    assert decision["binding"] == ["var", "cvar"]


def test_partial_fill_rechecks_actual_holdings_before_reducing():
    returns = np.full((250, 1), -0.20)
    intended = {BTC: 0.45}
    actual = {BTC: intended[BTC] / 2}
    target_risk = risk_snapshot(intended, returns, [BTC])
    actual_risk = risk_snapshot(actual, returns, [BTC])
    actual_scale = risk_decision(actual_risk)["scale"]
    assert actual_risk["var95"] == pytest.approx(target_risk["var95"] / 2)
    assert actual_scale == pytest.approx(2 * risk_decision(target_risk)["scale"])
    target = apply_reduce_only(apply_scale(actual, actual_scale), actual)
    assert target[BTC] == pytest.approx(0.15)
    assert target[BTC] <= min(actual[BTC], 0.45)
    assert sum(target.values()) <= 0.90


def test_sell_reduces_risk_and_reduce_only_rejects_new_exposure():
    returns = np.full((250, 2), -0.10)
    weights = {BTC: 0.40, "ETHUSDT": 0.30}
    snapshot = risk_snapshot(weights, returns, SYMBOLS)
    scaled = apply_scale(weights, risk_decision(snapshot)["scale"])
    targets = apply_reduce_only(scaled | {"NEW": 0.4}, weights)
    assert targets["NEW"] == 0
    assert all(targets[s] < weights[s] for s in weights)
    assert risk_snapshot(targets, returns, SYMBOLS)["cvar95"] == pytest.approx(0.03)


@pytest.mark.parametrize("returns, reason", [
    (np.zeros((249, 1)), "insufficient_history"),
    (np.full((250, 1), np.nan), "invalid_returns"),
])
def test_missing_snapshot_blocks_increases_without_forcing_exit(returns, reason):
    snapshot = risk_snapshot({BTC: 0.4}, returns, [BTC])
    assert snapshot["valid"] is False
    assert snapshot["var95"] is snapshot["cvar95"] is None
    decision = risk_decision(snapshot)
    assert decision["scale"] == 1
    assert decision["allow_increase"] is False
    assert decision["reason"] == reason


def test_unknown_position_blocks_increases():
    snapshot = risk_snapshot({BTC: 0.4, "UNKNOWN": 0.1}, np.zeros((250, 1)), [BTC])
    decision = risk_decision(snapshot)
    assert decision["allow_increase"] is False
    assert decision["reason"] == "unknown_position"


def test_drawdown_keeps_peak_through_partial_recovery():
    state = RiskState(100)
    state.update(110)
    state.update(95)
    state.update(100)
    assert state.peak_equity == 110
    assert state.last_equity == 100
    assert state.last_dd == pytest.approx(1 - 100 / 110)
    assert drawdown(50, 0) == 0


@pytest.mark.parametrize("x, lr", [
    (0, -2 * 20 * math.log(0.95)),
    (1, 0),
    (2, 2 * (2 * math.log(2) + 18 * math.log(0.90 / 0.95))),
    (20, -2 * 20 * math.log(0.05)),
])
def test_kupiec_likelihood_and_boundary_limits(x, lr):
    result = kupiec_test(x, 20)
    assert result == pytest.approx({
        "x": x, "n": 20, "rate": x / 20, "lr_statistic": lr,
        "p_value": math.erfc(math.sqrt(lr / 2)),
    })


@pytest.mark.parametrize("x, n", [(-1, 20), (21, 20), (0, 0)])
def test_kupiec_rejects_invalid_counts(x, n):
    with pytest.raises(ValueError):
        kupiec_test(x, n)


def test_stress_uses_joint_returns_and_liquidation_cost_for_every_scenario():
    snapshot = risk_snapshot(
        {BTC: 0.4, "ETHUSDT": 0.3}, np.zeros((250, 2)), SYMBOLS,
        stress_scenarios={"2021-05-19": {BTC: -0.2, "ETHUSDT": -0.4},
                          "2022-06-13": np.array([-0.01, -0.03])},
    )
    assert snapshot["stress_losses"] == pytest.approx({
        "2021-05-19": 0.2035, "2022-06-13": 0.0165,
        "btc_-15_alts_-25": 0.1385, "btc_-5_alts_-20": 0.0835,
    })
    assert snapshot["worst_stress"] == pytest.approx(0.2035)
    assert snapshot["worst_stress_name"] == "2021-05-19"


def test_scale_skips_nonpositive_denominators_and_keeps_raw_losses():
    snapshot = risk_snapshot({BTC: 0.4}, np.full((250, 1), 0.02), [BTC])
    assert snapshot["var95"] == pytest.approx(-0.008)
    assert snapshot["cvar95"] == pytest.approx(-0.008)
    assert risk_decision(snapshot)["scale"] == 1
    assert risk_decision(snapshot)["ratios"]["var"] is None
    assert risk_decision(snapshot)["ratios"]["cvar"] is None
    decision = risk_decision(snapshot | {"cvar95": 0.08, "worst_stress": 0.18}, cvar_limit=0.04)
    assert decision["scale"] == 0.5
    assert decision["binding"] == ["cvar"]


def test_rotation_gate_warms_up_then_halts_between_rebalances_and_exits():
    series = {symbol: bars(growing(0.02 if symbol == BTC else 0.001, count=267))
              for symbol in SYMBOLS10}
    btc = series[BTC]
    btc[252]["close"] *= Decimal("0.60")
    btc[252]["low"] = btc[252]["close"]
    btc[253]["open"] = btc[252]["close"] * Decimal("0.95")
    btc[253]["low"] = btc[253]["open"]
    request = request10(
        period=60, top_k=2, rebalance_bars=2, enforce_policy_caps=True,
        allocation="mean_variance", risk_aversion=5, risk_gate={}, regime_sma=200,
    )
    result = simulate10(series, request, fee_rate=Decimal("0.001"), slippage_bps=Decimal("5"))
    first_signal = int(btc[251]["open_ts"].timestamp())
    halt_signal = int(btc[252]["open_ts"].timestamp())
    assert [(fill.side, fill.signal_time) for fill in result.fills] == [
        ("BUY", first_signal), ("SELL", halt_signal),
    ]
    exit_fill = result.fills[-1]
    assert exit_fill.fill_time == int(btc[253]["open_ts"].timestamp())
    assert Decimal(exit_fill.price) == btc[253]["open"] * Decimal("0.9995")
    assert Decimal(exit_fill.fee) == Decimal(exit_fill.notional) * Decimal("0.001")
    assert result.rotation.risk_halt_latched is True
    assert Decimal(result.summary.final_position_units) == 0
    assert any("risk halt" in note for note in result.rotation.policy_notes)
