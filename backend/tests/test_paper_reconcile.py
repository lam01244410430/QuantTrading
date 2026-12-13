import csv
import json
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

import pytest

from backend.paper_reconcile import export_bundle, reconcile

FIXTURE = Path(__file__).parent / "fixtures" / "paper_reconcile" / "paper-account.json"


@pytest.fixture
def bundle():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def check(report, kind, ref):
    return next(row for row in report["checks"] if (row["kind"], row["ref"]) == (kind, ref))


def add_order(bundle, **fields):
    order = {
        "id": "00000000-0000-0000-0000-000000000004",
        "symbol": "BTCUSDT",
        "side": "BUY",
        "type": "LIMIT",
        "status": "open",
        "created_at": "2026-01-01T01:00:00+01:00",
        "updated_at": bundle["as_of_utc"],
        "quantity": "1",
        "filled_quantity": "0",
        "reserved": "10.01",
        "limit_price": "10",
        **fields,
    }
    bundle["orders"].append(order)
    return order


def run_cli(input_path, out_dir):
    return subprocess.run(
        [sys.executable, "-m", "backend.paper_reconcile", "--input", str(input_path),
         "--out-dir", str(out_dir)],
        check=False, capture_output=True, text=True,
    )


def test_spot_worked_example(bundle):
    report = reconcile(bundle)
    assert report["schema_version"] == 1
    assert report["baseline_id"] == "start"
    assert report["as_of_utc"] == "2026-01-01T00:03:00Z"
    assert report["status"] == "ok"
    totals = report["totals"]
    assert Decimal(totals["total_fees_usdt"]) == Decimal("0.255")
    assert Decimal(totals["cash_free_usdt"]) == Decimal("9854.745")
    assert Decimal(totals["cash_locked_usdt"]) == 0
    assert Decimal(totals["positions"]["BTC"]) == Decimal("1.5")
    assert Decimal(totals["nav_usdt"]) == Decimal("10019.745")
    assert check(report, "nav", "USDT")["status"] == "ok"


def test_spot_comparison_keeps_small_deltas_at_large_magnitudes(bundle):
    bundle["baseline"]["cash_usdt"] = "100000000000000000000000000.000000001"
    bundle["orders"] = bundle["fills"] = []
    bundle["balances"] = [
        {"asset": "USDT", "free": "100000000000000000000000000", "locked": "0"}
    ]
    row = check(reconcile(bundle), "cash_free", "USDT")
    assert row["status"] == "mismatch"
    assert Decimal(row["delta"]) == Decimal("-0.000000001")


def test_export_journal_columns_rows_and_deterministic_bytes(bundle, tmp_path):
    add_order(bundle)
    bundle["fills"][1]["liquidity"] = "maker"
    original = json.dumps(bundle)
    report = export_bundle(bundle, tmp_path)
    files = {path.name: path.read_bytes() for path in tmp_path.iterdir()}
    assert export_bundle(bundle, tmp_path) == report
    assert {path.name: path.read_bytes() for path in tmp_path.iterdir()} == files
    assert json.dumps(bundle) == original
    assert set(files) == {"paper_orders.csv", "paper_fills.csv", "paper_reconciliation.json"}

    orders = list(csv.DictReader(files["paper_orders.csv"].decode().splitlines()))
    assert list(orders[0]) == (
        "schema_version order_id bot_id symbol side type status created_at updated_at "
        "qty filled_qty reserved fee_usdt limit_price stop_price avg_fill_price"
    ).split()
    assert [row["order_id"] for row in orders] == [order["id"] for order in bundle["orders"]]
    assert orders[0]["bot_id"] == orders[0]["limit_price"] == ""
    assert orders[2]["fee_usdt"] == orders[2]["avg_fill_price"] == ""
    assert orders[2]["created_at"] == "2026-01-01T00:00:00Z"

    fills = list(csv.DictReader(files["paper_fills.csv"].decode().splitlines()))
    assert list(fills[0]) == "schema_version order_id seq filled_at price qty fee_usdt liquidity".split()
    assert [(row["order_id"], row["seq"]) for row in fills] == [
        (row["order_id"], "1") for row in bundle["fills"]
    ]
    assert {row["liquidity"] for row in fills} == {"taker"}
    assert report["journal"]["source_maker_fills"] == [
        {"order_id": bundle["fills"][1]["order_id"], "seq": 1}
    ]
    assert json.loads(files["paper_reconciliation.json"]) == report


