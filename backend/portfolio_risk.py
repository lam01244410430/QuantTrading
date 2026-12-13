"""Historical Spot portfolio risk, execution limits and persistent drawdown latch."""

from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, fields
from hashlib import sha256
import json
import math

import numpy as np

LOOKBACK = 250


def risk_snapshot(
    weights: Mapping[str, float],
    returns: np.ndarray,
    symbols: Sequence[str],
    *,
    stress_scenarios: Mapping[str, np.ndarray | Mapping[str, float]] | None = None,
    btc_symbol: str = "BTCUSDT",
) -> dict:
    """Forecast losses from 250 synchronized returns and the specified stress shocks."""
    snapshot = {
        "valid": False, "reason": None, "var95": None, "cvar95": None, "var99": None,
        "n_above_var95": None, "n_above_var99": None, "n_scenarios": 0,
        "stress_losses": {}, "worst_stress": None, "worst_stress_name": None,
        "weights_sum": None,
    }

    def invalid(reason: str) -> dict:
        return snapshot | {"reason": reason}

    try:
        values = np.asarray(returns, dtype=float)
    except (TypeError, ValueError):
        return invalid("invalid_returns")
    if values.ndim != 2 or values.shape[1] != len(symbols):
        return invalid("invalid_returns")
    if len(values) < LOOKBACK:
        return invalid("insufficient_history")
    values = values[-LOOKBACK:]
    if not np.isfinite(values).all():
        return invalid("invalid_returns")
    if any(symbol not in symbols and weight != 0 for symbol, weight in weights.items()):
        return invalid("unknown_position")
    book = np.array([weights.get(symbol, 0.0) for symbol in symbols], dtype=float)
    if not np.isfinite(book).all() or np.any(book < 0):
        return invalid("invalid_weights")
    gross = float(book.sum())
    losses = np.sort(-values @ book)
    if not math.isfinite(gross) or not np.isfinite(losses).all():
        return invalid("invalid_losses")
    var95 = float(losses[237])
    var99 = float(losses[247])

    scenarios = dict(stress_scenarios or {})
    scenarios.update({
        "btc_-15_alts_-25": np.array([-0.15 if symbol == btc_symbol else -0.25 for symbol in symbols]),
        "btc_-5_alts_-20": np.array([-0.05 if symbol == btc_symbol else -0.20 for symbol in symbols]),
    })
    stress_losses = {}
    for name, shock in scenarios.items():
        if isinstance(shock, Mapping):
            shock = [shock.get(symbol, np.nan) for symbol in symbols]
        vector = np.asarray(shock, dtype=float)
        if vector.shape != book.shape or not np.isfinite(vector).all():
            return invalid("invalid_stress_scenario")
        stress_loss = float(-book @ vector + 0.005 * gross)
        if not math.isfinite(stress_loss):
            return invalid("invalid_stress_scenario")
        stress_losses[name] = stress_loss
    worst = max(stress_losses, key=stress_losses.get, default=None)
    cvar95 = float((np.sum(losses[-12:]) + 0.5 * var95) / 12.5)
    if not math.isfinite(cvar95):
        return invalid("invalid_losses")
    return snapshot | {
        "valid": True,
        "var95": var95,
        "cvar95": cvar95,
        "var99": var99,
        "n_above_var95": int(np.count_nonzero(losses > var95)),
        "n_above_var99": int(np.count_nonzero(losses > var99)),
        "n_scenarios": LOOKBACK,
        "stress_losses": stress_losses,
        "worst_stress": stress_losses.get(worst),
        "worst_stress_name": worst,
        "weights_sum": gross,
    }


def risk_decision(
    snapshot: Mapping, *, var_limit: float = 0.03, cvar_limit: float = 0.03,
    stress_limit: float = 0.12,
) -> dict:
    """Scale prospective gross exposure or block increases if the forecast is invalid."""
    ratios = dict.fromkeys(("var", "cvar", "stress"))
    if not snapshot["valid"]:
        return {
            "scale": 1.0, "allow_increase": False, "ratios": ratios,
            "binding": [], "reason": snapshot.get("reason"),
        }
    for name, limit, key in (
        ("var", var_limit, "var95"), ("cvar", cvar_limit, "cvar95"),
        ("stress", stress_limit, "worst_stress"),
    ):
        loss = snapshot.get(key)
        if loss is not None and loss > 0:
            ratios[name] = limit / loss
    scale = min(1.0, *(ratio if ratio is not None else 1.0 for ratio in ratios.values()))
    return {
        "scale": scale, "allow_increase": True, "ratios": ratios,
        "binding": [
            name for name, ratio in ratios.items()
            if scale < 1.0 and ratio is not None and math.isclose(ratio, scale, rel_tol=1e-12)
        ],
        "reason": None,
    }


