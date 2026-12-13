"""Reconcile one owner's spot paper-account snapshot from an offline JSON bundle.

Version 1 requires schema_version=1, owner, venue, as_of_utc, baseline, balances,
orders, fills and marks. Amounts use finite, fixed-point decimal strings.
Timestamps carry an offset and are exported in UTC. Balances and order state
come from one consistent cutoff. The bundle includes all open orders, all
orders filled in the replay window, and the full fill history of each
included order through the cutoff. Missing balance assets have zero holdings.

* baseline is null or {baseline_id, cash_usdt, positions: {asset: qty},
  as_of_utc?}. Cash and positions include free and locked holdings. A null
  baseline_id means the baseline is untrusted. When a baseline timestamp is
  supplied, replay uses fills strictly after it through the cutoff, inclusive.
  Otherwise the baseline is immediately before the first supplied fill.
* balances rows use paper_balances fields asset, free and locked.
* orders rows use paper_trade_orders fields id, bot_id?, symbol, side, type,
  status, created_at, updated_at, quantity, filled_quantity, reserved, fee?,
  limit_price?, stop_price? and fill_price?. Optional fields may be null. The
  journal aliases order_id, qty, filled_qty, fee_usdt and avg_fill_price are
  also accepted. Spot symbols are USDT-quoted (e.g. BTCUSDT).
* fills rows use paper_trade_fills fields order_id, seq, filled_at, price,
  quantity (or qty), fee (or fee_usdt) and optional liquidity. Fees are the
  charged amounts. For orders with multiple fills, supply a batch_id on
  each row to identify contiguous, same-timestamp settlement batches. Mark
  fills synthesized by migration 0011 with aggregated=true. Neither item of
  provenance is stored in the fill table. The journal's liquidity column is
  fixed to "taker" in v1. The report identifies source rows marked "maker".
* marks maps symbol to {price, as_of_utc}, using pinned closed spot marks.
  A mark later than the cutoff or older than mark_max_age_seconds (300 by
  default) cannot price holdings. Optional tolerance is an absolute decimal
  amount (default "0") for numeric comparisons.
* Optional row username/owner and venue must agree with the bundle. A non-null
  hedge or state.hedge (including a bot's state), nonempty hedge_events, or a
  bot event with a hedge kind, action or detail signals a coverage gap.

The journal includes all supplied order IDs and one row per recorded fill
key. For duplicate keys it exports the first row and reports the conflict.
Fees in totals sum the exported fills. Other totals describe the replay
and are null where evidence is insufficient. Check deltas are observed
minus expected. A definite mismatch takes precedence over insufficient evidence.
"""

import argparse
import csv
import json
import os
import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal, DecimalException, getcontext, localcontext
from fcntl import LOCK_EX, flock
from itertools import chain, groupby
from pathlib import Path
from tempfile import TemporaryDirectory

from quanttrading.engine import ACCOUNTING

ZERO = Decimal("0")
QUANTUM = Decimal("0.00000001")
QUOTE = "USDT"
ACTIVE = {"open", "partially_filled"}
ORDER_FIELDS = (
    "schema_version", "order_id", "bot_id", "symbol", "side", "type", "status", "created_at",
    "updated_at", "qty", "filled_qty", "reserved", "fee_usdt", "limit_price", "stop_price",
    "avg_fill_price",
)
FILL_FIELDS = ("schema_version", "order_id", "seq", "filled_at", "price", "qty", "fee_usdt", "liquidity")
OUTPUT_FILES = ("paper_orders.csv", "paper_fills.csv", "paper_reconciliation.json")


def _object(value, field):
    if not isinstance(value, dict):
        raise ValueError(f"{field} must be an object")
    return value


def _rows(value, field):
    if not isinstance(value, list):
        raise ValueError(f"{field} must be an array")
    return [_object(row, field) for row in value]


def _text(value, field):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a nonempty string")
    return value


def _amount(value, field, *, positive=False):
    if not isinstance(value, str) or not re.fullmatch(r"[+-]?[0-9]+(?:\.[0-9]+)?", value):
        raise ValueError(f"{field} must be finite decimal text")
    amount = Decimal(value)
    if amount < ZERO or (positive and amount == ZERO):
        raise ValueError(f"{field} must be {'positive' if positive else 'nonnegative'}")
    return amount


