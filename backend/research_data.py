"""Deterministic public-market research snapshots and fingerprint v2.

The functions in this module are intentionally offline-first: network fetchers are
thin conveniences, while validation, canonical serialization and hashing are pure
and independently testable. Nothing here reads credentials or places orders.
"""

from __future__ import annotations

import csv
import io
import json
import time
import zipfile
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from pathlib import Path

import httpx

from .market import DEFAULT_API_URL

SNAPSHOT_SCHEMA_VERSION = 2
FUNDING_ARCHIVE_URL = "https://data.binance.vision/data/futures/um"
INTERVAL_MS = {
    "1m": 60_000,
    "15m": 900_000,
    "1h": 3_600_000,
    "4h": 14_400_000,
    "1d": 86_400_000,
    "1w": 604_800_000,
}


class SnapshotError(ValueError):
    """Raised when research input cannot establish a trustworthy clock or payload."""


def _decimal(value, field: str) -> Decimal:
    try:
        number = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as error:
        raise SnapshotError(f"invalid decimal in {field}") from error
    if not number.is_finite():
        raise SnapshotError(f"non-finite decimal in {field}")
    return number


def decimal_text(value) -> str:
    """Serialize a Decimal deterministically in non-exponent notation."""
    number = _decimal(value, "value")
    if number == 0:
        return "0"
    return format(number.normalize(), "f")


def _milliseconds(value, field: str) -> int:
    if isinstance(value, datetime):
        if value.tzinfo is None:
            raise SnapshotError(f"naive datetime in {field}")
        return int(value.timestamp() * 1000)
    try:
        result = int(value)
    except (TypeError, ValueError) as error:
        raise SnapshotError(f"invalid milliseconds in {field}") from error
    return result


def interval_step_ms(interval: str) -> int:
    try:
        return INTERVAL_MS[interval]
    except KeyError as error:
        raise SnapshotError(f"unsupported interval: {interval}") from error


def normalize_klines(rows, symbol: str, interval: str) -> list[dict]:
    """Convert raw Binance kline arrays into validated row dictionaries.

    Unlike the streaming parser, research ingestion fails loudly: silently skipped
    rows would make the snapshot clock look complete when it is not.
    """
    if not isinstance(rows, list):
        raise SnapshotError("invalid kline response")
    step_ms = interval_step_ms(interval)
    parsed = []
    for position, row in enumerate(rows):
        try:
            if not isinstance(row, (list, tuple)) or len(row) < 10:
                raise SnapshotError("short kline row")
            open_ms = int(row[0])
            close_ms = int(row[6])
            values = {
                "open": _decimal(row[1], "open"),
                "high": _decimal(row[2], "high"),
                "low": _decimal(row[3], "low"),
                "close": _decimal(row[4], "close"),
                "volume": _decimal(row[5], "volume"),
                "taker_buy_volume": _decimal(row[9], "taker_buy_volume"),
            }
        except (IndexError, TypeError, ValueError, SnapshotError) as error:
            raise SnapshotError(f"invalid kline row {position} for {symbol}") from error
        if open_ms < 0 or close_ms != open_ms + step_ms - 1:
            raise SnapshotError(f"invalid kline timestamps for {symbol} at {open_ms}")
        high_low_valid = values["high"] >= values["low"]
        prices_valid = all(values[name] > 0 for name in ("open", "high", "low", "close"))
        envelope_valid = (
            values["high"] >= values["open"]
            and values["high"] >= values["close"]
            and values["low"] <= values["open"]
            and values["low"] <= values["close"]
        )
        if not high_low_valid or not prices_valid or not envelope_valid:
            raise SnapshotError(f"invalid OHLC envelope for {symbol} at {open_ms}")
        if values["volume"] < 0:
            raise SnapshotError(f"negative volume for {symbol} at {open_ms}")
        if values["taker_buy_volume"] < 0 or values["taker_buy_volume"] > values["volume"]:
            raise SnapshotError(f"invalid taker-buy volume for {symbol} at {open_ms}")
        parsed.append({
            "symbol": symbol,
            "timeframe": interval,
            "open_ms": open_ms,
            "close_ms": close_ms,
            **values,
        })
    return parsed


