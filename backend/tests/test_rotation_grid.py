"""Grid plumbing for the step-2 portfolio program (plan v3 §2.2/§2.3).

The mean-variance allocator (risk_aversion) and the VaR/CVaR risk gate
(cvar_limit_pct) are searched per fold like any other rotation parameter:
one walk-forward run selects them on train and trades OOS with the selected
tuple per fold, with holdings carried over at fold boundaries. The OOS run
must switch the allocator lambda and the gate limit when the fold changes,
while the RiskState (peak / halt latch) stays continuous.
"""
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from fastapi import HTTPException

from backend import allocation as allocator_module
from backend import portfolio_risk
from backend.bots import _rotation_params
from backend.rotation import _prepare, _simulate_core, walk_forward_rotation
from backend.schemas import RotationRequest, WalkForwardRequest, rotation_parameter_grid

START = datetime(2024, 1, 1, tzinfo=timezone.utc)
SYMBOLS8 = ["BTCUSDT", "ETHUSDT", "BNBUSDT", "SOLUSDT", "XRPUSDT", "DOGEUSDT", "ADAUSDT", "TRXUSDT"]
CAPITAL = Decimal("10000")
COSTS = {
    "allocation_pct": Decimal("90"),
    "fee_rate": Decimal("0.001"),
    "starting_capital": CAPITAL,
    "slippage_bps": Decimal("5"),
}


def bars(closes, spread=1):
    rows = []
    for index, close in enumerate(closes):
        opened = closes[max(index - 1, 0)]
        rows.append({
            "open_ts": START + timedelta(days=index),
            "open": Decimal(str(opened)),
            "high": Decimal(str(max(opened, close) + spread)),
            "low": Decimal(str(min(opened, close) - spread)),
            "close": Decimal(str(close)),
            "volume": Decimal("10"),
        })
    return rows


def mv_request(**overrides):
    base = {
        "symbols": SYMBOLS8, "feature": "momentum", "period": 2,
        "direction": "high", "top_k": 2, "rebalance_bars": 7,
        "weighting": "equal", "absolute_filter": False,
        "allocation": "mean_variance", "risk_aversion": 5,
        "enforce_policy_caps": True,
    }
    base.update(overrides)
    return RotationRequest.model_validate(base)


def eq_request():
    return RotationRequest.model_validate({
        "symbols": ["BTCUSDT", "ETHUSDT", "BNBUSDT"], "feature": "momentum",
        "period": 2, "top_k": 2, "rebalance_bars": 7,
    })


def _mv_series(count):
    # Strong sustained trends: 60-day momentum is O(1), so mu = 0.001 * score
    # exceeds the 0.0015 turnover cost and the allocator actually buys.
    # (With period 2 and small daily moves, mu ~ 6e-6 and the optimizer
    # correctly holds cash, which cannot exercise carry-over.)
    rates = {
        "BTCUSDT": 0.02, "ETHUSDT": 0.015, "BNBUSDT": -0.002, "SOLUSDT": 0.01,
        "XRPUSDT": -0.001, "DOGEUSDT": 0.005, "ADAUSDT": -0.003, "TRXUSDT": 0.002,
    }
    series = {}
    for symbol, rate in rates.items():
        closes = [100.0]
        for index in range(count - 1):
            wiggle = (((index + len(symbol)) % 5) - 2) * 0.0004
            closes.append(closes[-1] * (1 + rate + wiggle))
        series[symbol] = bars(closes)
    return series


# --- rotation_parameter_grid ---


def test_grid_accepts_risk_aversion_for_mean_variance():
    combos = rotation_parameter_grid(mv_request(), {"risk_aversion": [15, 5]})
    assert combos == [
        {"period": 2, "top_k": 2, "rebalance_bars": 7, "risk_aversion": 5},
        {"period": 2, "top_k": 2, "rebalance_bars": 7, "risk_aversion": 15},
    ]


def test_grid_carries_unsearched_mv_values_in_base():
    assert rotation_parameter_grid(mv_request(), {"top_k": [2]}) == [
        {"period": 2, "top_k": 2, "rebalance_bars": 7, "risk_aversion": 5},
    ]
    gated = mv_request(risk_gate={"var_limit": 0.03, "cvar_limit": 0.03, "stress_limit": 0.12})
    assert rotation_parameter_grid(gated, {"top_k": [2]}) == [
        {"period": 2, "top_k": 2, "rebalance_bars": 7, "risk_aversion": 5, "cvar_limit_pct": 3},
    ]


