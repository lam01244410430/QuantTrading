import io
import json
import zipfile
from decimal import Decimal
from hashlib import sha256

import httpx
import pytest

from backend.research_data import (
    SnapshotError,
    attach_funding_rows,
    build_snapshot,
    canonical_json_bytes,
    decimal_text,
    fetch_spot_klines,
    funding_rows_from_zip,
    normalize_klines,
    preflight_snapshot,
    read_snapshot,
    verify_snapshot,
    write_snapshot,
)

SYMBOLS = ("BTCUSDT", "ETHUSDT")
START = 1_704_067_200_000  # 2024-01-01T00:00:00Z
STEP = 86_400_000


def raw_kline(open_ms, *, close="101", volume="10", taker="4"):
    return [
        open_ms, "105", "110", "95", close, volume,
        open_ms + STEP - 1, "1000", 1, taker, "400", 0,
    ]


def rows_for(symbol, count=3):
    return normalize_klines([
        raw_kline(START + index * STEP, close=str(101 + index))
        for index in range(count)
    ], symbol, "1d")


def all_rows(count=3):
    return rows_for("BTCUSDT", count) + rows_for("ETHUSDT", count)


def funding(symbol="BTCUSDT", timestamp=None, rate="0.0001"):
    return [{
        "symbol": symbol,
        "funding_time_ms": START + 1000 if timestamp is None else timestamp,
        "rate": rate,
    }]


def snapshot(rows=None, funding_rows=(), end_count=3):
    return build_snapshot(
        all_rows(end_count) if rows is None else rows,
        funding_rows,
        symbols=SYMBOLS,
        interval="1d",
        start_ms=START,
        end_ms=START + end_count * STEP,
        source={"kind": "test"},
    )


def test_decimal_text_is_deterministic_and_non_exponent():
    assert decimal_text("0.0000100") == "0.00001"
    assert decimal_text("1E+4") == "10000"
    assert decimal_text("0") == "0"


def test_snapshot_fingerprint_is_stable_across_input_order_and_decimals():
    first_rows = all_rows()
    reordered = list(reversed([
        {**row, "open": "105.0", "volume": "10.00"} for row in first_rows
    ]))
    first = snapshot(first_rows, funding())
    second = snapshot(reordered, funding())

    assert first["sha256"] == second["sha256"]
    assert verify_snapshot(first) == []
    expected_payload = dict(first)
    expected_payload.pop("sha256")
    assert first["sha256"] == sha256(canonical_json_bytes(expected_payload)).hexdigest()


def test_snapshot_fingerprint_changes_when_input_changes():
    first = snapshot()
    changed_rows = all_rows()
    changed_rows[0] = {**changed_rows[0], "close": "102"}
    changed = snapshot(changed_rows)

    assert first["sha256"] != changed["sha256"]


def test_missing_edge_or_gap_bar_fails_closed():
    rows = all_rows()
    rows = [row for row in rows if not (row["symbol"] == "BTCUSDT" and row["open_ms"] == START)]

    with pytest.raises(SnapshotError, match="incomplete clock"):
        snapshot(rows)

    rows = all_rows()
    rows = [row for row in rows if not (row["symbol"] == "ETHUSDT" and row["open_ms"] == START + STEP)]
    with pytest.raises(SnapshotError, match="incomplete clock"):
        snapshot(rows)


def test_conflicting_duplicate_fails_but_identical_duplicate_is_deduped():
    rows = all_rows()
    rows.append(dict(rows[0]))
    result = snapshot(rows)
    assert sum(row["symbol"] == "BTCUSDT" and row["open_ms"] == START for row in result["klines"]) == 1

    rows = all_rows()
    rows.append({**rows[0], "close": "105"})
    with pytest.raises(SnapshotError, match="conflicting duplicate"):
        snapshot(rows)


def test_invalid_ohlc_envelope_and_taker_volume_fail():
    invalid = raw_kline(START)
    invalid[2] = "98"
    with pytest.raises(SnapshotError, match="OHLC envelope"):
        normalize_klines([invalid], "BTCUSDT", "1d")

    invalid = raw_kline(START, volume="10", taker="11")
    with pytest.raises(SnapshotError, match="taker-buy volume"):
        normalize_klines([invalid], "BTCUSDT", "1d")


def test_missing_taker_is_explicit_null_and_coverage_is_not_zero():
    rows = all_rows()
    rows[0] = {**rows[0], "taker_buy_volume": None}
    result = snapshot(rows)

    btc = result["coverage"]["symbols"]["BTCUSDT"]
    assert result["klines"][0]["taker_buy_volume"] is None
    assert btc["taker_missing"] == 1
    assert btc["taker_coverage"] == pytest.approx(2 / 3)