def test_tampered_fills_report_qty_and_fee_mismatches(bundle):
    fill = bundle["fills"][0]
    fill.update(quantity="1.9", fee="0.19")
    report = reconcile(bundle)
    assert report["status"] == "mismatch"
    for kind, delta in (("filled_qty", "-0.1"), ("fee", "-0.01")):
        row = check(report, kind, fill["order_id"])
        assert row["status"] == "mismatch"
        assert Decimal(row["delta"]) == Decimal(delta)


def test_missing_fills_and_sequence_gaps_are_reported(bundle):
    fill = bundle["fills"][0]
    fill["seq"] = 2
    report = reconcile(bundle)
    assert check(report, "fill_sequence", fill["order_id"])["status"] == "mismatch"
    bundle["fills"].pop(0)
    report = reconcile(bundle)
    assert check(report, "filled_qty", fill["order_id"])["status"] == "mismatch"
    assert "missing" in check(report, "filled_qty", fill["order_id"])["reason"]


def test_missing_fills_remain_a_mismatch_with_large_tolerance(bundle):
    fill = bundle["fills"].pop()
    bundle["tolerance"] = "1"
    assert check(reconcile(bundle), "filled_qty", fill["order_id"])["status"] == "mismatch"


def test_duplicate_and_orphan_fills_are_reported_and_export_keys_are_unique(bundle, tmp_path):
    fill = bundle["fills"][0]
    bundle["fills"].append({**fill, "fee": "0"})
    bundle["fills"].append({**fill, "order_id": "orphan"})
    report = export_bundle(bundle, tmp_path)
    assert report["status"] == "mismatch"
    assert check(report, "duplicate_fill", f"{fill['order_id']}:1")["status"] == "mismatch"
    assert check(report, "orphan_fill", "orphan:1")["status"] == "mismatch"
    assert report["totals"]["cash_free_usdt"] is None
    with (tmp_path / "paper_fills.csv").open(newline="", encoding="utf-8") as stream:
        fills = list(csv.DictReader(stream))
    assert len({(row["order_id"], row["seq"]) for row in fills}) == len(fills) == 3


@pytest.mark.parametrize("rows, field", [("orders", "owner"), ("fills", "venue"), ("balances", "username")])
def test_export_rejects_mixed_identity_without_touching_outputs(bundle, tmp_path, rows, field):
    export_bundle(bundle, tmp_path)
    before = {path.name: path.read_bytes() for path in tmp_path.iterdir()}
    bundle[rows][0][field] = "different"
    with pytest.raises(ValueError, match=field):
        export_bundle(bundle, tmp_path)
    assert {path.name: path.read_bytes() for path in tmp_path.iterdir()} == before


def test_reservation_partial_cancel_and_open_orders_at_cutoff(bundle):
    buy = add_order(bundle, reserved="25", quantity="0.3", filled_quantity="0.1",
                    fee="0", status="partially_filled", limit_price="100")
    # A partially filled canceled sell still contributes its fill, but releases its reserve.
    bundle["orders"][1].update(type="LIMIT", status="cancelled", quantity="0.9", limit_price="110")
    bundle["fills"].append({
        "order_id": buy["id"], "seq": 1, "price": "100", "quantity": "0.1",
        "fee": "0", "filled_at": buy["updated_at"],
    })
    add_order(bundle, id="open-sell", side="SELL", quantity="0.2", reserved="0.2")
    bundle["balances"] = [
        {"asset": "USDT", "free": "9819.745", "locked": "25"},
        {"asset": "BTC", "free": "1.4", "locked": "0.2"},
    ]
    report = reconcile(bundle)
    assert report["status"] == "ok"
    assert Decimal(report["totals"]["cash_locked_usdt"]) == 25
    assert Decimal(report["totals"]["cash_free_usdt"]) == Decimal("9819.745")
    assert Decimal(report["totals"]["positions"]["BTC"]) == Decimal("1.6")
    assert Decimal(report["totals"]["nav_usdt"]) == Decimal("10020.745")
    bundle["orders"][1]["reserved"] = "0.1"
    bundle["orders"][-1]["reserved"] = "0.3"
    report = reconcile(bundle)
    assert check(report, "order_reserve", bundle["orders"][1]["id"])["status"] == "mismatch"
    assert check(report, "order_reserve", "open-sell")["status"] == "mismatch"
    assert check(report, "reserve", "BTC")["status"] == "mismatch"


