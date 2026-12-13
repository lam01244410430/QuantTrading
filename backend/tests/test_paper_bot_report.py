import csv
import json
import socket
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from hashlib import sha256
from uuid import UUID

import pytest

from backend import paper_bot_report

J1 = str(UUID(int=1))
R2B = str(UUID(int=2))
OTHER = str(UUID(int=3))
OWNER = "fixture-owner"
DAY = date(2026, 12, 4)
STAMP = "2026-12-04T00:00:00Z"
AS_OF = "2026-12-05T00:15:00Z"
FIELDS = (
    "actions", "intents", "placed", "filled_spot_orders", "pending", "rejected",
    "expired", "cancelled", "stand_aside", "evidence",
)
HEADER = [
    "schema_version", "signal_day_utc", "as_of_utc",
    *(f"{role}_{field}" for role in ("j1", "r2b") for field in FIELDS),
    "clock_match",
]


def intent(number, bot_id, *, status="placed", market="spot", action="BUY", order_id=None, **extra):
    return {
        "id": str(UUID(int=number)), "bot_id": bot_id, "open_ts": STAMP, "exchange": "binance",
        "market": market, "action": action, "status": status, "timeframe": "1d",
        "symbol": "BTCUSDT", "order_id": order_id, **extra,
    }


def order(number, bot_id=R2B, *, status="filled", **extra):
    return {
        "id": str(UUID(int=number)), "bot_id": bot_id, "username": OWNER, "symbol": "BTCUSDT",
        "side": "BUY", "status": status, **extra,
    }


def fill(order_id, quantity, *, seq=1, **extra):
    return {
        "order_id": order_id, "seq": seq, "quantity": quantity,
        "filled_at": "2026-12-05T00:03:00Z", **extra,
    }


@pytest.fixture
def bundle():
    partial = order(100, status="partially_filled", filled_quantity="0.2")
    filled = order(101, status="filled", filled_quantity="1")
    open_order = order(102, status="open", filled_quantity="0")
    return {
        "scope": {"owner": OWNER, "j1_bot_id": J1, "r2b_bot_id": R2B},
        "as_of_utc": AS_OF,
        "bots": [
            {"id": J1, "username": OWNER, "venue": "paper"},
            {"id": R2B, "username": OWNER, "venue": "paper"},
        ],
        "intents": [
            intent(10, J1, market="futures", action="SELL", detail="hedge_executed"),
            intent(11, J1, market="futures", action="BUY", detail="stale_candle", status="expired"),
            intent(12, J1, action="SELL", status="pending"),
            intent(20, R2B, order_id=partial["id"], symbol="ETHUSDT"),
            intent(21, R2B, order_id=filled["id"]),
            intent(22, R2B, order_id=open_order["id"], symbol="BNBUSDT"),
            intent(23, R2B, action="SELL", status="rejected"),
            intent(24, R2B, action="SELL", status="cancelled", symbol="ETHUSDT"),
        ],
        "orders": [{**partial, "symbol": "ETHUSDT"}, filled, {**open_order, "symbol": "BNBUSDT"}],
        "fills": [
            fill(partial["id"], "0.2"), fill(filled["id"], "0.3"),
            fill(filled["id"], "0.7", seq=2), fill(open_order["id"], "0"),
        ],
    }


def write_input(tmp_path, bundle, name="paper-bots.json"):
    path = tmp_path / name
    path.write_text(json.dumps(bundle), encoding="utf-8")
    return path


def _job(source, out_dir, *args):
    return subprocess.run(
        [sys.executable, "-m", "backend.paper_bot_report", "--input", str(source),
         "--out-dir", str(out_dir), *args],
        check=False, capture_output=True, text=True,
    )