def test_funding_outside_window_or_conflicting_duplicate_fails():
    with pytest.raises(SnapshotError, match="outside window"):
        snapshot(funding_rows=funding(timestamp=START - 1))
    with pytest.raises(SnapshotError, match="unexpected funding symbol"):
        snapshot(funding_rows=funding(symbol="SOLUSDT"))

    duplicate = funding() + funding(rate="0.0002")
    with pytest.raises(SnapshotError, match="conflicting duplicate funding"):
        snapshot(funding_rows=duplicate)


def test_verify_snapshot_detects_tampering():
    result = snapshot(funding_rows=funding())
    tampered = json.loads(snapshot_json := json.dumps(result))
    tampered["klines"][0]["close"] = "199"

    assert verify_snapshot(result) == []
    assert "sha256 mismatch" in verify_snapshot(tampered)
    assert snapshot_json


def test_attach_funding_rows_uses_only_newly_available_prints():
    bars = [
        {"open_ms": START},
        {"open_ms": START + STEP},
        {"open_ms": START + 2 * STEP},
    ]
    prints = [
        (START + 1000, "0.1"),
        (START + STEP + 1000, "0.2"),
        (START + 2 * STEP + 1000, "0.3"),
    ]
    attached = attach_funding_rows(bars, prints, step_ms=STEP)

    assert [len(bar["funding"]) for bar in attached] == [1, 1, 1]
    assert attached[0]["funding"][0][0] == START + 1000
    assert attached[1]["funding"][0][0] == START + STEP + 1000
    assert attached[2]["funding"][0][0] == START + 2 * STEP + 1000
    assert all(bar["funding_first_ms"] == START + 1000 for bar in attached)


def test_funding_rows_from_zip_parses_official_archive_layout():
    payload = io.BytesIO()
    with zipfile.ZipFile(payload, "w") as archive:
        archive.writestr(
            "BTCUSDT-fundingRate-2024-01.csv",
            "calc_time,funding_interval_hours,last_funding_rate\n"
            f"{START},8,0.0001\n"
            f"{START + 1000},8,-0.0002\n",
        )

    assert funding_rows_from_zip(payload.getvalue()) == [
        (START, "0.0001"),
        (START + 1000, "-0.0002"),
    ]


def test_fetch_spot_klines_paginates_and_validates(monkeypatch):
    calls = []

    def handler(request):
        calls.append(dict(request.url.params))
        start = int(request.url.params["startTime"])
        if len(calls) == 1:
            payload = [raw_kline(start), raw_kline(start + STEP)]
        else:
            payload = [raw_kline(start)]
        return httpx.Response(200, json=payload)

    monkeypatch.setattr("backend.research_data.time.sleep", lambda _seconds: None)
    client = httpx.Client(transport=httpx.MockTransport(handler))
    rows = fetch_spot_klines(
        "BTCUSDT", "1d", START, START + 3 * STEP, client=client, page_limit=2,
    )

    assert [row["open_ms"] for row in rows] == [START, START + STEP, START + 2 * STEP]
    assert len(calls) == 2
    assert int(calls[1]["startTime"]) == START + 2 * STEP


def test_fetch_spot_klines_retries_429_once(monkeypatch):
    calls = []
    sleeps = []

    def handler(_request):
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(429, headers={"Retry-After": "0.1"})
        return httpx.Response(200, json=[raw_kline(START)])

    monkeypatch.setattr("backend.research_data.time.sleep", sleeps.append)
    client = httpx.Client(transport=httpx.MockTransport(handler))
    rows = fetch_spot_klines("BTCUSDT", "1d", START, START + STEP, client=client)

    assert len(rows) == 1
    assert len(calls) == 2
    assert sleeps == [0.1]


def test_preflight_reports_invalid_clock_without_raising():
    rows = [row for row in all_rows() if row["open_ms"] != START]
    report = preflight_snapshot(
        rows,
        symbols=SYMBOLS,
        interval="1d",
        start_ms=START,
        end_ms=START + 3 * STEP,
        source={"kind": "test"},
    )

    assert report["valid"] is False
    assert "incomplete clock" in report["errors"][0]
    assert report["sha256"] is None


def test_snapshot_round_trip_write_and_read(tmp_path):
    result = snapshot(funding_rows=funding())
    path = tmp_path / "snapshot.json"
    write_snapshot(result, path)

    assert read_snapshot(path) == json.loads(path.read_text())
    assert read_snapshot(path)["sha256"] == result["sha256"]

    tampered = json.loads(path.read_text())
    tampered["coverage"]["symbols"]["BTCUSDT"]["bars"] = 0
    path.write_text(json.dumps(tampered))
    with pytest.raises(SnapshotError, match="sha256 mismatch"):
        read_snapshot(path)

def test_attach_funding_rows_does_not_pull_pre_window_prints_into_first_bar():
    bars = [{"open_ms": START + STEP}]
    attached = attach_funding_rows(
        bars,
        [(START, "0.1"), (START + STEP, "0.2")],
        step_ms=STEP,
    )

    assert [rate for _, rate in attached[0]["funding"]] == [Decimal("0.2")]