def _canonical_kline(row: Mapping, *, interval: str) -> dict:
    symbol = row.get("symbol")
    if not symbol:
        raise SnapshotError("kline missing symbol")
    if row.get("timeframe", interval) != interval:
        raise SnapshotError(f"kline timeframe mismatch for {symbol}")
    open_ms = _milliseconds(row.get("open_ms", row.get("open_ts")), "open_ms")
    step_ms = interval_step_ms(interval)
    close_ms = _milliseconds(row.get("close_ms", open_ms + step_ms - 1), "close_ms")
    result = {
        "symbol": symbol,
        "open_ms": open_ms,
        "close_ms": close_ms,
        "open": decimal_text(row["open"]),
        "high": decimal_text(row["high"]),
        "low": decimal_text(row["low"]),
        "close": decimal_text(row["close"]),
        "volume": decimal_text(row["volume"]),
        "taker_buy_volume": (
            decimal_text(row["taker_buy_volume"])
            if row.get("taker_buy_volume") is not None else None
        ),
    }
    validate_kline_envelope(result, interval=interval)
    return result


def validate_kline_envelope(row: Mapping, *, interval: str) -> None:
    step_ms = interval_step_ms(interval)
    open_ms = _milliseconds(row["open_ms"], "open_ms")
    close_ms = _milliseconds(row["close_ms"], "close_ms")
    if close_ms != open_ms + step_ms - 1:
        raise SnapshotError(f"invalid close timestamp for {row.get('symbol')} at {open_ms}")
    values = {name: _decimal(row[name], name) for name in ("open", "high", "low", "close", "volume")}
    if any(values[name] <= 0 for name in ("open", "high", "low", "close")):
        raise SnapshotError(f"non-positive price for {row.get('symbol')} at {open_ms}")
    if values["high"] < values["low"] or values["high"] < values["open"] or values["high"] < values["close"]:
        raise SnapshotError(f"invalid high for {row.get('symbol')} at {open_ms}")
    if values["low"] > values["open"] or values["low"] > values["close"]:
        raise SnapshotError(f"invalid low for {row.get('symbol')} at {open_ms}")
    if values["volume"] < 0:
        raise SnapshotError(f"negative volume for {row.get('symbol')} at {open_ms}")
    if row.get("taker_buy_volume") is not None:
        taker = _decimal(row["taker_buy_volume"], "taker_buy_volume")
        if taker < 0 or taker > values["volume"]:
            raise SnapshotError(f"invalid taker-buy volume for {row.get('symbol')} at {open_ms}")


def _dedupe(rows: Iterable[dict], key: tuple[str, ...], label: str) -> list[dict]:
    result = {}
    for row in rows:
        identity = tuple(row[field] for field in key)
        previous = result.get(identity)
        if previous is not None and previous != row:
            raise SnapshotError(f"conflicting duplicate {label} at {identity}")
        result[identity] = row
    return [result[key] for key in sorted(result)]


def canonical_klines(
    rows: Iterable[Mapping],
    *,
    symbols: Sequence[str],
    interval: str,
    start_ms: int,
    end_ms: int,
) -> list[dict]:
    """Validate and canonicalize a complete contiguous Spot snapshot clock."""
    if not symbols or len(set(symbols)) != len(symbols):
        raise SnapshotError("symbols must be unique and non-empty")
    step_ms = interval_step_ms(interval)
    if end_ms <= start_ms or (end_ms - start_ms) % step_ms:
        raise SnapshotError("snapshot window must be positive and interval-aligned")
    canonical = _dedupe(
        (_canonical_kline(row, interval=interval) for row in rows),
        ("symbol", "open_ms"),
        "kline",
    )
    canonical.sort(key=lambda row: (symbols.index(row["symbol"]), row["open_ms"]))
    expected_opens = list(range(start_ms, end_ms, step_ms))
    by_symbol = {symbol: [] for symbol in symbols}
    for row in canonical:
        if row["symbol"] not in by_symbol:
            raise SnapshotError(f"unexpected symbol {row['symbol']}")
        if row["open_ms"] < start_ms or row["open_ms"] >= end_ms:
            raise SnapshotError(f"kline outside window for {row['symbol']} at {row['open_ms']}")
        by_symbol[row["symbol"]].append(row)
    for symbol in symbols:
        actual = [row["open_ms"] for row in by_symbol[symbol]]
        if actual != expected_opens:
            missing = sorted(set(expected_opens) - set(actual))
            extra = sorted(set(actual) - set(expected_opens))
            detail = []
            if missing:
                detail.append(f"missing {len(missing)} first={missing[0]} last={missing[-1]}")
            if extra:
                detail.append(f"extra {len(extra)} first={extra[0]}")
            raise SnapshotError(f"incomplete clock for {symbol}: {'; '.join(detail)}")
    return canonical