def _row(path):
    with path.open(encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        assert reader.fieldnames == HEADER
        row, = reader
        return row


def test_daily_counts_each_intent_and_each_spot_order_with_a_positive_fill(tmp_path, bundle):
    source = write_input(tmp_path, bundle)

    path, = paper_bot_report.export_daily(source, DAY, DAY, tmp_path / "output")

    assert _row(path) == {
        "schema_version": "1", "signal_day_utc": str(DAY), "as_of_utc": AS_OF,
        "j1_actions": "spot_sell|hedge_open|hedge_close",
        "j1_intents": "3", "j1_placed": "1", "j1_filled_spot_orders": "0",
        "j1_pending": "1", "j1_rejected": "0", "j1_expired": "1", "j1_cancelled": "0",
        "j1_stand_aside": "", "j1_evidence": "observed",
        "r2b_actions": "spot_buy|spot_sell",
        "r2b_intents": "5", "r2b_placed": "3", "r2b_filled_spot_orders": "2",
        "r2b_pending": "0", "r2b_rejected": "1", "r2b_expired": "0", "r2b_cancelled": "1",
        "r2b_stand_aside": "", "r2b_evidence": "observed", "clock_match": "true",
    }


def test_scope_filters_foreign_rows_at_each_join_and_ignores_unrelated_orders(tmp_path, bundle):
    foreign_bot = str(UUID(int=4))
    wrong_owner = order(103, username="other-owner", symbol="SOLUSDT")
    wrong_venue = order(104, venue="testnet", symbol="XRPUSDT")
    wrong_bot = order(105, bot_id=J1, symbol="ADAUSDT")
    unlinked = order(106)
    bundle["bots"] += [
        {"id": OTHER, "username": OWNER, "venue": "testnet"},
        {"id": foreign_bot, "username": "other-owner", "venue": "paper"},
    ]
    bundle["intents"] += [
        intent(30, OTHER), intent(31, foreign_bot),
        intent(32, R2B, username="other-owner"), intent(33, J1, venue="live"),
        *[intent(34 + index, R2B, order_id=row["id"], symbol=row["symbol"])
          for index, row in enumerate((wrong_owner, wrong_venue, wrong_bot))],
    ]
    bundle["orders"] += [wrong_owner, wrong_venue, wrong_bot, unlinked]
    bundle["fills"] += [
        *[fill(row["id"], "1") for row in (wrong_owner, wrong_venue, wrong_bot, unlinked)],
        fill(bundle["orders"][2]["id"], "1", seq=2, username="other-owner"),
        fill(bundle["orders"][2]["id"], "1", seq=3, venue="live"),
        fill(bundle["orders"][2]["id"], "1", seq=4, bot_id=J1),
    ]
    source = write_input(tmp_path, bundle)

    path, = paper_bot_report.export_daily(source, DAY, DAY, tmp_path / "output")

    row = _row(path)
    assert row["j1_intents"] == "3"
    assert row["r2b_intents"] == "8"
    assert row["r2b_placed"] == "6"
    assert row["r2b_filled_spot_orders"] == "2"


@pytest.mark.parametrize("problem", ["same-id", "other-owner", "other-venue", "missing-bot", "wrong-ids"])
def test_scope_requires_two_confirmed_paper_bots_under_the_bundle_owner(tmp_path, bundle, problem):
    args = ()
    if problem == "same-id":
        bundle["scope"]["r2b_bot_id"] = J1
    elif problem == "other-owner":
        bundle["bots"][0]["username"] = "other-owner"
    elif problem == "other-venue":
        bundle["bots"][1]["venue"] = "testnet"
    elif problem == "missing-bot":
        bundle["bots"].pop()
    else:
        args = ("--j1-bot-id", R2B, "--r2b-bot-id", J1)
    source = write_input(tmp_path, bundle)
    out_dir = tmp_path / "output"

    run = _job(source, out_dir, "--date", str(DAY), *args)

    assert run.returncode != 0
    assert "scope" in run.stderr.lower()
    assert not out_dir.exists()


def test_coverage_includes_each_utc_day_and_leaves_stand_aside_unknown(tmp_path, bundle):
    # This open is on December 3 in the input offset and on December 4 UTC.
    bundle["intents"] = [intent(30, J1, open_ts="2026-12-03T19:00:00-05:00")]
    source = write_input(tmp_path, bundle)
    out_dir = tmp_path / "output"

    run = _job(
        source, out_dir, "--start-date", "2026-12-03", "--end-date", "2026-12-05",
        "--j1-bot-id", J1, "--r2b-bot-id", R2B,
    )

    assert run.returncode == 0, run.stderr
    paths = sorted(out_dir.glob("*/*/paper_bot_daily.csv"))
    assert len(paths) == 3
    assert [path.parent.parent.name for path in paths] == [
        "2026-12-03", "2026-12-04", "2026-12-05",
    ]
    rows = [_row(path) for path in paths]
    assert [row["j1_evidence"] for row in rows] == ["no_evidence", "observed", "no_evidence"]
    assert [row["j1_intents"] for row in rows] == ["0", "1", "0"]
    for row in rows:
        assert row["j1_stand_aside"] == row["r2b_stand_aside"] == row["clock_match"] == ""
        assert row["r2b_evidence"] == "no_evidence"
        assert row["r2b_actions"] == ""
        assert row["r2b_intents"] == "0"


@pytest.mark.parametrize("different", [
    {"exchange": "other-source"}, {"timeframe": "1h"}, {"open_ts": "2026-12-04T01:00:00Z"},
])
def test_coverage_clock_match_requires_shared_source_timeframe_and_open_timestamp(tmp_path, bundle, different):
    bundle["intents"] = [intent(10, J1), intent(20, R2B, **different)]
    source = write_input(tmp_path, bundle)
    path, = paper_bot_report.export_daily(source, DAY, DAY, tmp_path / "output")

    assert _row(path)["clock_match"] == "false"


def test_coverage_uses_fill_rows_available_at_snapshot(tmp_path, bundle):
    bundle["fills"][0]["filled_at"] = "2026-12-05T00:16:00Z"
    source = write_input(tmp_path, bundle)
    path, = paper_bot_report.export_daily(source, DAY, DAY, tmp_path / "output")

    assert _row(path)["r2b_filled_spot_orders"] == "1"
    assert _row(path)["r2b_placed"] == "3"


def test_job_cli_and_offline_entrypoint_leave_input_unchanged(tmp_path, bundle, monkeypatch):
    source = write_input(tmp_path, bundle)
    before = sha256(source.read_bytes()).hexdigest()
    out_dir = tmp_path / "output"
    run = _job(source, out_dir, "--date", str(DAY))
    assert run.returncode == 0, run.stderr

    def forbidden(*args, **kwargs):
        pytest.fail("report accessed the network")

    monkeypatch.setattr(socket, "socket", forbidden)
    monkeypatch.setattr(socket, "create_connection", forbidden)
    path, = paper_bot_report.export_daily(source, DAY, DAY, out_dir)

    assert path == out_dir / str(DAY) / AS_OF / "paper_bot_daily.csv"
    assert list(path.parent.iterdir()) == [path]
    assert sha256(source.read_bytes()).hexdigest() == before


def test_retry_keeps_snapshot_immutable_and_accepts_new_as_of(tmp_path, bundle):
    source = write_input(tmp_path, bundle)
    out_dir = tmp_path / "output"

    def export(_):
        path, = paper_bot_report.export_daily(source, DAY, DAY, out_dir)
        return path

    with ThreadPoolExecutor(2) as pool:
        first, retry = list(pool.map(export, range(2)))
    assert first == retry
    before = first.read_bytes()
    assert export(None).read_bytes() == before

    # The same UTC instant, written with an offset, must use the same version key.
    bundle["as_of_utc"] = "2026-12-04T19:15:00-05:00"
    bundle["intents"].append(intent(50, J1, status="pending"))
    write_input(tmp_path, bundle)
    with pytest.raises(ValueError, match="different content"):
        export(None)

    bundle["as_of_utc"] = "2026-12-05T01:15:00Z"
    write_input(tmp_path, bundle)
    updated = export(None)

    assert updated != first
    assert _row(updated)["as_of_utc"] == bundle["as_of_utc"]
    assert int(_row(updated)["j1_pending"]) == int(_row(first)["j1_pending"]) + 1
    assert first.read_bytes() == before
    assert set(out_dir.glob("*/*/*")) == {first, updated}


def test_job_failed_publication_leaves_no_partial_csv(tmp_path, bundle, monkeypatch):
    source = write_input(tmp_path, bundle)
    out_dir = tmp_path / "output"

    def fail_link(*args):
        raise OSError("synthetic publish failure")

    monkeypatch.setattr(paper_bot_report.os, "link", fail_link)
    with pytest.raises(OSError, match="synthetic publish failure"):
        paper_bot_report.export_daily(source, DAY, DAY, out_dir)

    assert list(out_dir.glob("*/*/*")) == []


@pytest.mark.parametrize("date_args", [
    ("--start-date", "2026-12-04"), ("--end-date", "2026-12-04"),
    ("--start-date", "2026-12-05", "--end-date", "2026-12-04"),
    ("--date", "2026-12-04", "--end-date", "2026-12-05"),
])
def test_job_rejects_incomplete_or_reversed_date_range(tmp_path, bundle, date_args):
    source = write_input(tmp_path, bundle)
    out_dir = tmp_path / "output"
    run = _job(source, out_dir, *date_args)
    assert run.returncode != 0
    assert "date" in run.stderr
    assert not out_dir.exists()


def _decision(bot_id, **extra):
    return {
        "bot_id": bot_id, "candle_open_ts": STAMP, "recorded_at": "2026-12-04T00:01:00Z",
        "outcome": "stand_aside", "reason": "btc_regime", **extra,
    }


def _quiet_bundle(**extra):
    return {
        "scope": {"owner": OWNER, "j1_bot_id": J1, "r2b_bot_id": R2B},
        "as_of_utc": AS_OF,
        "bots": [
            {"id": J1, "username": OWNER, "venue": "paper"},
            {"id": R2B, "username": OWNER, "venue": "paper"},
        ],
        "intents": [], "orders": [], "fills": [], **extra,
    }


def test_stand_aside_recorded_day_is_distinguished_from_no_evidence(tmp_path):
    source = write_input(tmp_path, _quiet_bundle(decisions=[_decision(J1)]))

    path, = paper_bot_report.export_daily(source, DAY, DAY, tmp_path / "output")
    row = _row(path)
    assert row["j1_stand_aside"] == "true"
    assert row["j1_evidence"] == "stand_aside_recorded"
    assert row["r2b_stand_aside"] == ""
    assert row["r2b_evidence"] == "no_evidence"


def test_stand_aside_coverage_marks_only_the_recorded_day(tmp_path):
    from datetime import timedelta

    source = write_input(tmp_path, _quiet_bundle(decisions=[_decision(J1)]))

    paths = paper_bot_report.export_daily(
        source, DAY - timedelta(days=1), DAY + timedelta(days=1), tmp_path / "output")
    rows = [_row(path) for path in paths]
    assert [row["j1_stand_aside"] for row in rows] == ["", "true", ""]
    assert [row["j1_evidence"] for row in rows] == [
        "no_evidence", "stand_aside_recorded", "no_evidence",
    ]


def test_stand_aside_scope_filters_foreign_decisions(tmp_path):
    source = write_input(tmp_path, _quiet_bundle(decisions=[
        _decision(OTHER),
        _decision(J1, username="someone-else"),
        _decision(J1, venue="exchange"),
        _decision(J1, outcome="rebalanced"),
        _decision(J1, recorded_at="2026-12-06T00:00:00Z"),
        _decision(R2B, candle_open_ts="2026-12-06T00:00:00Z"),
    ]))

    path, = paper_bot_report.export_daily(source, DAY, DAY, tmp_path / "output")
    row = _row(path)
    assert row["j1_stand_aside"] == row["r2b_stand_aside"] == ""
    assert row["j1_evidence"] == row["r2b_evidence"] == "no_evidence"


def test_stand_aside_legacy_bundle_without_decisions_is_unchanged(tmp_path, bundle):
    source = write_input(tmp_path, bundle)

    path, = paper_bot_report.export_daily(source, DAY, DAY, tmp_path / "output")
    row = _row(path)
    assert row["j1_stand_aside"] == row["r2b_stand_aside"] == ""
    assert row["j1_evidence"] == row["r2b_evidence"] == "observed"
