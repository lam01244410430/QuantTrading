from datetime import datetime, timezone
from decimal import Decimal

import pytest

from backend.q7a_batch import measure_factor_discovery, series_from_snapshot
from backend.research_data import SnapshotError, build_snapshot, normalize_klines
from backend.research_governance import build_q7a_preregistration

START = 1_704_067_200_000
STEP = 86_400_000


def raw_kline(open_ms):
    return [
        open_ms, "105", "110", "95", "101", "10",
        open_ms + STEP - 1, "1000", 1, "4", "400", 0,
    ]


def small_snapshot(*, dense_funding=False):
    rows = normalize_klines([raw_kline(START + index * STEP) for index in range(3)], "BTCUSDT", "1d")
    funding = [{"symbol": "BTCUSDT", "funding_time_ms": START + STEP + 1000, "rate": "0.0001"}]
    if dense_funding:
        funding = [
            {"symbol": "BTCUSDT", "funding_time_ms": START + index * (8 * 3_600_000), "rate": "0.0001"}
            for index in range(9)
        ]
    return build_snapshot(
        rows,
        funding,
        symbols=["BTCUSDT"],
        interval="1d",
        start_ms=START,
        end_ms=START + 3 * STEP,
        source={"kind": "test"},
    )


def test_series_from_snapshot_preserves_clock_and_no_lookahead_funding():
    series = series_from_snapshot(small_snapshot())
    rows = series["BTCUSDT"]

    assert [row["open_ms"] for row in rows] == [START, START + STEP, START + 2 * STEP]
    assert rows[0]["open_ts"] == datetime.fromtimestamp(START / 1000, tz=timezone.utc)
    assert rows[0]["funding"] == []
    assert rows[1]["funding"] == [(START + STEP + 1000, Decimal("0.0001"))]
    assert rows[1]["close_ms"] == START + 2 * STEP - 1


def test_series_from_snapshot_rejects_tampered_input():
    snapshot = small_snapshot()
    snapshot["klines"][0]["close"] = "109"

    with pytest.raises(SnapshotError, match="sha256 mismatch"):
        series_from_snapshot(snapshot)


def test_measure_factor_discovery_uses_registered_segment_and_hashes(monkeypatch):
    snapshot = small_snapshot(dense_funding=True)
    preregistration = build_q7a_preregistration(
        snapshot_sha256=snapshot["sha256"], code_version="commit",
    )
    preregistration["sha256"] = "pre-hash"
    captured = {}

    def fake_panel(series, hypotheses, segments, **kwargs):
        captured["series_symbols"] = list(series)
        captured["hypotheses"] = hypotheses
        captured["segments"] = segments
        captured["kwargs"] = kwargs
        return {"segments": [{"rows": [{"id": "F01", "feature": "momentum"}]}]}

    def fake_selection(rows):
        captured["selection_rows"] = rows
        return {"status": "pass", "selected_ids": ["F01"]}

    monkeypatch.setattr("backend.q7a_batch.study_factor_panel", fake_panel)
    monkeypatch.setattr("backend.q7a_batch.select_discovery_factors", fake_selection)
    result = measure_factor_discovery(snapshot, preregistration, code_version="commit")

    assert result["snapshot_sha256"] == snapshot["sha256"]
    assert result["preregistration_sha256"] == "pre-hash"
    assert result["selection"] == {"status": "pass", "selected_ids": ["F01"]}
    assert captured["series_symbols"] == ["BTCUSDT"]
    assert captured["segments"] == [{
        "name": "discovery",
        "start": "2021-03-02T00:00:00+00:00",
        "end": "2023-01-01T00:00:00+00:00",
    }]
    assert captured["kwargs"] == {"horizon": 3, "min_symbols": 8, "hac_lag": 3}
    assert len(captured["hypotheses"]) == 10
    assert datetime.fromisoformat(result["created_at"]).tzinfo == timezone.utc

def test_measure_factor_discovery_rejects_funding_gaps():
    snapshot = small_snapshot(dense_funding=True)
    snapshot["funding_prints"].pop(4)
    snapshot.pop("sha256")
    coverage_times = [row["funding_time_ms"] for row in snapshot["funding_prints"]]
    snapshot["coverage"]["symbols"]["BTCUSDT"]["funding_prints"] = len(coverage_times)
    snapshot["coverage"]["symbols"]["BTCUSDT"]["funding_max_gap_ms"] = max(
        later - earlier for earlier, later in zip(coverage_times, coverage_times[1:])
    )
    snapshot["sha256"] = build_snapshot(
        snapshot["klines"], snapshot["funding_prints"], symbols=["BTCUSDT"], interval="1d",
        start_ms=START, end_ms=START + 3 * STEP, source={"kind": "test"},
    )["sha256"]
    preregistration = build_q7a_preregistration(
        snapshot_sha256=snapshot["sha256"], code_version="commit",
    )
    preregistration["sha256"] = "pre-hash"

    with pytest.raises(SnapshotError, match="incomplete funding coverage"):
        measure_factor_discovery(snapshot, preregistration, code_version="commit")

    sparse = small_snapshot()
    sparse_preregistration = build_q7a_preregistration(
        snapshot_sha256=sparse["sha256"], code_version="commit",
    )
    sparse_preregistration["sha256"] = "pre-hash"
    with pytest.raises(SnapshotError, match="incomplete funding coverage"):
        measure_factor_discovery(sparse, sparse_preregistration, code_version="commit")
