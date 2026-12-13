"""Synthetic allocator and rotation fixtures."""

# Registration §11: covariance (near-singular, one asset), deterministic tie,
# complete selection change, mandatory drift and deferred BUY, missing inputs,
# solver failure and residuals, and close-to-open cap reconciliation.
# Phase 1 also verifies rotation opt-in and schema validation.

from decimal import Decimal
from types import SimpleNamespace

import numpy as np
import pytest
from pydantic import ValidationError

from backend.allocation import allocate_mean_variance, expected_returns, shrinkage_covariance
from backend.tests.test_rotation_policy_caps import (
    SYMBOLS10, _weights_at_fill, bars, growing, request10, simulate10,
)


def test_near_singular_covariance_is_regularized():
    returns = np.column_stack([np.linspace(-0.01, 0.01, 90)] * 2)
    covariance = shrinkage_covariance(returns)
    variance = returns[:, 0].var(ddof=1)
    np.testing.assert_allclose(
        covariance,
        [[variance + 1e-8, 0.65 * variance], [0.65 * variance, variance + 1e-8]],
    )
    np.testing.assert_allclose(shrinkage_covariance(returns[:, :1]), [[variance + 1e-8]])
    weights, info = allocate_mean_variance(
        {"A": 2, "B": 2}, returns, ["A", "B"], {}, risk_aversion=5,
    )
    assert info["solver_success"]
    assert all(np.isfinite(weight) and weight >= 0 for weight in weights.values())


def test_equal_scores_break_ties_by_symbol_on_repeat_runs():
    symbols = ["Z", "B", "A", "C", "D"]
    scores = {"A": 3, "B": 3, "C": float("nan"), "Z": 3}
    mu, top = expected_returns(scores, symbols)
    assert top == ["A", "B"]
    assert mu == {"Z": 0.0, "B": 0.002, "A": 0.002, "C": 0.0, "D": 0.0}
    args = scores, np.zeros((90, len(symbols))), symbols, {}
    first, info = allocate_mean_variance(*args, risk_aversion=5)
    second, _ = allocate_mean_variance(*args, risk_aversion=5)
    assert first == second
    assert info["top_k"] == top
    assert first["A"] > 0 and first["B"] > 0
    assert first["Z"] == first["C"] == first["D"] == 0


def test_turnover_cap_after_full_selection_change():
    symbols = ["A", "B", "C", "D"]
    rng = np.random.default_rng(20)
    returns = rng.normal(0, [0.09, 0.09, 0.001, 0.001], (90, 4))
    previous = {"A": 0.45, "B": 0.45, "C": 0.0, "D": 0.0}
    weights, info = allocate_mean_variance(
        {"C": 2, "D": 2}, returns, symbols, previous, risk_aversion=15,
    )
    assert info["solver_success"]
    assert sum(abs(weights[s] - previous[s]) for s in symbols) <= 0.50 + 1e-9
    assert sum(weights.values()) <= 0.90 + 1e-9
    assert all(0 <= weight <= 0.45 for weight in weights.values())
    assert weights["A"] + weights["B"] < 0.90


def test_drift_forces_reduce_only_before_solver(monkeypatch):
    from scipy import optimize

    def unexpected_solve(*args, **kwargs):
        pytest.fail("mandatory drift must skip the solver")

    monkeypatch.setattr(optimize, "minimize", unexpected_solve)
    previous = {"A": 0.60, "B": 0.40, "C": 0.20, "D": 0.0}
    weights, info = allocate_mean_variance(
        {"C": 2, "D": 2}, np.zeros((90, 4)), list(previous), previous, risk_aversion=5,
    )
    assert info["solver_status"] == "mandatory_exit"
    assert info["mandatory_exit"] is True
    assert info["mandatory_turnover"] == pytest.approx(0.30)
    assert info["cap_breach"]["symbols"] == ["A"]
    assert info["cap_breach"]["pre_total_weight"] == pytest.approx(1.20)
    assert info["cap_breach"]["max_breach"] == pytest.approx(0.30)
    assert weights == pytest.approx({"A": 0.45 * 0.90 / 1.05, "B": 0.40 * 0.90 / 1.05,
                                     "C": 0.20 * 0.90 / 1.05, "D": 0.0})
    assert all(weights[s] <= previous[s] for s in previous)


