from datetime import datetime, timezone
from decimal import Decimal

import pytest

from backend.q7a_batch import (
    FundingEvidencePending,
    funding_verdict_pending,
    measure_factor_discovery,
    series_from_snapshot,
)
from backend.research_data import SnapshotError, build_snapshot, normalize_klines
from backend.research_governance import build_q7a_preregistration

START = 1_704_067_200_000
STEP = 86_400_000


def raw_kline(open_ms):
    return [
        open_ms, "105", "110", "95", "101", "10",
        open_ms + STEP - 1, "1000", 1, "4", "400", 0,
    ]


def small_snapshot(*, dense_funding=False, omit_funding_index=None):
    rows = normalize_klines([raw_kline(START + index * STEP) for index in range(3)], "BTCUSDT", "1d")
    funding = [{"symbol": "BTCUSDT", "funding_time_ms": START + STEP + 1000, "rate": "0.0001"}]
    if dense_funding:
        funding = [
            {"symbol": "BTCUSDT", "funding_time_ms": START + index * (8 * 3_600_000), "rate": "0.0001"}
            for index in range(9)
            if index != omit_funding_index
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
        captured["funding_present"] = "funding" in series["BTCUSDT"][0]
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
    assert captured["funding_present"] is True
    assert captured["segments"] == [{
        "name": "discovery",
        "start": "2021-03-02T00:00:00+00:00",
        "end": "2023-01-01T00:00:00+00:00",
    }]
    assert captured["kwargs"] == {"horizon": 3, "min_symbols": 8, "hac_lag": 3}
    assert len(captured["hypotheses"]) == 10
    assert datetime.fromisoformat(result["created_at"]).tzinfo == timezone.utc

def test_measure_factor_discovery_masks_funding_gaps_without_blocking_other_factors(monkeypatch):
    captured = {}

    def fake_panel(series, hypotheses, segments, **kwargs):
        captured["hypotheses"] = hypotheses
        captured["funding_present"] = "funding" in series["BTCUSDT"][0]
        captured["close_present"] = "close" in series["BTCUSDT"][0]
        return {"segments": [{"rows": []}]}

    monkeypatch.setattr("backend.q7a_batch.study_factor_panel", fake_panel)
    monkeypatch.setattr("backend.q7a_batch.select_discovery_factors", lambda rows: {"status": "fail"})
    _frozen_clock(monkeypatch, datetime(2026, 12, 31, tzinfo=timezone.utc))

    for snapshot, first_row_available in (
        (small_snapshot(dense_funding=True, omit_funding_index=4), True),
        (small_snapshot(), False),
    ):
        preregistration = build_q7a_preregistration(
            snapshot_sha256=snapshot["sha256"], code_version="commit",
        )
        preregistration["sha256"] = "pre-hash"
        result = measure_factor_discovery(snapshot, preregistration, code_version="commit")

        assert result["snapshot_sha256"] == snapshot["sha256"]
        assert captured["funding_present"] is first_row_available
        assert captured["close_present"] is True
        assert len(captured["hypotheses"]) == 10


def test_trailing_funding_archive_gap_makes_funding_family_missing(monkeypatch):
    captured = {}

    def fake_panel(series, hypotheses, segments, **kwargs):
        captured["funding_rows"] = sum("funding" in row for row in series["BTCUSDT"])
        captured["close_present"] = all("close" in row for row in series["BTCUSDT"])
        return {"segments": [{"rows": []}]}

    monkeypatch.setattr("backend.q7a_batch.study_factor_panel", fake_panel)
    monkeypatch.setattr("backend.q7a_batch.select_discovery_factors", lambda rows: {"status": "fail"})
    _frozen_clock(monkeypatch, datetime(2026, 12, 31, tzinfo=timezone.utc))

    interior_gap = small_snapshot(dense_funding=True, omit_funding_index=4)
    trailing_gap = small_snapshot(dense_funding=True, omit_funding_index=8)
    trailing_gap = build_snapshot(
        trailing_gap["klines"],
        [row for row in trailing_gap["funding_prints"] if row["funding_time_ms"] < START + STEP],
        symbols=["BTCUSDT"],
        interval="1d",
        start_ms=START,
        end_ms=START + 3 * STEP,
        source={"kind": "test"},
    )
    expected = (
        (interior_gap, {"status": "measured"}, True),
        (trailing_gap, {"status": "missing", "reason": "trailing_archive_gap", "symbols": ["BTCUSDT"]}, False),
    )
    for snapshot, evidence, has_funding in expected:
        preregistration = build_q7a_preregistration(
            snapshot_sha256=snapshot["sha256"], code_version="commit",
        )
        preregistration["sha256"] = "pre-hash"
        result = measure_factor_discovery(snapshot, preregistration, code_version="commit")

        assert result["funding_evidence"] == evidence
        assert (captured["funding_rows"] > 0) is has_funding
        assert captured["close_present"] is True


def _frozen_clock(monkeypatch, moment):
    class FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return moment if tz is None else moment.astimezone(tz)

    monkeypatch.setattr("backend.q7a_batch.datetime", FrozenDatetime)


def _trailing_gap_snapshot():
    dense = small_snapshot(dense_funding=True)
    return build_snapshot(
        dense["klines"],
        [row for row in dense["funding_prints"] if row["funding_time_ms"] < START + STEP],
        symbols=["BTCUSDT"],
        interval="1d",
        start_ms=START,
        end_ms=START + 3 * STEP,
        source={"kind": "test"},
    )


def test_trailing_funding_gap_before_verdict_date_refuses_to_measure(monkeypatch):
    # Plan §7.5(2): wait until the 31/12/2026 freeze before a trailing archive gap
    # becomes missing evidence; measuring on 20/12 must not record that verdict.
    monkeypatch.setattr("backend.q7a_batch.study_factor_panel", lambda *a, **k: {"segments": [{"rows": []}]})
    monkeypatch.setattr("backend.q7a_batch.select_discovery_factors", lambda rows: {"status": "fail"})
    snapshot = _trailing_gap_snapshot()
    preregistration = build_q7a_preregistration(snapshot_sha256=snapshot["sha256"], code_version="commit")
    preregistration["sha256"] = "pre-hash"

    _frozen_clock(monkeypatch, datetime(2026, 12, 20, 15, tzinfo=timezone.utc))
    with pytest.raises(FundingEvidencePending, match="2026-12-31"):
        measure_factor_discovery(snapshot, preregistration, code_version="commit")
    assert funding_verdict_pending(snapshot, preregistration)

    _frozen_clock(monkeypatch, datetime(2026, 12, 31, tzinfo=timezone.utc))
    assert not funding_verdict_pending(snapshot, preregistration)
    result = measure_factor_discovery(snapshot, preregistration, code_version="commit")
    assert result["funding_evidence"]["status"] == "missing"


def test_complete_funding_archive_is_never_pending(monkeypatch):
    snapshot = small_snapshot(dense_funding=True, omit_funding_index=4)
    preregistration = build_q7a_preregistration(snapshot_sha256=snapshot["sha256"], code_version="commit")
    _frozen_clock(monkeypatch, datetime(2026, 12, 20, tzinfo=timezone.utc))
    assert not funding_verdict_pending(snapshot, preregistration)