def apply_scale(weights: Mapping[str, float], scale: float) -> dict[str, float]:
    return {symbol: weight * scale for symbol, weight in weights.items()}


def apply_reduce_only(
    target_weights: Mapping[str, float], current_weights: Mapping[str, float],
) -> dict[str, float]:
    return {symbol: min(weight, current_weights.get(symbol, 0.0)) for symbol, weight in target_weights.items()}


def drawdown(equity: float, peak: float) -> float:
    return 1 - equity / peak if peak > 0 else 0.0


def var_history_ready(n_closes: int, *, required_closes: int = LOOKBACK + 1) -> bool:
    return n_closes >= required_closes


def warmup_bars_remaining(n_closes: int, *, required_closes: int = LOOKBACK + 1) -> int:
    return max(0, required_closes - n_closes)


def exceedance(realized_loss: float, var95: float) -> bool:
    return realized_loss > var95


def kupiec_test(exceedances: int, n: int, *, p0: float = 0.05) -> dict:
    """Return the unconditional coverage test with the binomial boundary limits."""
    x = exceedances
    if n <= 0 or not 0 <= x <= n or not 0 < p0 < 1:
        raise ValueError("Kupiec test requires 0 <= exceedances <= n, n > 0 and 0 < p0 < 1")
    rate = x / n
    fitted = (x * math.log(rate) if x else 0.0) + ((n - x) * math.log1p(-rate) if x < n else 0.0)
    null = x * math.log(p0) + (n - x) * math.log1p(-p0)
    lr = max(0.0, 2 * (fitted - null))
    return {"x": x, "n": n, "rate": rate, "lr_statistic": lr, "p_value": math.erfc(math.sqrt(lr / 2))}


def artifact_sha256(payload: bytes) -> str:
    return sha256(payload).hexdigest()


def verify_artifact_hash(payload: bytes, expected_sha256: str) -> bool:
    return artifact_sha256(payload) == expected_sha256


def _state_payload(data: Mapping) -> bytes:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


@dataclass
class RiskState:
    """Drawdown restrictions for one run, with a sticky halt across reloads."""

    peak_equity: float
    halted: bool = False
    halt_reason: str | None = None
    halt_triggered_at: str | None = None
    halt_trigger_equity: float | None = None
    halt_trigger_dd: float | None = None
    reduce_only: bool = False
    last_dd: float = 0.0
    last_equity: float | None = None

    def update(self, equity: float, *, at: str | None = None) -> list[str]:
        self.peak_equity = max(self.peak_equity, equity)
        self.last_equity = equity
        self.last_dd = drawdown(equity, self.peak_equity)
        events = []
        # Compare the equity ratio directly to include the exact thresholds.
        ratio = equity / self.peak_equity if self.peak_equity > 0 else 1.0
        if not self.reduce_only and ratio <= 0.92:
            self.reduce_only = True
            events.append("reduce_only")
        if not self.halted and ratio <= 0.88:
            self.halted = True
            self.halt_reason = "drawdown"
            self.halt_triggered_at = at
            self.halt_trigger_equity = equity
            self.halt_trigger_dd = self.last_dd
            events.append("halt")
        return events

    def approve_resume(self) -> None:
        self.reduce_only = False

    def to_dict(self) -> dict:
        data = asdict(self)
        return data | {"_sha256": artifact_sha256(_state_payload(data))}

    @classmethod
    def from_dict(cls, data: Mapping) -> "RiskState":
        state = {key: value for key, value in data.items() if key != "_sha256"}
        if state.keys() != {field.name for field in fields(cls)}:
            raise ValueError("invalid risk state fields")
        try:
            verified = verify_artifact_hash(_state_payload(state), data.get("_sha256", ""))
        except (TypeError, ValueError) as exc:
            raise ValueError("invalid risk state data") from exc
        if not verified:
            raise ValueError("invalid risk state checksum")
        return cls(**state)