def test_grid_rejects_bad_risk_aversion():
    with pytest.raises(ValueError, match="risk_aversion must be 5 or 15"):
        rotation_parameter_grid(mv_request(), {"risk_aversion": [5, 10]})
    with pytest.raises(ValueError, match="unknown rotation grid parameters: risk_aversion"):
        rotation_parameter_grid(eq_request(), {"risk_aversion": [5]})
    composite = RotationRequest.model_validate({
        "symbols": ["BTCUSDT", "ETHUSDT", "BNBUSDT"], "feature": "composite",
        "top_k": 2, "rebalance_bars": 7,
        "composite": {"components": [
            {"feature": "momentum", "period": 20},
            {"feature": "volatility", "period": 20, "direction": "low"},
        ]},
    })
    with pytest.raises(ValueError, match="unknown rotation grid parameters"):
        rotation_parameter_grid(composite, {"risk_aversion": [5]})


def test_grid_accepts_cvar_limit_pct_with_risk_gate():
    gated = mv_request(risk_gate={"var_limit": 0.03, "cvar_limit": 0.03, "stress_limit": 0.12})
    combos = rotation_parameter_grid(gated, {"cvar_limit_pct": [4, 3]})
    assert [combo["cvar_limit_pct"] for combo in combos] == [3, 4]
    assert all(combo["risk_aversion"] == 5 for combo in combos)
    assert rotation_parameter_grid(gated, {"cvar_limit_pct": [4]})[0]["cvar_limit_pct"] == 4


def test_grid_rejects_bad_cvar_limit_pct():
    with pytest.raises(ValueError, match="cvar_limit_pct must be 3 or 4"):
        rotation_parameter_grid(
            mv_request(risk_gate={"var_limit": 0.03, "cvar_limit": 0.03, "stress_limit": 0.12}),
            {"cvar_limit_pct": [3, 5]},
        )
    with pytest.raises(ValueError, match="unknown rotation grid parameters: cvar_limit_pct"):
        rotation_parameter_grid(mv_request(), {"cvar_limit_pct": [3]})
    with pytest.raises(ValueError, match="unknown rotation grid parameters: cvar_limit_pct"):
        rotation_parameter_grid(eq_request(), {"cvar_limit_pct": [3]})


def test_grid_regression_old_keys_unchanged():
    assert rotation_parameter_grid(eq_request(), {"top_k": [2, 1, 2], "period": [3, 2]}) == [
        {"period": 2, "top_k": 1, "rebalance_bars": 7},
        {"period": 2, "top_k": 2, "rebalance_bars": 7},
        {"period": 3, "top_k": 1, "rebalance_bars": 7},
        {"period": 3, "top_k": 2, "rebalance_bars": 7},
    ]
    with pytest.raises(ValueError, match="unknown rotation grid parameters: nope"):
        rotation_parameter_grid(eq_request(), {"nope": [1]})


# --- end-to-end walk-forward with the lambda grid ---


def test_walk_forward_mv_grid_selects_lambda_per_fold():
    series = _mv_series(260)
    search = WalkForwardRequest(
        train_bars=100, test_bars=20, objective="sharpe", grid={"risk_aversion": [5, 15]},
    )
    kwargs = {"rotation": mv_request(period=60), "search": search, "interval": "1d", **COSTS}
    result = walk_forward_rotation(series, **kwargs)
    report = result.walk_forward
    assert report.combinations == 2
    assert len(report.folds) == 8
    assert all(fold.params["risk_aversion"] in (5, 15) for fold in report.folds)
    assert all(fold.params["period"] == 60 for fold in report.folds)
    assert report.sharpe_variance is not None
    # Deterministic: the same run twice gives the same OOS Sharpe.
    again = walk_forward_rotation(series, **kwargs)
    assert again.walk_forward.out_of_sample_sharpe == report.out_of_sample_sharpe
    assert again.walk_forward.folds[0].params == report.folds[0].params


