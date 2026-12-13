"""Constrained mean-variance weights for the Spot rotation book."""

from collections.abc import Mapping, Sequence
import math

import numpy as np

MAX_WEIGHT = 0.45
MAX_TOTAL_WEIGHT = 0.90
MAX_TURNOVER = 0.50
LOOKBACK = 90
_TURNOVER_COST = 0.0015
_RESIDUAL_TOLERANCE = 1e-8


def shrinkage_covariance(returns: np.ndarray) -> np.ndarray:
    """Estimate daily covariance with fixed diagonal shrinkage and ridge."""
    values = np.asarray(returns, dtype=float)
    if values.ndim != 2 or values.shape[0] < 2 or not values.shape[1]:
        raise ValueError("covariance requires at least two observations and one asset")
    if not np.isfinite(values).all():
        raise ValueError("covariance requires finite returns")
    sample = np.atleast_2d(np.cov(values, rowvar=False, ddof=1))
    return 0.65 * sample + 0.35 * np.diag(np.diag(sample)) + 1e-8 * np.eye(sample.shape[0])


def expected_returns(
    scores: Mapping[str, float], symbols: Sequence[str], top_k: int = 2,
) -> tuple[dict[str, float], list[str]]:
    """Map the highest finite candidate scores to expected daily returns."""
    ranked = sorted(
        (symbol for symbol in symbols if scores.get(symbol) is not None and math.isfinite(scores[symbol])),
        key=lambda symbol: (-scores[symbol], symbol),
    )
    selected = ranked[:top_k]
    mu = dict.fromkeys(symbols, 0.0)
    mu.update({symbol: 0.001 * float(np.clip(scores[symbol], -2, 2)) for symbol in selected})
    return mu, selected