def test_spot_replay_rounds_per_explicit_batch_and_uses_charged_fee(bundle):
    first = bundle["fills"][0]
    first.update(quantity="1", price="100.000000004", fee="0", batch_id="A")
    bundle["fills"].append({**first, "seq": 2})
    bundle["orders"][0]["fee"] = "0"
    bundle["balances"][0]["free"] = "9854.94499999"
    report = reconcile(bundle)
    assert report["status"] == "ok"
    assert Decimal(report["totals"]["cash_free_usdt"]) == Decimal("9854.94499999")
    assert Decimal(report["totals"]["total_fees_usdt"]) == Decimal("0.055")
    bundle["fills"][-1]["batch_id"] = "B"
    assert check(reconcile(bundle), "cash_free", "USDT")["status"] == "mismatch"


def test_spot_missing_batch_affects_cash_and_nav_but_not_fill_sums(bundle):
    first = bundle["fills"][0]
    first.update(quantity="1", fee="0.1")
    bundle["fills"].append({**first, "seq": 2})
    report = reconcile(bundle)
    assert report["status"] == "insufficient_evidence"
    assert check(report, "filled_qty", first["order_id"])["status"] == "ok"
    assert check(report, "fee", first["order_id"])["status"] == "ok"
    assert check(report, "position", "BTC")["status"] == "ok"
    assert "batch" in check(report, "cash_free", "USDT")["reason"]
    assert report["totals"]["nav_usdt"] is None


def test_spot_migration_fills_do_not_prove_independent_settlement(bundle):
    first = bundle["fills"][0]
    first["aggregated"] = True
    report = reconcile(bundle)
    assert report["status"] == "insufficient_evidence"
    assert "aggregated" in check(report, "filled_qty", first["order_id"])["reason"]
    assert check(report, "fee", first["order_id"])["status"] == "insufficient_evidence"
    assert check(report, "position", "BTC")["status"] == "insufficient_evidence"
    assert report["totals"]["nav_usdt"] is None


def test_spot_replay_uses_only_fills_after_the_baseline_cutoff(bundle):
    bundle["baseline"].update(as_of_utc=bundle["fills"][0]["filled_at"],
                              cash_usdt="9799.8", positions={"BTC": "2"})
    report = reconcile(bundle)
    assert report["status"] == "ok"
    assert Decimal(report["totals"]["cash_free_usdt"]) == Decimal("9854.745")


def test_spot_without_baseline_preserves_observed_nav_but_claims_no_replay(bundle):
    bundle["baseline"] = None
    report = reconcile(bundle)
    assert report["status"] == "insufficient_evidence"
    assert report["baseline_id"] is None
    assert report["totals"]["cash_free_usdt"] is report["totals"]["nav_usdt"] is None
    assert "baseline" in check(report, "position", "BTC")["reason"]
    assert Decimal(check(report, "nav", "USDT")["observed"]) == Decimal("10019.745")
    assert check(report, "reserve", "USDT")["status"] == "ok"