def _time(value, field):
    try:
        value = _text(value, field)
        if "T" not in value:
            raise ValueError
        if value.endswith("Z"):
            value = value[:-1] + "+00:00"
        timestamp = datetime.fromisoformat(value)
        if timestamp.tzinfo is None:
            raise ValueError
        return timestamp.astimezone(timezone.utc)
    except (ValueError, OverflowError) as exc:
        raise ValueError(f"{field} must be an ISO timestamp with an offset") from exc


def _alias(row, name, alias, *, optional=False):
    if name in row and alias in row and row[name] != row[alias]:
        raise ValueError(f"{name} disagrees with {alias}")
    return row.get(name, row.get(alias)) if optional else row[name if name in row else alias]


def _identity(row, owner, venue):
    for key, expected in (("owner", owner), ("username", owner), ("venue", venue)):
        if key in row and row[key] != expected:
            raise ValueError(f"row {key} does not match bundle {key if key != 'username' else 'owner'}")


def _keyed(rows, field):
    result = {}
    for row in rows:
        key = row[field]
        if key in result:
            raise ValueError(f"duplicate {field} {key}")
        result[key] = row
    return result


def _parse_order(row, cutoff):
    order = {
        "order_id": _text(_alias(row, "id", "order_id"), "order_id"),
        "symbol": _text(row["symbol"], "symbol"),
        "side": row["side"], "type": row["type"], "status": row["status"],
        "created_at": _time(row["created_at"], "created_at"),
        "updated_at": _time(row["updated_at"], "updated_at"),
        "qty": _amount(_alias(row, "quantity", "qty"), "quantity", positive=True),
        "filled_qty": _amount(_alias(row, "filled_quantity", "filled_qty"), "filled_quantity"),
        "reserved": _amount(row["reserved"], "reserved"),
    }
    if not re.fullmatch(r"[A-Z0-9]+USDT", order["symbol"]) or order["symbol"] == "USDTUSDT":
        raise ValueError("order symbol must be a USDT-quoted spot symbol")
    if order["side"] not in ("BUY", "SELL"):
        raise ValueError("order side must be BUY or SELL")
    if order["type"] not in ("MARKET", "LIMIT", "STOP_LIMIT"):
        raise ValueError("invalid order type")
    if order["status"] not in ("open", "partially_filled", "filled", "cancelled"):
        raise ValueError("invalid order status")
    if not order["created_at"] <= order["updated_at"] <= cutoff:
        raise ValueError("order must have created_at <= updated_at <= cutoff")
    bot_id = row.get("bot_id")
    order["bot_id"] = None if bot_id is None else _text(bot_id, "bot_id")
    for field, value in (
        ("fee_usdt", _alias(row, "fee", "fee_usdt", optional=True)),
        ("avg_fill_price", _alias(row, "fill_price", "avg_fill_price", optional=True)),
        ("limit_price", row.get("limit_price")),
        ("stop_price", row.get("stop_price")),
    ):
        order[field] = None if value is None else _amount(value, field, positive=field != "fee_usdt")
    return order


def _parse_fill(row, cutoff):
    seq = row["seq"]
    if type(seq) is not int or seq < 1:
        raise ValueError("fill seq must be a positive integer")
    filled_at = _time(row["filled_at"], "filled_at")
    if filled_at > cutoff:
        raise ValueError("fill must be recorded at or before cutoff")
    batch = row.get("batch_id")
    aggregated = row.get("aggregated", False)
    liquidity = row.get("liquidity", "taker")
    if type(aggregated) is not bool:
        raise ValueError("fill aggregated must be boolean")
    if liquidity not in ("maker", "taker"):
        raise ValueError("fill liquidity must be maker or taker")
    return {
        "order_id": _text(row["order_id"], "order_id"), "seq": seq, "filled_at": filled_at,
        "price": _amount(row["price"], "price", positive=True),
        "qty": _amount(_alias(row, "quantity", "qty"), "quantity", positive=True),
        "fee_usdt": _amount(_alias(row, "fee", "fee_usdt"), "fee"),
        "batch_id": None if batch is None else _text(batch, "batch_id"),
        "aggregated": aggregated, "liquidity": liquidity,
    }


