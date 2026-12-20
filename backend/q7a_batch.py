"""Q7-A batch preparation and discovery measurement helpers."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timezone

from .alpha_study import select_discovery_factors, study_factor_panel
from .manifest import _code_version
from .research_data import SnapshotError, attach_funding_rows, verify_snapshot


def series_from_snapshot(snapshot: Mapping) -> dict[str, list[dict]]:
    """Convert a verified canonical snapshot into aligned per-symbol bar series."""
    errors = verify_snapshot(snapshot)
    if errors:
        raise SnapshotError("; ".join(errors))
    rows_by_symbol = {symbol: [] for symbol in snapshot["symbols"]}
    for row in snapshot["klines"]:
        rows_by_symbol[row["symbol"]].append(dict(row))
    funding_by_symbol = {symbol: [] for symbol in snapshot["symbols"]}
    for row in snapshot.get("funding_prints", []):
        funding_by_symbol[row["symbol"]].append((row["funding_time_ms"], row["rate"]))
    step_ms = snapshot["klines"][0]["close_ms"] - snapshot["klines"][0]["open_ms"] + 1
    series = {}
    for symbol, rows in rows_by_symbol.items():
        attached = attach_funding_rows(rows, funding_by_symbol[symbol], step_ms=step_ms)
        series[symbol] = [
            {
                **row,
                "open_ts": datetime.fromtimestamp(row["open_ms"] / 1000, tz=timezone.utc),
            }
            for row in attached
        ]
    return series


def measure_factor_discovery(
    snapshot: Mapping,
    preregistration: Mapping,
    *,
    code_version: str | None = None,
) -> dict:
    """Run the pre-registered discovery measurement without touching holdout data."""
    measurement = preregistration["factor_measurement"]
    discovery = preregistration["discovery"]
    panel = study_factor_panel(
        series_from_snapshot(snapshot),
        measurement["hypotheses"],
        [{"name": "discovery", "start": discovery["start"], "end": discovery["end"]}],
        horizon=measurement["horizon"],
        min_symbols=measurement["min_symbols"],
        hac_lag=measurement["hac_lag"],
    )
    rows = panel["segments"][0]["rows"]
    return {
        "schema_version": 1,
        "artifact_type": "q7a_factor_discovery_results",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "code_version": _code_version() if code_version is None else code_version,
        "snapshot_sha256": snapshot["sha256"],
        "preregistration_sha256": preregistration["sha256"],
        "panel": panel,
        "selection": select_discovery_factors(rows),
    }