@pytest.mark.parametrize("timestamp, reason", [
    (None, "missing"),
    ("2025-12-31T23:57:59Z", "stale"),
    ("2026-01-01T00:03:01Z", "after cutoff"),
])
def test_marks_missing_stale_and_future_leave_nav_unknown(bundle, timestamp, reason):
    if timestamp is None:
        bundle["marks"].clear()
    else:
        bundle["marks"]["BTCUSDT"]["as_of_utc"] = timestamp
    report = reconcile(bundle)
    assert report["status"] == "insufficient_evidence"
    nav = check(report, "nav", "USDT")
    assert reason in nav["reason"]
    assert nav["observed"] is nav["expected"] is report["totals"]["nav_usdt"] is None


def test_marks_age_limit_and_spot_tolerance_are_explicit(bundle):
    bundle["marks"]["BTCUSDT"]["as_of_utc"] = "2026-01-01T00:02:59Z"
    bundle["balances"][0]["free"] = "9854.74500001"
    assert check(reconcile(bundle), "cash_free", "USDT")["status"] == "mismatch"
    bundle["tolerance"] = "0.00000001"
    assert reconcile(bundle)["status"] == "ok"
    bundle["mark_max_age_seconds"] = 0
    assert "stale" in check(reconcile(bundle), "nav", "USDT")["reason"]


def test_marks_support_nav_audit_and_value_observed_positions_at_the_same_price(bundle):
    bundle["balances"][1]["free"] = "1.6"
    report = reconcile(bundle)
    assert report["marks"] == bundle["marks"]
    assert report["tolerance"] == "0"
    nav = check(report, "nav", "USDT")
    assert nav["status"] == "mismatch"
    assert Decimal(nav["observed"]) == Decimal("10030.745")
    assert Decimal(nav["delta"]) == 11


@pytest.mark.parametrize("history", [
    {"hedge": {"status": "flat"}},
    {"state": {"hedge": {"status": "open"}}},
    {"hedge_events": [{"kind": "hedge_close"}]},
])
def test_spot_coverage_reports_hedge_history_even_when_spot_fills_match(bundle, history):
    bundle.update(history)
    report = reconcile(bundle)
    assert report["status"] == "insufficient_evidence"
    assert "hedge journal not yet implemented" in check(report, "coverage_gap", "hedge")["reason"]
    assert check(report, "filled_qty", bundle["orders"][0]["id"])["status"] == "ok"
    assert check(report, "position", "BTC")["status"] == "ok"
    assert check(report, "reserve", "USDT")["status"] == "insufficient_evidence"


def test_export_cli_returns_zero_for_mismatch_and_nonzero_for_invalid_input(bundle, tmp_path):
    path = tmp_path / "input.json"
    bundle["fills"][0]["fee"] = "0.19"
    path.write_text(json.dumps(bundle), encoding="utf-8")
    before = path.read_bytes()
    out = tmp_path / "out"
    cli = run_cli(path, out)
    assert cli.returncode == 0, cli.stderr
    report = out / "paper_reconciliation.json"
    previous_report = report.read_bytes()
    assert json.loads(previous_report)["status"] == "mismatch"
    assert path.read_bytes() == before

    path.write_text('{"schema_version": 1}', encoding="utf-8")
    assert run_cli(path, out).returncode != 0
    assert run_cli(tmp_path / "missing.json", out).returncode != 0
    assert report.read_bytes() == previous_report


def test_export_staging_failure_keeps_previous_publication(bundle, tmp_path, monkeypatch):
    from backend import paper_reconcile

    export_bundle(bundle, tmp_path)
    before = {path.name: path.read_bytes() for path in tmp_path.iterdir()}
    original_write = paper_reconcile._write_csv

    def interrupted_write(path, fields, rows):
        if path.name == "paper_fills.csv":
            raise OSError("staging failed")
        original_write(path, fields, rows)

    monkeypatch.setattr(paper_reconcile, "_write_csv", interrupted_write)
    add_order(bundle)
    with pytest.raises(OSError, match="staging failed"):
        export_bundle(bundle, tmp_path)
    assert {path.name: path.read_bytes() for path in tmp_path.iterdir()} == before