def _hedge_present(bundle):
    if bundle.get("hedge") is not None or bundle.get("hedge_events"):
        return True
    for row in [bundle, *_rows(bundle.get("bots", []), "bots")]:
        state = _object(row.get("state") or {}, "state")
        if state.get("hedge") is not None:
            return True
    for field in ("events", "bot_events"):
        for row in _rows(bundle.get(field, []), field):
            for key in ("kind", "action", "detail"):
                value = row.get(key)
                if isinstance(value, str) and (value == "hedge" or value.startswith("hedge_")):
                    return True
    return False


def _decimal_text(value):
    return None if value is None else format(value, "f")


def _utc_text(value):
    return value.isoformat().replace("+00:00", "Z")


def _check(kind, ref, expected=None, observed=None, *, tolerance=ZERO, gap=None, mismatch=None):
    delta = None if expected is None or observed is None or gap else observed - expected
    if mismatch or (delta is not None and abs(delta) > tolerance):
        status, reason = "mismatch", mismatch or "difference exceeds tolerance"
    elif gap:
        status, reason = "insufficient_evidence", gap
    else:
        status, reason = "ok", None
    return {
        "kind": kind, "ref": ref, "status": status, "expected": _decimal_text(expected),
        "observed": _decimal_text(observed), "delta": _decimal_text(delta), "reason": reason,
    }


def _fill_index(fills, orders, checks, start):
    by_key = {}
    by_order = defaultdict(list)
    ambiguous_orders = set()
    unknown_position = False
    for fill in fills:
        order_id, seq = key = fill["order_id"], fill["seq"]
        ref = f"{order_id}:{seq}"
        if key in by_key:
            if fill["filled_at"] > start or by_key[key]["filled_at"] > start:
                ambiguous_orders.add(order_id)
            checks.append(_check("duplicate_fill", ref, mismatch="fill key appears more than once"))
            continue
        by_key[key] = fill
        if order_id not in orders:
            unknown_position |= fill["filled_at"] > start
            checks.append(_check("orphan_fill", ref, mismatch="fill has no matching order"))
    journal = [by_key[key] for key in sorted(by_key)]
    for fill in journal:
        by_order[fill["order_id"]].append(fill)
    return journal, by_order, ambiguous_orders, unknown_position or bool(ambiguous_orders - orders.keys())


def _order_checks(order, fills, tolerance, checks):
    ref = order["order_id"]
    qty = order["filled_qty"]
    total_qty = sum((fill["qty"] for fill in fills), ZERO)
    total_fee = sum((fill["fee_usdt"] for fill in fills), ZERO)
    aggregated = any(fill["aggregated"] for fill in fills)
    gap = "aggregated migration fill does not independently verify settlement" if aggregated else None
    missing = "missing fill quantity" if (qty and not fills) or qty - total_qty > tolerance else None
    checks.append(_check("filled_qty", ref, qty, total_qty, tolerance=tolerance,
                         gap=gap if abs(qty - total_qty) <= tolerance else None, mismatch=missing))
    fee = order["fee_usdt"]
    fee_gap = gap
    if fee is None and (qty or fills):
        fee_gap = "order charged fee is absent"
    elif fee is None:
        fee = ZERO
    if fee is not None and abs(fee - total_fee) > tolerance:
        fee_gap = None
    checks.append(_check("fee", ref, fee, total_fee, tolerance=tolerance, gap=fee_gap))

    status = order["status"]
    valid_quantity = qty <= order["qty"] and (
        status == "cancelled"
        or status == "open" and qty == ZERO
        or status == "partially_filled" and ZERO < qty < order["qty"]
        or status == "filled" and qty == order["qty"]
    )
    if not valid_quantity:
        checks.append(_check("order_status", ref, mismatch="order status conflicts with filled quantity"))
    sequence_ok = all(fill["seq"] == index for index, fill in enumerate(fills, 1))
    if not sequence_ok:
        checks.append(_check("fill_sequence", ref, mismatch="missing fill sequence number"))
    time_ok = all(order["created_at"] <= fill["filled_at"] <= order["updated_at"] for fill in fills)
    if not time_ok:
        checks.append(_check("fill_time", ref, mismatch="fill timestamp outside the order's lifetime"))

    expected_reserve = None
    if status not in ACTIVE or order["type"] == "MARKET":
        expected_reserve = ZERO
    elif order["side"] == "SELL":
        expected_reserve = order["qty"] - qty
    if expected_reserve is not None:
        checks.append(_check("order_reserve", ref, expected_reserve, order["reserved"], tolerance=tolerance))

    qty_ok = not missing and valid_quantity and sequence_ok and time_ok and abs(qty - total_qty) <= tolerance
    fee_ok = fee is None or abs(fee - total_fee) <= tolerance
    return qty_ok, fee_ok