def test_walk_forward_mv_grid_with_cvar_limit():
    series = _mv_series(260)
    gated = mv_request(
        period=60, risk_gate={"var_limit": 0.03, "cvar_limit": 0.03, "stress_limit": 0.12},
    )
    result = walk_forward_rotation(
        series, rotation=gated,
        search=WalkForwardRequest(
            train_bars=100, test_bars=20, objective="sharpe", grid={"cvar_limit_pct": [3, 4]},
        ),
        interval="1d", **COSTS,
    )
    report = result.walk_forward
    assert report.combinations == 2
    assert all(fold.params["cvar_limit_pct"] in (3, 4) for fold in report.folds)
    assert all(fold.params["risk_aversion"] == 5 for fold in report.folds)


# --- carry-over at the switch: one continuous simulation, not two stitched runs ---


def test_grid_switch_carries_holdings_and_switches_gate_limit(monkeypatch):
    series = _mv_series(300)
    rotation = mv_request(
        period=60, risk_gate={"var_limit": 0.03, "cvar_limit": 0.03, "stress_limit": 0.12},
    )
    prepared = _prepare(series, rotation, {60})
    switch = 259  # a rebalance bar (259 = 7 * 37) with VaR history ready

    def params_at(index):
        lam = 5 if index < switch else 15
        cvar = 3 if index < switch else 4
        return {
            "period": 60, "top_k": 2, "rebalance_bars": 7,
            "risk_aversion": lam, "cvar_limit_pct": cvar,
        }

    alloc_calls = []
    real_allocate = allocator_module.allocate_mean_variance

    def spy_allocate(scores, returns, symbols, previous, **kwargs):
        alloc_calls.append((kwargs["risk_aversion"], sum(previous.values())))
        return real_allocate(scores, returns, symbols, previous, **kwargs)

    monkeypatch.setattr(
        "backend.rotation.allocator.allocate_mean_variance", spy_allocate,
    )
    risk_calls = []
    real_decision = portfolio_risk.risk_decision

    def spy_decision(snapshot, **kwargs):
        risk_calls.append(kwargs.get("cvar_limit"))
        return real_decision(snapshot, **kwargs)

    monkeypatch.setattr("backend.rotation.portfolio_risk.risk_decision", spy_decision)
    _simulate_core(
        prepared, rotation,
        allocation_pct=Decimal("90"), fee_rate=Decimal("0.001"),
        starting_capital=CAPITAL, slippage_bps=Decimal("5"),
        interval="1d", start=0, end=300, anchor=0, params_at=params_at, detailed=False,
    )

    lambdas = [lam for lam, _ in alloc_calls]
    assert 5 in lambdas and 15 in lambdas
    first_15 = lambdas.index(15)
    assert all(lam == 5 for lam in lambdas[:first_15])
    assert all(lam == 15 for lam in lambdas[first_15:])
    # Holdings built under lambda 5 are the w_prev of the first lambda-15
    # rebalance: the switch happens inside one continuous simulation.
    assert alloc_calls[first_15][1] > 0

    assert 0.03 in risk_calls and 0.04 in risk_calls
    first_04 = risk_calls.index(0.04)
    assert all(limit == 0.03 for limit in risk_calls[:first_04])
    assert all(limit == 0.04 for limit in risk_calls[first_04:])


# --- research-run params allow-list (bots.py) ---


def test_rotation_params_accepts_step2_grid_values():
    spec = mv_request(risk_gate={"var_limit": 0.03, "cvar_limit": 0.03, "stress_limit": 0.12})
    params = {"period": 60, "top_k": 2, "rebalance_bars": 7, "risk_aversion": 5, "cvar_limit_pct": 4}
    run = {"result": {"walk_forward": {"folds": [{"params": params}]}}}
    assert _rotation_params(run, spec) == params
    for bad in ({"risk_aversion": 10}, {"cvar_limit_pct": 5}, {"risk_aversion": 5, "nope": 1}):
        bad_params = {"period": 60, "top_k": 2, "rebalance_bars": 7, **bad}
        bad_run = {"result": {"walk_forward": {"folds": [{"params": bad_params}]}}}
        with pytest.raises(HTTPException):
            _rotation_params(bad_run, spec)