@pytest.mark.parametrize("invalid", ["NaN", "Infinity", 0.2])
def test_fills_reject_invalid_decimal_values(bundle, invalid):
    bundle["fills"][0]["fee"] = invalid
    with pytest.raises(ValueError, match="fee"):
        reconcile(bundle)


def test_orders_must_be_snapshot_rows_at_cutoff(bundle):
    bundle["orders"][0]["updated_at"] = "2026-01-01T00:04:00Z"
    with pytest.raises(ValueError, match="cutoff"):
        reconcile(bundle)


HEDGE_BOT = "00000000-0000-0000-0000-000000000003"
HEDGE_OPENED = "2026-01-01T00:02:30+00:00"


def spot_movements(bundle):
    buy, sell = bundle["orders"]
    return [
        {"id": 1, "event_key": f"spot:{buy['id']}:1-1", "bot_id": None,
         "order_id": buy["id"], "occurred_at": "2026-01-01T00:01:00Z",
         "kind": "spot_settlement", "free_delta": "-200.2", "locked_delta": "0",
         "fee_usdt": "0.2",
         "detail": {"schema_version": 1, "symbol": "BTCUSDT", "side": "BUY", "type": "MARKET",
                    "base_asset": "BTC", "quantity": "2", "notional": "200",
                    "first_fill_seq": 1, "last_fill_seq": 1,
                    "base_free_delta": "2", "base_locked_delta": "0"}},
        {"id": 2, "event_key": f"spot:{sell['id']}:1-1", "bot_id": HEDGE_BOT,
         "order_id": sell["id"], "occurred_at": "2026-01-01T00:02:00Z",
         "kind": "spot_settlement", "free_delta": "54.945", "locked_delta": "0",
         "fee_usdt": "0.055",
         "detail": {"schema_version": 1, "symbol": "BTCUSDT", "side": "SELL", "type": "MARKET",
                    "base_asset": "BTC", "quantity": "0.5", "notional": "55",
                    "first_fill_seq": 1, "last_fill_seq": 1,
                    "base_free_delta": "-0.5", "base_locked_delta": "0"}},
    ]


def hedge_movements():
    from backend.paper_reconcile import hedge_position_id

    position_id = hedge_position_id(HEDGE_BOT, HEDGE_OPENED)
    return position_id, [
        {"id": 3, "event_key": f"hedge_open:{position_id}", "bot_id": HEDGE_BOT,
         "order_id": None, "occurred_at": HEDGE_OPENED, "kind": "hedge_open",
         "free_delta": "-2001", "locked_delta": "2000", "fee_usdt": "1",
         "detail": {"schema_version": 1, "hedge_position_id": position_id,
                    "symbol": "BTCUSDT", "qty": "20", "price": "100",
                    "notional": "2000", "margin": "2000", "opened_ts": HEDGE_OPENED}},
        {"id": 4, "event_key": f"hedge_funding:{position_id}:2000", "bot_id": HEDGE_BOT,
         "order_id": None, "occurred_at": "2026-01-01T00:02:40Z", "kind": "hedge_funding",
         "free_delta": "2", "locked_delta": "0", "fee_usdt": "0",
         "detail": {"schema_version": 1, "hedge_position_id": position_id,
                    "symbol": "BTCUSDT", "qty": "20", "notional": "2000",
                    "prints": [{"funding_time": "2026-01-01T00:02:40+00:00", "rate": "0.001"}],
                    "amount": "2", "applied": "2", "clamped": False,
                    "watermark_before_ms": 1000, "watermark_after_ms": 2000}},
        {"id": 5, "event_key": f"hedge_close:{position_id}", "bot_id": HEDGE_BOT,
         "order_id": None, "occurred_at": "2026-01-01T00:02:50Z", "kind": "hedge_close",
         "free_delta": "2199.1", "locked_delta": "-2000", "fee_usdt": "0.9",
         "detail": {"schema_version": 1, "hedge_position_id": position_id,
                    "symbol": "BTCUSDT", "qty": "20", "entry_price": "100",
                    "exit_price": "90", "notional": "2000", "margin_released": "2000",
                    "realised_pnl": "199.1", "funding_pnl": "2",
                    "clamped": False, "reason": "hedge_reclaim"}},
    ]