def normalize_funding_rows(rows, symbol: str | None = None) -> list[dict]:
    """Normalize funding rows from API objects, tuples or archive-derived mappings."""
    normalized = []
    for position, row in enumerate(rows):
        try:
            if isinstance(row, Mapping):
                row_symbol = row.get("symbol", symbol)
                funding_time = row.get("funding_time_ms", row.get("fundingTime", row.get("funding_time")))
                rate = row.get("rate", row.get("fundingRate"))
            else:
                row_symbol = symbol
                funding_time, rate = row[0], row[1]
            if not row_symbol:
                raise SnapshotError("missing funding symbol")
            normalized.append({
                "symbol": row_symbol,
                "funding_time_ms": _milliseconds(funding_time, "funding_time_ms"),
                "rate": _decimal(rate, "funding rate"),
            })
        except (IndexError, TypeError, SnapshotError) as error:
            raise SnapshotError(f"invalid funding row {position}") from error
    return normalized


def canonical_funding_prints(
    rows: Iterable[Mapping],
    *,
    symbols: Sequence[str],
    start_ms: int,
    end_ms: int,
) -> list[dict]:
    canonical = []
    for row in rows:
        if row["symbol"] not in symbols:
            raise SnapshotError(f"unexpected funding symbol {row['symbol']}")
        funding_time = _milliseconds(row["funding_time_ms"], "funding_time_ms")
        if funding_time < start_ms or funding_time >= end_ms:
            raise SnapshotError(f"funding print outside window for {row['symbol']} at {funding_time}")
        canonical.append({
            "symbol": row["symbol"],
            "funding_time_ms": funding_time,
            "rate": decimal_text(row["rate"]),
        })
    canonical = _dedupe(canonical, ("symbol", "funding_time_ms"), "funding print")
    order = {symbol: index for index, symbol in enumerate(symbols)}
    canonical.sort(key=lambda row: (order[row["symbol"]], row["funding_time_ms"]))
    return canonical


def coverage_report(
    klines: Sequence[Mapping],
    funding_prints: Sequence[Mapping],
    *,
    symbols: Sequence[str],
) -> dict:
    """Summarize input coverage without treating missing optional data as zero."""
    report = {"symbols": {}}
    for symbol in symbols:
        rows = [row for row in klines if row["symbol"] == symbol]
        taker_missing = sum(row.get("taker_buy_volume") is None for row in rows)
        funding_times = [row["funding_time_ms"] for row in funding_prints if row["symbol"] == symbol]
        gaps = [later - earlier for earlier, later in zip(funding_times, funding_times[1:])]
        report["symbols"][symbol] = {
            "bars": len(rows),
            "first_open_ms": rows[0]["open_ms"] if rows else None,
            "last_open_ms": rows[-1]["open_ms"] if rows else None,
            "taker_missing": taker_missing,
            "taker_coverage": (len(rows) - taker_missing) / len(rows) if rows else 0,
            "funding_prints": len(funding_times),
            "funding_first_ms": funding_times[0] if funding_times else None,
            "funding_last_ms": funding_times[-1] if funding_times else None,
            "funding_max_gap_ms": max(gaps) if gaps else None,
        }
    return report


def canonical_json_bytes(payload: Mapping) -> bytes:
    return json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False,
    ).encode("utf-8")


def build_snapshot(
    klines: Iterable[Mapping],
    funding_prints: Iterable[Mapping] = (),
    *,
    symbols: Sequence[str],
    interval: str,
    start_ms: int,
    end_ms: int,
    source: Mapping,
) -> dict:
    """Build a fingerprinted research snapshot payload.

    Optional funding/taker coverage is reported explicitly. Missing funding or
    taker data never becomes zero in the canonical rows.
    """
    canonical_kline_rows = canonical_klines(
        klines, symbols=symbols, interval=interval, start_ms=start_ms, end_ms=end_ms,
    )
    normalized_funding = normalize_funding_rows(funding_prints)
    canonical_funding = canonical_funding_prints(
        normalized_funding, symbols=symbols, start_ms=start_ms, end_ms=end_ms,
    )
    payload = {
        "schema_version": SNAPSHOT_SCHEMA_VERSION,
        "market": "spot",
        "timeframe": interval,
        "symbols": list(symbols),
        "window": {"start_ms": start_ms, "end_ms": end_ms},
        "source": dict(source),
        "coverage": coverage_report(canonical_kline_rows, canonical_funding, symbols=symbols),
        "klines": canonical_kline_rows,
        "funding_prints": canonical_funding,
    }
    payload["sha256"] = sha256(canonical_json_bytes(payload)).hexdigest()
    return payload