@pytest.mark.parametrize("failure", ["raise", "unsuccessful", "residual"])
def test_solver_failure_is_reduce_only(monkeypatch, failure):
    from scipy import optimize

    def solve(*args, **kwargs):
        if failure == "raise":
            raise RuntimeError("fixture solver failure")
        return SimpleNamespace(
            success=failure == "residual", message="fixture result", nit=3,
            x=np.array([0.45, 0.45, 0, 0]),
        )

    monkeypatch.setattr(optimize, "minimize", solve)
    weights, info = allocate_mean_variance(
        {"A": 2, "B": 2}, np.zeros((90, 2)), ["A", "B"], {"A": 0.2},
        risk_aversion=5,
    )
    assert weights == {"A": 0.2, "B": 0.0}
    assert info["fallback"] is True
    assert not info["solver_success"]
    assert info["solver_status"].startswith("fallback:")
    assert info["solver_message"]


@pytest.mark.parametrize("returns", [np.zeros((89, 2)), np.full((90, 2), np.nan)])
def test_missing_returns_fail_closed(returns):
    weights, info = allocate_mean_variance(
        {"A": 2}, returns, ["A", "B"], {"B": 0.3}, risk_aversion=5,
    )
    assert weights == {"A": 0.0, "B": 0.3}
    assert info["fallback"]


def test_solver_attempted_only_inside_solver_block():
    # Success, including the all-cash optimum, counts as attempted.
    _, info = allocate_mean_variance(
        {"A": 2, "B": 2}, np.zeros((90, 2)), ["A", "B"], {}, risk_aversion=5,
    )
    assert info["solver_attempted"] is True and info["solver_success"] is True
    weights, info = allocate_mean_variance(
        {"A": -2, "B": -2}, np.zeros((90, 2)), ["A", "B"], {}, risk_aversion=5,
    )
    assert info["solver_attempted"] is True and info["solver_success"] is True
    assert sum(weights.values()) == pytest.approx(0.0, abs=1e-9)


@pytest.mark.parametrize(("failure", "status"), [
    ("raise", "fallback:solver_exception"),
    ("unsuccessful", "fallback:solver_failure"),
    ("invalid", "fallback:invalid_solution"),
    ("residual", "fallback:constraint_residual"),
])
def test_solver_attempted_on_every_failure_status(monkeypatch, failure, status):
    from scipy import optimize

    def solve(*args, **kwargs):
        if failure == "raise":
            raise RuntimeError("fixture solver failure")
        return SimpleNamespace(
            success=failure in ("invalid", "residual"), message="fixture result", nit=3,
            x=np.array([np.nan, 0, 0, 0]) if failure == "invalid" else np.array([0.45, 0.45, 0, 0]),
        )

    monkeypatch.setattr(optimize, "minimize", solve)
    _, info = allocate_mean_variance(
        {"A": 2, "B": 2}, np.zeros((90, 2)), ["A", "B"], {"A": 0.2},
        risk_aversion=5,
    )
    assert info["solver_status"] == status
    assert info["solver_attempted"] is True
    assert info["solver_success"] is False


@pytest.mark.parametrize(("scores", "returns", "symbols", "previous", "kwargs"), [
    ({"A": 2}, np.zeros((89, 2)), ["A", "B"], {}, {}),  # insufficient history
    ({"A": 2}, np.full((90, 2), np.nan), ["A", "B"], {}, {}),  # invalid covariance
    ({"A": 2}, np.zeros((90, 2)), ["A", "B"], {"A": 0.6}, {}),  # mandatory exit
    ({"A": 2}, np.zeros((90, 2)), ["A", "B"], {"A": -0.1}, {}),  # invalid previous
    ({"A": 2}, np.zeros((90, 2)), ["A", "B"], {}, {"risk_aversion": 0}),
    ({"A": 2}, np.zeros((90, 2)), ["A", "B"], {}, {"top_k": 3}),
    ({"A": 2}, np.zeros((90, 2)), ["A", "A"], {}, {}),  # duplicate symbols
])
def test_solver_not_attempted_before_solver_block(scores, returns, symbols, previous, kwargs):
    _, info = allocate_mean_variance(
        scores, returns, symbols, previous,
        risk_aversion=kwargs.pop("risk_aversion", 5), **kwargs,
    )
    assert info["solver_attempted"] is False
    assert info["solver_success"] is False