def test_movement_hedge_full_cycle_reconciles(bundle):
    _, hedge = hedge_movements()
    bundle["movements"] = spot_movements(bundle) + hedge
    bundle["balances"][0].update(free="10054.845", locked="0")
    report = reconcile(bundle)
    assert report["status"] == "ok", report["checks"]
    totals = report["totals"]
    assert Decimal(totals["cash_free_usdt"]) == Decimal("10054.845")
    assert Decimal(totals["hedge_margin_locked_usdt"]) == 0
    assert Decimal(totals["hedge_funding_pnl_usdt"]) == 2
    assert Decimal(totals["hedge_realised_pnl_usdt"]) == Decimal("199.1")
    assert Decimal(totals["nav_usdt"]) == Decimal("10219.845")
    assert report["journal"]["movements"] == 5
    assert report["journal"]["open_hedges"] == []


def test_movement_open_hedge_margin_and_economic_nav(bundle):
    position_id, hedge = hedge_movements()
    bundle["movements"] = spot_movements(bundle) + hedge[:2]
    bundle["balances"][0].update(free="7855.745", locked="2000")
    bundle["bots"] = [{
        "id": HEDGE_BOT,
        "state": {"hedge": {"status": "open", "qty": "20", "opened_ts": HEDGE_OPENED}},
    }]
    report = reconcile(bundle)
    assert report["status"] == "ok", report["checks"]
    totals = report["totals"]
    assert Decimal(totals["cash_locked_usdt"]) == 2000
    assert Decimal(totals["hedge_margin_locked_usdt"]) == 2000
    # Dashboard NAV counts locked margin; economic NAV adds the short's
    # unrealised loss at the 110 mark: 20 x (100 - 110) = -200.
    assert Decimal(totals["nav_usdt"]) == Decimal("10020.745")
    assert Decimal(totals["nav_economic_usdt"]) == Decimal("9820.745")
    assert check(report, "nav_economic", "USDT")["status"] == "ok"
    assert report["journal"]["open_hedges"] == [position_id]


def test_movement_baseline_open_hedge_joins_later_movements(bundle):
    from backend.paper_reconcile import baseline_checksum, hedge_position_id

    opened = "2025-12-31T00:00:00+00:00"
    position_id = hedge_position_id(HEDGE_BOT, opened)
    bundle["orders"] = bundle["fills"] = []
    bundle["baseline"] = {
        "baseline_id": "journal-start",
        "as_of_utc": "2026-01-01T00:00:00Z",
        "cash_usdt": "7853.745",
        "positions": {"BTC": "1.5"},
        "balances": {
            "USDT": {"free": "5853.745", "locked": "2000"},
            "BTC": {"free": "1.5", "locked": "0"},
        },
        "reserves": {"USDT": "0"},
        "open_hedge": {
            "bot_id": HEDGE_BOT, "opened_ts": opened, "symbol": "BTCUSDT",
            "qty": "20", "entry_price": "100", "notional": "2000",
            "margin": "2000", "funding_last_ms": 1000,
        },
        "journal_start_id": 5,
        "journal_start_utc": "2026-01-01T00:00:00Z",
    }
    bundle["baseline"]["checksum"] = baseline_checksum(bundle["baseline"])
    _, hedge = hedge_movements()
    funding, close = hedge[1], hedge[2]
    for row in (funding, close):
        row["detail"]["hedge_position_id"] = position_id
        row["event_key"] = row["event_key"].replace(
            hedge_position_id(HEDGE_BOT, HEDGE_OPENED), position_id)
    funding["id"], close["id"] = 6, 7
    bundle["movements"] = [funding, close]
    bundle["balances"][0].update(free="8054.845", locked="0")
    report = reconcile(bundle)
    assert report["status"] == "ok", report["checks"]
    assert Decimal(report["totals"]["nav_usdt"]) == Decimal("8219.845")
    assert check(report, "baseline_checksum", "journal-start")["status"] == "ok"

    bundle["baseline"]["cash_usdt"] = "7853.746"
    report = reconcile(bundle)
    assert check(report, "baseline_checksum", "journal-start")["status"] == "mismatch"
    assert report["status"] == "mismatch"