def allocate_mean_variance(
    scores: Mapping[str, float],
    returns: np.ndarray,
    symbols: Sequence[str],
    previous_weights: Mapping[str, float],
    *,
    risk_aversion: float,
    top_k: int = 2,
) -> tuple[dict[str, float], dict]:
    """Solve the long-only allocation, falling back to cap restoration on failure."""
    n_assets = len(symbols)
    previous = np.array([previous_weights.get(symbol, 0.0) for symbol in symbols], dtype=float)
    safe_previous = np.where(np.isfinite(previous), np.maximum(previous, 0.0), 0.0)
    capped = np.minimum(safe_previous, MAX_WEIGHT)
    capped_total = math.fsum(capped)
    if capped_total > MAX_TOTAL_WEIGHT:
        capped *= MAX_TOTAL_WEIGHT / capped_total

    diagnostics = {
        "solver_status": "failed",
        "solver_attempted": False,
        "solver_success": False,
        "solver_message": "",
        "condition_number": 0.0,
        "min_eigenvalue": 0.0,
        "turnover": 0.0,
        "fallback": False,
        "mandatory_exit": False,
        "mandatory_turnover": 0.0,
        "cap_breach": {},
        "top_k": [],
        "mu": dict.fromkeys(symbols, 0.0),
        "weights_sum": 0.0,
        "iterations": None,
    }

    def result(weights: np.ndarray) -> tuple[dict[str, float], dict]:
        diagnostics["turnover"] = math.fsum(np.abs(weights - safe_previous))
        diagnostics["weights_sum"] = math.fsum(weights)
        return dict(zip(symbols, weights.tolist(), strict=True)), diagnostics

    def fallback(reason: str, message: str = "") -> tuple[dict[str, float], dict]:
        diagnostics.update(
            solver_status=f"fallback:{reason}", fallback=True, solver_message=message or reason,
        )
        return result(capped)

    if not np.isfinite(previous).all() or np.any(previous < 0):
        return fallback("invalid_previous_weights")
    if not math.isfinite(risk_aversion) or risk_aversion <= 0:
        return fallback("invalid_risk_aversion")
    if not isinstance(top_k, (int, np.integer)) or not 1 <= top_k <= n_assets:
        return fallback("invalid_top_k")
    if len(set(symbols)) != n_assets:
        return fallback("duplicate_symbols")

    mu, selected = expected_returns(scores, symbols, top_k)
    diagnostics.update(top_k=selected, mu=mu)
    try:
        observations = np.asarray(returns, dtype=float)
    except (TypeError, ValueError):
        return fallback("invalid_returns")
    if observations.ndim != 2 or observations.shape[1] != n_assets:
        return fallback("invalid_returns")
    if len(observations) < LOOKBACK:
        return fallback("insufficient_history")
    try:
        covariance = shrinkage_covariance(observations[-LOOKBACK:])
        if not np.isfinite(covariance).all():
            return fallback("invalid_covariance")
        eigenvalues, _ = np.linalg.eigh(covariance)
    except (ValueError, FloatingPointError, np.linalg.LinAlgError) as exc:
        return fallback("invalid_covariance", str(exc))
    min_eigenvalue = float(eigenvalues[0])
    diagnostics["min_eigenvalue"] = min_eigenvalue
    if min_eigenvalue <= 0:
        return fallback("nonpositive_covariance")
    condition = float(eigenvalues[-1]) / min_eigenvalue
    diagnostics["condition_number"] = condition
    if not math.isfinite(condition) or condition > 1e6:
        return fallback("ill_conditioned_covariance")

    pre_total = math.fsum(previous)
    breaches = [symbol for symbol, weight in zip(symbols, previous, strict=True) if weight > MAX_WEIGHT]
    if breaches or pre_total > MAX_TOTAL_WEIGHT:
        diagnostics.update(
            solver_status="mandatory_exit",
            solver_message="existing weights breach the portfolio caps",
            mandatory_exit=True,
            mandatory_turnover=math.fsum(previous - capped),
            cap_breach={
                "symbols": breaches,
                "max_breach": max(float(previous.max()) - MAX_WEIGHT, pre_total - MAX_TOTAL_WEIGHT),
                "pre_total_weight": pre_total,
            },
        )
        return result(capped)

    mean = np.array([mu[symbol] for symbol in symbols])
    upper = np.array([
        MAX_WEIGHT if symbol in selected else min(MAX_WEIGHT, weight)
        for symbol, weight in zip(symbols, previous, strict=True)
    ])
    risk = risk_aversion * covariance
    identity = np.eye(n_assets)
    zeros = np.zeros(n_assets)
    ones = np.ones(n_assets)

    def objective(x: np.ndarray) -> float:
        weights, auxiliary = x[:n_assets], x[n_assets:]
        return float(0.5 * weights @ risk @ weights - mean @ weights + _TURNOVER_COST * auxiliary.sum())

    def gradient(x: np.ndarray) -> np.ndarray:
        return np.concatenate((risk @ x[:n_assets] - mean, _TURNOVER_COST * ones))

    jacobian = np.vstack((
        np.concatenate((-ones, zeros)),
        np.concatenate((zeros, -ones)),
        np.hstack((-identity, identity)),
        np.hstack((identity, identity)),
    ))
    limits = np.concatenate(([MAX_TOTAL_WEIGHT, MAX_TURNOVER], previous, -previous))

    def slack(x: np.ndarray) -> np.ndarray:
        return limits + jacobian @ x

    # Solve-rate denominator (Vibe-Trading learnings item 1): the attempt
    # counts from entry into the solver block, before the scipy import, so
    # import/call exceptions stay in the denominator. Every fallback above
    # (invalid inputs, insufficient history/covariance, mandatory exit)
    # returns with solver_attempted False and stays outside the sample.
    diagnostics["solver_attempted"] = True
    try:
        from scipy import optimize

        solution = optimize.minimize(
            objective, np.concatenate((previous, zeros)),
            method="SLSQP", jac=gradient,
            bounds=[(0.0, limit) for limit in upper] + [(0.0, None)] * n_assets,
            constraints={"type": "ineq", "fun": slack, "jac": lambda _x: jacobian},
            options={"ftol": 1e-10, "maxiter": 200},
        )
    except Exception as exc:
        return fallback("solver_exception", str(exc))
    diagnostics["iterations"] = int(solution.nit) if getattr(solution, "nit", None) is not None else None
    if not solution.success:
        return fallback("solver_failure", str(solution.message))
    x = np.asarray(getattr(solution, "x", None), dtype=float)
    if x.shape != (2 * n_assets,) or not np.isfinite(x).all():
        return fallback("invalid_solution", str(solution.message))
    if max(float(-slack(x).min()), float(-x.min()), float((x[:n_assets] - upper).max())) > _RESIDUAL_TOLERANCE:
        return fallback("constraint_residual", str(solution.message))

    diagnostics.update(solver_status="success", solver_success=True, solver_message=str(solution.message))
    return result(np.maximum(x[:n_assets], 0.0))