def _settlement_batches(fills):
    if len(fills) == 1:
        return [fills]
    batches = []
    seen = set()
    for key, rows in groupby(fills, key=lambda fill: fill["batch_id"]):
        batch = list(rows)
        if key is None or key in seen or any(fill["filled_at"] != batch[0]["filled_at"] for fill in batch):
            return None
        seen.add(key)
        batches.append(batch)
    return batches


def _nav(cash, positions, marks):
    return (cash + sum((qty * marks[f"{asset}{QUOTE}"]["price"]
                        for asset, qty in positions.items() if qty), ZERO)).quantize(QUANTUM)


def _mark_gaps(marks, assets, cutoff, max_age):
    gaps = []
    for asset in sorted(assets):
        symbol = f"{asset}{QUOTE}"
        mark = marks.get(symbol)
        if mark is None:
            gaps.append(f"missing mark for {symbol}")
        elif mark["as_of_utc"] > cutoff:
            gaps.append(f"mark after cutoff for {symbol}")
        elif cutoff - mark["as_of_utc"] > max_age:
            gaps.append(f"stale mark for {symbol}")
    return gaps


def _arithmetic_precision(rows, cash, tolerance, positions, row_count):
    values = chain((cash, tolerance), positions.values(), (value for row in rows for value in row.values()))
    whole_digits, fractional_digits = 1, 0
    for value in values:
        if isinstance(value, Decimal):
            whole_digits = max(whole_digits, value.adjusted() + 1)
            fractional_digits = max(fractional_digits, -value.as_tuple().exponent)
    # Allow for products, the eight-place quantum and carries in settlement and NAV sums.
    digits = 2 * (whole_digits + len(str(row_count))) + max(2 * fractional_digits, 8)
    return max(ACCOUNTING.prec, digits)