def test_movement_legacy_hedge_without_journal_rows_is_a_gap(bundle):
    bundle["movements"] = spot_movements(bundle)
    bundle["hedge"] = {"status": "flat"}
    report = reconcile(bundle)
    assert report["status"] == "insufficient_evidence"
    assert "without journal movements" in check(report, "coverage_gap", "hedge")["reason"]
    assert check(report, "filled_qty", bundle["orders"][0]["id"])["status"] == "ok"


def test_movement_spot_coverage_exactly_one_batch_per_fill(bundle):
    bundle["movements"] = spot_movements(bundle)[:1]
    report = reconcile(bundle)
    row = check(report, "movement_coverage", f"{bundle['orders'][1]['id']}:1")
    assert row["status"] == "mismatch" and "no spot settlement" in row["reason"]

    bundle["movements"] = spot_movements(bundle) * 2
    report = reconcile(bundle)
    assert check(report, "duplicate_movement",
                 bundle["movements"][0]["event_key"])["status"] == "mismatch"
    row = check(report, "movement_coverage", f"{bundle['orders'][0]['id']}:1")
    assert row["status"] == "mismatch" and "more than one" in row["reason"]

    bundle["movements"] = spot_movements(bundle)
    bundle["movements"][0]["detail"]["notional"] = "201"
    report = reconcile(bundle)
    assert check(report, "movement_notional",
                 bundle["movements"][0]["event_key"])["status"] == "mismatch"


def test_movement_hedge_lifecycle_violations(bundle):
    _, hedge = hedge_movements()
    bundle["movements"] = spot_movements(bundle) + hedge[1:]
    bundle["balances"][0].update(free="10054.845", locked="0")
    report = reconcile(bundle)
    assert report["status"] == "insufficient_evidence"
    assert "before journal coverage" in check(report, "coverage_gap", "hedge")["reason"]

    _, hedge = hedge_movements()
    hedge[1]["detail"]["watermark_after_ms"] = 500
    hedge[1]["detail"]["watermark_before_ms"] = 1000
    bundle["movements"] = spot_movements(bundle) + hedge
    # Baseline-free lifecycle: first funding watermark has no predecessor in
    # state, so seed one through a second funding row that goes backwards.
    second = json.loads(json.dumps(hedge[1]))
    second["id"] = 6
    second["event_key"] = second["event_key"].replace(":2000", ":400")
    second["detail"]["watermark_after_ms"] = 400
    second["occurred_at"] = "2026-01-01T00:02:45Z"
    second["free_delta"] = "0"
    second["detail"]["applied"] = "0"
    second["detail"]["amount"] = "0"
    bundle["movements"].insert(4, second)
    report = reconcile(bundle)
    assert check(report, "hedge_lifecycle", second["event_key"])["status"] == "mismatch"


def test_movement_export_csv(bundle, tmp_path):
    _, hedge = hedge_movements()
    bundle["movements"] = spot_movements(bundle) + hedge
    bundle["balances"][0].update(free="10054.845", locked="0")
    report = export_bundle(bundle, tmp_path)
    assert report["status"] == "ok"
    with (tmp_path / "paper_movements.csv").open(newline="", encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    assert list(rows[0]) == (
        "schema_version id event_key bot_id order_id occurred_at kind "
        "free_delta locked_delta fee_usdt detail"
    ).split()
    assert [row["kind"] for row in rows] == [
        "spot_settlement", "spot_settlement", "hedge_open", "hedge_funding", "hedge_close",
    ]
    assert "username" not in rows[0]
    assert json.loads(rows[2]["detail"])["margin"] == "2000"
    assert rows[4]["free_delta"] == "2199.1"