def verify_snapshot(snapshot: Mapping) -> list[str]:
    """Return snapshot validation errors, including a fingerprint mismatch."""
    errors = []
    if not isinstance(snapshot, Mapping):
        return ["snapshot is not a mapping"]
    expected = dict(snapshot)
    actual_hash = expected.pop("sha256", None)
    if not actual_hash:
        errors.append("missing sha256")
    elif sha256(canonical_json_bytes(expected)).hexdigest() != actual_hash:
        errors.append("sha256 mismatch")
    try:
        canonical_klines(
            expected.get("klines", []),
            symbols=expected.get("symbols", []),
            interval=expected.get("timeframe", ""),
            start_ms=expected.get("window", {}).get("start_ms", 0),
            end_ms=expected.get("window", {}).get("end_ms", 0),
        )
        canonical_funding_prints(
            normalize_funding_rows(expected.get("funding_prints", [])),
            symbols=expected.get("symbols", []),
            start_ms=expected.get("window", {}).get("start_ms", 0),
            end_ms=expected.get("window", {}).get("end_ms", 0),
        )
    except SnapshotError as error:
        errors.append(str(error))
    return errors


def preflight_snapshot(
    klines: Iterable[Mapping],
    funding_prints: Iterable[Mapping] = (),
    *,
    symbols: Sequence[str],
    interval: str,
    start_ms: int,
    end_ms: int,
    source: Mapping,
) -> dict:
    """Validate a candidate snapshot and return an operator-readable report."""
    try:
        snapshot = build_snapshot(
            klines,
            funding_prints,
            symbols=symbols,
            interval=interval,
            start_ms=start_ms,
            end_ms=end_ms,
            source=source,
        )
    except SnapshotError as error:
        return {"valid": False, "errors": [str(error)], "sha256": None, "coverage": None}
    return {
        "valid": True,
        "errors": [],
        "sha256": snapshot["sha256"],
        "coverage": snapshot["coverage"],
    }


def snapshot_json_bytes(snapshot: Mapping) -> bytes:
    return canonical_json_bytes(snapshot)