def _build(bundle):
    _object(bundle, "bundle")
    if type(bundle["schema_version"]) is not int or bundle["schema_version"] != 1:
        raise ValueError("bundle schema_version must be 1")
    owner, venue = _text(bundle["owner"], "owner"), _text(bundle["venue"], "venue")
    cutoff = _time(bundle["as_of_utc"], "as_of_utc")
    tolerance = _amount(bundle.get("tolerance", "0"), "tolerance")
    age_seconds = bundle.get("mark_max_age_seconds", 300)
    if type(age_seconds) is not int or age_seconds < 0:
        raise ValueError("mark_max_age_seconds must be a nonnegative integer")
    max_age = timedelta(seconds=age_seconds)

    balance_rows = _rows(bundle["balances"], "balances")
    order_rows = _rows(bundle["orders"], "orders")
    fill_rows = _rows(bundle["fills"], "fills")
    marks = {}
    for symbol, row in _object(bundle["marks"], "marks").items():
        _object(row, "mark")
        _identity(row, owner, venue)
        marks[symbol] = {
            "price": _amount(row["price"], f"{symbol} mark price", positive=True),
            "as_of_utc": _time(row["as_of_utc"], f"{symbol} mark timestamp"),
        }
    for row in balance_rows + order_rows + fill_rows:
        _identity(row, owner, venue)
    balances = _keyed([
        {"asset": _text(row["asset"], "asset"), "free": _amount(row["free"], "free"),
         "locked": _amount(row["locked"], "locked")} for row in balance_rows
    ], "asset")
    orders = _keyed([_parse_order(row, cutoff) for row in order_rows], "order_id")
    fills = [_parse_fill(row, cutoff) for row in fill_rows]
    baseline = bundle["baseline"]
    baseline_id, cash = None, ZERO
    start = datetime.min.replace(tzinfo=timezone.utc)
    positions = defaultdict(lambda: ZERO)
    if baseline is not None:
        _object(baseline, "baseline")
        _identity(baseline, owner, venue)
        if baseline["baseline_id"] is not None:
            baseline_id = _text(baseline["baseline_id"], "baseline_id")
        if "as_of_utc" in baseline:
            start = _time(baseline["as_of_utc"], "baseline as_of_utc")
            if start > cutoff:
                raise ValueError("baseline timestamp is after cutoff")
        cash = _amount(baseline["cash_usdt"], "baseline cash_usdt")
        for asset, qty in _object(baseline["positions"], "baseline positions").items():
            if asset == QUOTE:
                raise ValueError("baseline USDT must be in cash_usdt")
            positions[_text(asset, "asset")] = _amount(qty, f"{asset} baseline quantity")

    rows = chain(balances.values(), orders.values(), fills, marks.values())
    row_count = len(balances) + len(orders) + len(fills) + len(marks) + len(positions)
    getcontext().prec = _arithmetic_precision(rows, cash, tolerance, positions, row_count)
    checks = []
    baseline_gap = None if baseline_id is not None else "no trustworthy baseline"
    hedge_gap = "hedge journal not yet implemented" if _hedge_present(bundle) else None
    if hedge_gap:
        checks.append(_check("coverage_gap", "hedge", gap=hedge_gap))
    journal, by_order, ambiguous, orphan = _fill_index(fills, orders, checks, start)
    position_gaps = {}
    cash_gaps = [gap for gap in (baseline_gap, hedge_gap) if gap]
    if orphan:
        cash_gaps.append("fill without a matching order")
    reserves = defaultdict(lambda: ZERO)
    order_journal = [orders[key] for key in sorted(orders)]
    for order in order_journal:
        ref = order["order_id"]
        asset = order["symbol"].removesuffix(QUOTE)
        buy = order["side"] == "BUY"
        if order["status"] in ACTIVE and order["type"] != "MARKET":
            reserves[QUOTE if buy else asset] += order["reserved"]
        order_fills = by_order[ref]
        qty_ok, fee_ok = _order_checks(order, order_fills, tolerance, checks)
        relevant = [fill for fill in order_fills if fill["filled_at"] > start]
        if not relevant and order["updated_at"] <= start and ref not in ambiguous:
            continue

        reason = None
        if not qty_ok or ref in ambiguous:
            reason = "inconsistent fill quantities, sequence or timestamps"
        elif any(fill["aggregated"] for fill in relevant):
            reason = "aggregated migration fill"
        if reason:
            position_gaps.setdefault(asset, []).append(f"{reason} for {ref}")
            cash_gaps.append(f"{reason} for {ref}")
            continue
        if not relevant:
            continue
        direction = 1 if buy else -1
        positions[asset] += direction * sum((fill["qty"] for fill in relevant), ZERO)
        batches = _settlement_batches(order_fills)
        if batches is None:
            reason = "missing or inconsistent settlement batch grouping"
            checks.append(_check("settlement_batch", ref, gap=reason))
            cash_gaps.append(f"{reason} for {ref}")
            continue
        if not fee_ok:
            cash_gaps.append(f"charged fee disagreement for {ref}")
            continue
        for batch in batches:
            if batch[0]["filled_at"] > start:
                notional = sum((fill["qty"] * fill["price"] for fill in batch), ZERO).quantize(QUANTUM)
                cash -= direction * notional + sum((fill["fee_usdt"] for fill in batch), ZERO)

    assets = sorted((balances.keys() | positions.keys() | reserves.keys() | position_gaps.keys()) - {QUOTE})
    observed_positions = {}
    replayed_positions = {}
    for asset in [QUOTE, *assets]:
        balance = balances.get(asset, {"free": ZERO, "locked": ZERO})
        spot_reserve = reserves[asset]
        reserve_gap = hedge_gap if asset == QUOTE else None
        checks.append(_check("reserve", asset, spot_reserve, balance["locked"],
                             tolerance=tolerance, gap=reserve_gap))
        if asset == QUOTE:
            continue
        observed_positions[asset] = balance["free"] + balance["locked"]
        gap = baseline_gap or ("fill without a matching order" if orphan else None)
        gap = gap or "; ".join(position_gaps.get(asset, [])) or None
        qty = None if gap else positions[asset]
        replayed_positions[asset] = qty
        checks.append(_check("position", asset, qty, observed_positions[asset], tolerance=tolerance, gap=gap))

    usdt = balances.get(QUOTE, {"free": ZERO, "locked": ZERO})
    locked = None if baseline_gap or hedge_gap else reserves[QUOTE]
    free = None if cash_gaps else cash - reserves[QUOTE]
    checks.append(_check("cash_free", QUOTE, free, usdt["free"], tolerance=tolerance,
                         gap="; ".join(cash_gaps) or None))
    checks.append(_check("cash_locked", QUOTE, locked, usdt["locked"], tolerance=tolerance,
                         gap=baseline_gap or hedge_gap))

    held = {asset for asset in assets if observed_positions[asset] or replayed_positions[asset]}
    mark_gaps = _mark_gaps(marks, held, cutoff, max_age)
    nav_gaps = cash_gaps + mark_gaps
    replayed_nav = None if nav_gaps else _nav(cash, replayed_positions, marks)
    observed_nav = None if mark_gaps else _nav(usdt["free"] + usdt["locked"], observed_positions, marks)
    checks.append(_check("nav", QUOTE, replayed_nav, observed_nav, tolerance=tolerance,
                         gap="; ".join(nav_gaps) or None))

    statuses = {check["status"] for check in checks}
    status = next(value for value in ("mismatch", "insufficient_evidence", "ok") if value in statuses)
    report = {
        "schema_version": 1,
        "as_of_utc": _utc_text(cutoff),
        "baseline_id": baseline_id,
        "status": status,
        "tolerance": _decimal_text(tolerance),
        "mark_max_age_seconds": age_seconds,
        "marks": {
            symbol: {"price": _decimal_text(mark["price"]), "as_of_utc": _utc_text(mark["as_of_utc"])}
            for symbol, mark in sorted(marks.items())
        },
        "checks": checks,
        "totals": {
            "total_fees_usdt": _decimal_text(sum((fill["fee_usdt"] for fill in journal), ZERO)),
            "cash_free_usdt": _decimal_text(free),
            "cash_locked_usdt": _decimal_text(locked),
            "positions": {asset: _decimal_text(qty) for asset, qty in replayed_positions.items()},
            "nav_usdt": _decimal_text(replayed_nav),
        },
        "journal": {
            "source_maker_fills": [
                {"order_id": fill["order_id"], "seq": fill["seq"]}
                for fill in journal if fill["liquidity"] == "maker"
            ],
        },
    }
    return report, order_journal, journal


