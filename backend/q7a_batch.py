"""Q7-A batch preparation and discovery measurement helpers."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timezone

from .alpha_study import select_discovery_factors, study_factor_panel
from .manifest import _code_version
from .research_data import SnapshotError, attach_funding_rows, verify_snapshot

# UM funding prints are at most eight hours apart. A minute of tolerance avoids
# rejecting exact exchange timestamps while still catching one missing print,
# whose observed gap is sixteen hours.
MAX_FUNDING_GAP_MS = 8 * 3_600_000 + 60_000


def _has_complete_funding(times: Sequence[int], start_ms: int, end_ms: int) -> bool:
    if not times:
        return False
    bounds = [start_ms, *times, end_ms]
    return all(later - earlier <= MAX_FUNDING_GAP_MS for earlier, later in zip(bounds, bounds[1:]))


def validate_funding_coverage(snapshot: Mapping) -> None:
    """Fail closed when funding hypotheses would be measured on partial prints."""
    start_ms = int(snapshot["window"]["start_ms"])
    end_ms = int(snapshot["window"]["end_ms"])
    incomplete = []
    for symbol in snapshot["symbols"]:
        times = sorted(
            int(row["funding_time_ms"])
            for row in snapshot.get("funding_prints", [])
            if row["symbol"] == symbol
        )
        if not _has_complete_funding(times, start_ms, end_ms):
            incomplete.append(symbol)
    if incomplete:
        raise SnapshotError("incomplete funding coverage for " + ",".join(incomplete))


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
    if any(hypothesis["feature"] == "funding_rate" for hypothesis in measurement["hypotheses"]):
        validate_funding_coverage(snapshot)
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