def _series(count=100):
    return {
        symbol: bars(growing(rate, count=count))
        for symbol, rate in zip(SYMBOLS10, [0.02, 0.008] + [0.001] * 8, strict=True)
    }


def _mv_request(**overrides):
    return request10(**({
        "allocation": "mean_variance", "risk_aversion": 5, "enforce_policy_caps": True,
        "period": 60, "top_k": 2, "rebalance_bars": 1, "absolute_filter": True,
    } | overrides))


def test_mean_variance_rotation_changes_weights_and_preserves_default():
    series = _series()
    control = request10(period=60, top_k=2, rebalance_bars=1,
                        absolute_filter=True, enforce_policy_caps=True)
    default = simulate10(series, control, anchor=90)
    explicit = simulate10(series, request10(**(control.model_dump() | {"allocation": "equal"})),
                          anchor=90)
    assert default == explicit
    assert default.rotation.allocation is None
    assert "allocation" not in default.rotation.model_dump(mode="json")
    assert {fill.symbol for fill in default.fills if fill.side == "BUY"} >= {"BTCUSDT", "ETHUSDT"}

    mv = simulate10(series, _mv_request(), anchor=90)
    assert mv.rotation.allocation == "mean_variance"
    assert mv.rotation.allocation_solver_failures == mv.rotation.allocation_fallback_rebalances == 0
    assert {fill.symbol for fill in mv.fills if fill.side == "BUY"} == {"BTCUSDT"}
    for time in {fill.fill_time for fill in mv.fills}:
        weights, total = _weights_at_fill(mv, series, time)
        assert max(weights.values(), default=0) <= Decimal("0.450001")
        assert total <= Decimal("0.900001")


def test_next_open_drift_reconciles_before_buy():
    series = _series()
    btc = series["BTCUSDT"]
    btc[92]["open"] = btc[91]["close"] * Decimal("1.55")
    btc[92]["high"] = max(btc[92]["high"], btc[92]["open"])
    result = simulate10(series, _mv_request(), anchor=90)
    fill_time = int(btc[92]["open_ts"].timestamp())
    fills = [fill for fill in result.fills if fill.fill_time == fill_time]
    assert fills and fills[0].symbol == "BTCUSDT" and fills[0].side == "SELL"
    assert all(fill.side == "SELL" for fill in fills)
    assert result.rotation.post_fill_reconciliation_sells > 0
    weights, total = _weights_at_fill(result, series, fill_time)
    assert weights["BTCUSDT"] <= Decimal("0.450001")
    assert total <= Decimal("0.900001")


def test_mandatory_drift_defers_buys():
    series = _series()
    btc = series["BTCUSDT"]
    btc[91]["close"] *= Decimal("1.75")
    btc[91]["high"] = btc[91]["close"]
    signal = int(btc[91]["open_ts"].timestamp())
    result = simulate10(series, _mv_request(), anchor=90)
    fills = [fill for fill in result.fills if fill.signal_time == signal]
    assert fills and all(fill.side == "SELL" for fill in fills)
    assert any("mandatory_turnover" in note for note in result.rotation.policy_notes)


@pytest.mark.parametrize("overrides", [
    {"allocation": "mean_variance", "risk_aversion": None},
    {"risk_aversion": 10},
    {"allocation": "equal"},
    {"risk_gate": {"cvar_limit": 0.05}},
    {"risk_gate": {"var_limit": 0.04}},
    {"risk_gate": {"stress_limit": 0.13}},
    {"risk_gate": {"extra": 0}},
    {"allocation": "equal", "risk_aversion": None, "risk_gate": {}},
    {"enforce_policy_caps": False},
])
def test_invalid_allocation_opt_ins(overrides):
    with pytest.raises(ValidationError):
        _mv_request(**overrides)


@pytest.mark.parametrize("risk_aversion", [5, 5.0, 15, 15.0])
def test_registered_options_are_accepted(risk_aversion):
    request = _mv_request(risk_aversion=risk_aversion, risk_gate={"cvar_limit": 0.04})
    assert request.risk_aversion == risk_aversion
    assert request.risk_gate.cvar_limit == 0.04
    assert type(request).model_validate(request.model_dump(mode="json")) == request


def test_default_request_has_no_risk_options():
    request = request10()
    assert request.allocation == "equal"
    assert request.risk_aversion is request.risk_gate is None
    assert {"allocation", "risk_aversion", "risk_gate"}.isdisjoint(request.model_dump(mode="json"))