def _reconcile(bundle):
    try:
        with localcontext(ACCOUNTING):
            return _build(bundle)
    except KeyError as exc:
        raise ValueError(f"missing field {exc.args[0]}") from exc
    except (DecimalException, OverflowError) as exc:
        raise ValueError("bundle contains a number outside the supported accounting range") from exc


def reconcile(bundle):
    """Return a reconciliation report without modifying the supplied bundle."""
    report, _, _ = _reconcile(bundle)
    return report


def _csv_cell(value):
    if isinstance(value, datetime):
        return _utc_text(value)
    if isinstance(value, Decimal):
        return _decimal_text(value)
    return value


def _write_csv(path, fields, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({field: _csv_cell(row[field]) for field in fields})


def export_bundle(bundle, out_dir):
    """Stage the journal CSVs and report and publish them into out_dir."""
    report, orders, fills = _reconcile(bundle)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".paper-reconcile-", dir=out_dir) as temporary:
        stage = Path(temporary)
        _write_csv(stage / OUTPUT_FILES[0], ORDER_FIELDS, (dict(row, schema_version=1) for row in orders))
        _write_csv(stage / OUTPUT_FILES[1], FILL_FIELDS,
                   (dict(row, schema_version=1, liquidity="taker") for row in fills))
        (stage / OUTPUT_FILES[2]).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        directory = os.open(out_dir, os.O_RDONLY | os.O_DIRECTORY)
        try:
            flock(directory, LOCK_EX)
            for name in OUTPUT_FILES:
                if (out_dir / name).is_dir():
                    raise IsADirectoryError(out_dir / name)
            for name in OUTPUT_FILES:
                (stage / name).replace(out_dir / name)
        finally:
            os.close(directory)
    return report


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON field {key}")
        result[key] = value
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        source = args.input.resolve()
        if any(source == (args.out_dir / name).resolve() for name in OUTPUT_FILES):
            raise ValueError("input path overlaps an output file")
        bundle = json.loads(source.read_text(encoding="utf-8"), object_pairs_hook=_unique_object)
        export_bundle(bundle, args.out_dir)
    except (OSError, ValueError, RuntimeError) as exc:
        parser.exit(2, f"{parser.prog}: {exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
