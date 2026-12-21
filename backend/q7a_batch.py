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

# Plan §7.5(2): a trailing funding archive gap becomes missing evidence only from
# the 31/12/2026 freeze date; before that the measurement waits.
FUNDING_VERDICT_DATE = datetime(2026, 12, 31, tzinfo=timezone.utc)


class FundingEvidencePending(RuntimeError):
    """The funding archive is incomplete and the registered verdict date has not come."""


def _funding_gap_intervals(times: Sequence[int], start_ms: int, end_ms: int) -> list[tuple[int, int]]:
    if not times:
        return [(start_ms, end_ms)]
    intervals = []
    if times[0] - start_ms > MAX_FUNDING_GAP_MS:
        intervals.append((start_ms, times[0]))
    intervals.extend(
        (earlier, later)
        for earlier, later in zip(times, times[1:])
        if later - earlier > MAX_FUNDING_GAP_MS
    )
    if end_ms - times[-1] > MAX_FUNDING_GAP_MS:
        intervals.append((times[-1], end_ms))
    return intervals


def mask_incomplete_funding(series: dict[str, list[dict]], snapshot: Mapping) -> None:
    """Mark only bar buckets intersecting funding gaps as unavailable."""
    start_ms = int(snapshot["window"]["start_ms"])
    end_ms = int(snapshot["window"]["end_ms"])
    for symbol in snapshot["symbols"]:
        times = sorted(
            int(row["funding_time_ms"])
            for row in snapshot.get("funding_prints", [])
            if row["symbol"] == symbol
        )
        intervals = _funding_gap_intervals(times, start_ms, end_ms)
        if not intervals:
            continue
        for row in series[symbol]:
            if any(row["open_ms"] < end and row["close_ms"] > start for start, end in intervals):
                row.pop("funding", None)
                row.pop("funding_first_ms", None)


def trailing_funding_gap_symbols(snapshot: Mapping) -> list[str]:
    """Symbols whose funding archive stops before the snapshot window ends."""
    end_ms = int(snapshot["window"]["end_ms"])
    last_print = {symbol: None for symbol in snapshot["symbols"]}
    for row in snapshot.get("funding_prints", []):
        time_ms = int(row["funding_time_ms"])
        current = last_print.get(row["symbol"])
        if current is None or time_ms > current:
            last_print[row["symbol"]] = time_ms
    return [
        symbol for symbol, time_ms in last_print.items()
        if time_ms is None or end_ms - time_ms > MAX_FUNDING_GAP_MS
    ]


def drop_all_funding(series: dict[str, list[dict]]) -> None:
    for rows in series.values():
        for row in rows:
            row.pop("funding", None)
            row.pop("funding_first_ms", None)


def funding_verdict_pending(snapshot: Mapping, preregistration: Mapping) -> bool:
    measures_funding = any(
        hypothesis["feature"] == "funding_rate"
        for hypothesis in preregistration["factor_measurement"]["hypotheses"]
    )
    return (
        measures_funding
        and bool(trailing_funding_gap_symbols(snapshot))
        and datetime.now(timezone.utc) < FUNDING_VERDICT_DATE
    )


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
    series = series_from_snapshot(snapshot)
    funding_evidence = {"status": "not_tested"}
    if any(hypothesis["feature"] == "funding_rate" for hypothesis in measurement["hypotheses"]):
        # Plan decision 2 (§7.2): an unpublished trailing archive makes the whole
        # funding family missing evidence (undefined, p=1 in BH/Holm), not a partial
        # measurement on the covered prefix.
        missing = trailing_funding_gap_symbols(snapshot)
        if missing and funding_verdict_pending(snapshot, preregistration):
            raise FundingEvidencePending(
                f"funding archive incomplete for {', '.join(missing)}; "
                f"wait until {FUNDING_VERDICT_DATE.date().isoformat()} (plan §7.5(2))"
            )
        if missing:
            drop_all_funding(series)
            funding_evidence = {"status": "missing", "reason": "trailing_archive_gap", "symbols": missing}
        else:
            mask_incomplete_funding(series, snapshot)
            funding_evidence = {"status": "measured"}
    panel = study_factor_panel(
        series,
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
        "funding_evidence": funding_evidence,
        "panel": panel,
        "selection": select_discovery_factors(rows),
    }