def write_snapshot(snapshot: Mapping, path) -> None:
    """Atomically write canonical snapshot JSON."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".{target.name}.tmp")
    temporary.write_bytes(snapshot_json_bytes(snapshot) + b"\n")
    temporary.replace(target)


def read_snapshot(path) -> dict:
    """Read and verify a canonical snapshot artifact."""
    snapshot = json.loads(Path(path).read_text())
    errors = verify_snapshot(snapshot)
    if errors:
        raise SnapshotError("; ".join(errors))
    return snapshot


def attach_funding_rows(bars: Sequence[Mapping], prints: Sequence, *, step_ms: int) -> list[dict]:
    """Attach newly available funding prints to each bar without look-ahead.

    This is the pure shared form of `backend.funding.attach_funding`: a print is in
    a bar bucket when `previous_close_ms < funding_time <= close_ms`.
    """
    normalized = sorted(
        ((_milliseconds(row[0] if not isinstance(row, Mapping) else row.get("funding_time_ms"), "funding_time_ms"),
          _decimal(row[1] if not isinstance(row, Mapping) else row.get("rate"), "rate"))
         for row in prints),
        key=lambda row: row[0],
    )
    first_ms = normalized[0][0] if normalized else None
    attached = []
    cursor = 0
    previous_close_ms = None
    for bar in bars:
        open_ms = _milliseconds(bar.get("open_ms", bar.get("open_ts")), "open_ms")
        close_ms = int(bar.get("close_ms", open_ms + step_ms - 1))
        bucket = []
        while cursor < len(normalized) and normalized[cursor][0] <= close_ms:
            timestamp, rate = normalized[cursor]
            if previous_close_ms is not None and timestamp > previous_close_ms:
                bucket.append((timestamp, rate))
            cursor += 1
        attached.append({
            **dict(bar),
            "open_ms": open_ms,
            "close_ms": close_ms,
            "funding": bucket,
            "funding_first_ms": first_ms,
        })
        previous_close_ms = close_ms
    return attached


def funding_rows_from_zip(content: bytes) -> list[tuple[int, str]]:
    """Parse one official Binance USDⓈ-M funding-rate archive zip."""
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            name = archive.namelist()[0]
            lines = archive.read(name).decode().splitlines()
    except (IndexError, KeyError, zipfile.BadZipFile, UnicodeDecodeError) as error:
        raise SnapshotError("invalid funding archive zip") from error
    rows = []
    for line in lines[1:]:
        parts = line.split(",")
        if len(parts) < 3 or not parts[0].strip():
            continue
        rows.append((int(parts[0]), parts[2].strip()))
    return rows


def funding_rows_from_csv(text: str, *, symbol: str | None = None) -> list[dict]:
    """Parse normalized funding CSV content with funding_time/rate columns."""
    rows = []
    for row in csv.DictReader(io.StringIO(text)):
        rows.append({
            "symbol": row.get("symbol") or symbol,
            "funding_time_ms": row.get("funding_time_ms") or row.get("calc_time") or row.get("fundingTime"),
            "rate": row.get("rate") or row.get("last_funding_rate") or row.get("fundingRate"),
        })
    return normalize_funding_rows(rows, symbol)


def _request_json(client: httpx.Client, url: str, params: Mapping, *, attempts: int = 3):
    for attempt in range(attempts):
        try:
            response = client.get(url, params=params)
        except httpx.TransportError:
            if attempt + 1 >= attempts:
                raise
            time.sleep(0.5 * (attempt + 1))
            continue
        if response.status_code == 429 and attempt + 1 < attempts:
            retry_after = response.headers.get("Retry-After")
            try:
                delay = min(30.0, max(0.1, float(retry_after))) if retry_after else 0.5 * (attempt + 1)
            except ValueError:
                delay = 0.5 * (attempt + 1)
            time.sleep(delay)
            continue
        response.raise_for_status()
        return response.json()
    raise SnapshotError("request retry budget exhausted")


def fetch_spot_klines(
    symbol: str,
    interval: str,
    start_ms: int,
    end_ms: int,
    *,
    client: httpx.Client | None = None,
    base_url: str = DEFAULT_API_URL,
    page_limit: int = 1000,
) -> list[dict]:
    """Fetch closed Spot klines over a half-open UTC window without credentials."""
    owns_client = client is None
    client = client or httpx.Client(timeout=30)
    step_ms = interval_step_ms(interval)
    rows = []
    cursor = start_ms
    try:
        while cursor < end_ms:
            payload = _request_json(
                client,
                f"{base_url.rstrip('/')}/api/v3/klines",
                {
                    "symbol": symbol,
                    "interval": interval,
                    "startTime": cursor,
                    "endTime": end_ms - 1,
                    "limit": page_limit,
                },
            )
            page = normalize_klines(payload, symbol, interval)
            page = [row for row in page if start_ms <= row["open_ms"] < end_ms]
            if not page:
                break
            rows.extend(page)
            next_cursor = page[-1]["open_ms"] + step_ms
            if next_cursor <= cursor:
                raise SnapshotError(f"kline pagination did not advance for {symbol}")
            cursor = next_cursor
            if len(payload) < page_limit:
                break
        return rows
    finally:
        if owns_client:
            client.close()


def fetch_funding_archive(
    symbol: str,
    start_ms: int,
    end_ms: int,
    *,
    client: httpx.Client | None = None,
    archive_url: str = FUNDING_ARCHIVE_URL,
) -> list[tuple[int, str]]:
    """Fetch official public funding-archive prints, using daily files for partial months."""
    owns_client = client is None
    client = client or httpx.Client(timeout=60)
    start = datetime.fromtimestamp(start_ms / 1000, timezone.utc)
    end = datetime.fromtimestamp(end_ms / 1000, timezone.utc)
    rows = []
    try:
        year, month = start.year, start.month
        while (year, month) <= (end.year, end.month):
            monthly_url = (
                f"{archive_url.rstrip('/')}/monthly/fundingRate/{symbol}/"
                f"{symbol}-fundingRate-{year}-{month:02d}.zip"
            )
            response = client.get(monthly_url)
            if response.status_code == 200:
                rows.extend(funding_rows_from_zip(response.content))
            elif response.status_code == 404:
                month_days = []
                day = datetime(year, month, 1, tzinfo=timezone.utc)
                while (day.year, day.month) == (year, month) and day < end:
                    if day.timestamp() * 1000 >= start_ms - 86_400_000:
                        month_days.append(day)
                    day += timedelta(days=1)
                for day in month_days:
                    daily_url = (
                        f"{archive_url.rstrip('/')}/daily/fundingRate/{symbol}/"
                        f"{symbol}-fundingRate-{day.year}-{day.month:02d}-{day.day:02d}.zip"
                    )
                    daily = client.get(daily_url)
                    if daily.status_code == 200:
                        rows.extend(funding_rows_from_zip(daily.content))
                    elif daily.status_code != 404:
                        daily.raise_for_status()
            else:
                response.raise_for_status()
            month += 1
            if month == 13:
                year, month = year + 1, 1
        return sorted(
            {(int(timestamp), rate) for timestamp, rate in rows if start_ms <= int(timestamp) < end_ms}
        )
    finally:
        if owns_client:
            client.close()
