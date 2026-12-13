"""Publish daily J1/R2b observations from a local paper snapshot.

The JSON bundle contains the approved scope (owner, j1_bot_id, r2b_bot_id),
as_of_utc, and arrays named bots, intents, orders and fills, plus an
optional decisions array of paper_rotation_decisions rows. Supply both bot
ID flags to check the bundle against UUIDs confirmed separately. Rows use
the paper table column names. Bot and order ownership comes from username.
Intent, fill and decision scope follows foreign keys and any scope fields
on their rows.

Days use candle open time in UTC. Intent status describes the snapshot time.
A stand_aside decision mark makes stand_aside true with evidence
stand_aside_recorded; without a mark it stays blank, because older history
may omit hedge closes on stop/delete and a day with no intents has no
decision evidence.
"""

import argparse
import csv
import os
from collections import Counter, defaultdict
from datetime import date, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, Field

_ACTIONS = {
    ("spot", "BUY"): "spot_buy",
    ("spot", "SELL"): "spot_sell",
    ("futures", "SELL"): "hedge_open",
    ("futures", "BUY"): "hedge_close",
}
_ROLES = ("j1", "r2b")
_BOT_FIELDS = (
    "actions", "intents", "placed", "filled_spot_orders", "pending", "rejected",
    "expired", "cancelled", "stand_aside", "evidence",
)
_HEADER = (
    "schema_version", "signal_day_utc", "as_of_utc",
    *(f"{role}_{field}" for role in _ROLES for field in _BOT_FIELDS),
    "clock_match",
)


class _Scope(BaseModel):
    owner: str = Field(min_length=1)
    j1_bot_id: UUID
    r2b_bot_id: UUID


class _ScopedRow(BaseModel):
    username: str | None = None
    venue: str | None = None

    def matches_scope(self, owner: str) -> bool:
        return self.username in (None, owner) and self.venue in (None, "paper")


class _Bot(BaseModel):
    id: UUID
    username: str
    venue: str


class _Intent(_ScopedRow):
    id: UUID
    bot_id: UUID
    exchange: str = Field(min_length=1)
    market: Literal["spot", "futures"]
    timeframe: str = Field(min_length=1)
    symbol: str
    open_ts: AwareDatetime
    action: Literal["BUY", "SELL"]
    status: Literal["pending", "placed", "rejected", "expired", "cancelled"]
    order_id: UUID | None = None
    created_at: AwareDatetime | None = None


class _Order(_ScopedRow):
    id: UUID
    bot_id: UUID | None
    username: str
    symbol: str
    side: Literal["BUY", "SELL"]


class _Fill(_ScopedRow):
    order_id: UUID
    bot_id: UUID | None = None
    quantity: Decimal
    filled_at: AwareDatetime


class _Decision(_ScopedRow):
    bot_id: UUID
    candle_open_ts: AwareDatetime
    recorded_at: AwareDatetime | None = None
    outcome: str
    reason: str | None = None


class _Bundle(BaseModel):
    scope: _Scope
    as_of_utc: AwareDatetime
    bots: list[_Bot]
    intents: list[_Intent]
    orders: list[_Order]
    fills: list[_Fill]
    decisions: list[_Decision] = []


def _bot_ids(bundle: _Bundle, expected: tuple[UUID, UUID] | None) -> tuple[UUID, UUID]:
    scope = bundle.scope
    ids = (scope.j1_bot_id, scope.r2b_bot_id)
    if ids[0] == ids[1]:
        raise ValueError("scope requires two distinct bot UUIDs")
    if expected is not None and ids != expected:
        raise ValueError("scope bot UUIDs do not match the requested J1 and R2b UUIDs")

    selected = [bot for bot in bundle.bots if bot.id in ids]
    if (
        len(selected) != len(ids)
        or {bot.id for bot in selected} != set(ids)
        or any(bot.username != scope.owner or bot.venue != "paper" for bot in selected)
    ):
        raise ValueError("scope requires both bot rows under the requested owner and paper venue")
    return ids


def _filled_orders(bundle: _Bundle, bot_ids: tuple[UUID, UUID]) -> dict[UUID, _Order]:
    owner = bundle.scope.owner
    orders: dict[UUID, _Order] = {}
    for order in bundle.orders:
        if order.bot_id in bot_ids and order.matches_scope(owner):
            if order.id in orders:
                raise ValueError(f"duplicate paper order id: {order.id}")
            orders[order.id] = order

    filled = {}
    for fill in bundle.fills:
        order = orders.get(fill.order_id)
        if (
            order is not None and fill.matches_scope(owner) and fill.bot_id in (None, order.bot_id)
            and fill.quantity > 0 and fill.filled_at <= bundle.as_of_utc
        ):
            filled[order.id] = order
    return filled


def _bot_row(
    intents: list[_Intent], filled_orders: dict[UUID, _Order], stand_aside: bool = False,
) -> tuple:
    actions = {_ACTIONS[intent.market, intent.action] for intent in intents}
    counts = Counter(intent.status for intent in intents)
    filled = set()
    for intent in intents:
        order = filled_orders.get(intent.order_id)
        if (
            intent.market == "spot" and order is not None
            and (order.bot_id, order.symbol, order.side) == (intent.bot_id, intent.symbol, intent.action)
        ):
            filled.add(order.id)

    return (
        "|".join(action for action in _ACTIONS.values() if action in actions),
        len(intents), counts["placed"], len(filled), counts["pending"],
        counts["rejected"], counts["expired"], counts["cancelled"],
        "true" if stand_aside else None,
        "stand_aside_recorded" if stand_aside else "observed" if intents else "no_evidence",
    )


def _clock_match(j1: list[_Intent], r2b: list[_Intent]) -> str | None:
    if not j1 or not r2b:
        return None
    # Both Spot and hedge intents carry the decision candle's open, including
    # for a hedge that executes on the futures market after that decision.
    clocks = [
        {(intent.exchange, intent.timeframe, intent.open_ts) for intent in intents}
        for intents in (j1, r2b)
    ]
    return "true" if clocks[0] == clocks[1] else "false"


def _publish_day(path: Path, row: tuple) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".paper-report-", dir=path.parent) as staging:
        staged = Path(staging) / path.name
        with staged.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream, lineterminator="\n")
            writer.writerow(_HEADER)
            writer.writerow(row)

        try:
            # Creating the version's final name is atomic and cannot overwrite a retry.
            os.link(staged, path)
        except FileExistsError:
            if path.is_symlink() or not path.is_file() or path.read_bytes() != staged.read_bytes():
                raise ValueError(f"report already exists with different content: {path}") from None


def export_daily(
    input_path: Path,
    start_date: date,
    end_date: date,
    out_dir: Path,
    *,
    bot_ids: tuple[UUID, UUID] | None = None,
) -> list[Path]:
    """Return paths of one immutable CSV per day in the inclusive UTC range."""
    if start_date > end_date:
        raise ValueError("start date must be on or before end date")
    bundle = _Bundle.model_validate_json(input_path.read_bytes())
    j1_id, r2b_id = selected = _bot_ids(bundle, bot_ids)
    as_of = bundle.as_of_utc.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    filled_orders = _filled_orders(bundle, selected)

    daily: dict[tuple[date, UUID], list[_Intent]] = defaultdict(list)
    seen: set[UUID] = set()
    for intent in bundle.intents:
        if intent.bot_id not in selected or not intent.matches_scope(bundle.scope.owner):
            continue
        if intent.open_ts > bundle.as_of_utc or (
            intent.created_at is not None and intent.created_at > bundle.as_of_utc
        ):
            continue
        day = intent.open_ts.astimezone(timezone.utc).date()
        if start_date <= day <= end_date:
            if intent.id in seen:
                raise ValueError(f"duplicate paper intent id: {intent.id}")
            seen.add(intent.id)
            daily[day, intent.bot_id].append(intent)

    stand_aside_days: set[tuple[date, UUID]] = set()
    for decision in bundle.decisions:
        if (
            decision.bot_id not in selected or decision.outcome != "stand_aside"
            or not decision.matches_scope(bundle.scope.owner)
            or decision.candle_open_ts > bundle.as_of_utc
            or (decision.recorded_at is not None and decision.recorded_at > bundle.as_of_utc)
        ):
            continue
        day = decision.candle_open_ts.astimezone(timezone.utc).date()
        if start_date <= day <= end_date:
            stand_aside_days.add((day, decision.bot_id))

    paths = []
    for offset in range((end_date - start_date).days + 1):
        day = start_date + timedelta(days=offset)
        j1, r2b = daily.get((day, j1_id), []), daily.get((day, r2b_id), [])
        path = out_dir / day.isoformat() / as_of / "paper_bot_daily.csv"
        _publish_day(path, (
            1, day.isoformat(), as_of,
            *_bot_row(j1, filled_orders, (day, j1_id) in stand_aside_days),
            *_bot_row(r2b, filled_orders, (day, r2b_id) in stand_aside_days),
            _clock_match(j1, r2b),
        ))
        paths.append(path)
    return paths


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Publish J1/R2b observations by UTC candle open date from a local JSON snapshot.",
        epilog="Blank stand_aside means unknown; true means a stand_aside decision was recorded. "
               "Older history may omit hedge closes on stop/delete.",
    )
    parser.add_argument("--input", required=True, type=Path, help="Paper snapshot JSON")
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--date", type=date.fromisoformat, help="One UTC date (YYYY-MM-DD)")
    parser.add_argument("--start-date", type=date.fromisoformat, help="First UTC date (inclusive)")
    parser.add_argument("--end-date", type=date.fromisoformat, help="Last UTC date (inclusive)")
    parser.add_argument("--j1-bot-id", type=UUID, help="Confirm the bundle's J1 UUID")
    parser.add_argument("--r2b-bot-id", type=UUID, help="Confirm the bundle's R2b UUID")
    args = parser.parse_args()

    if args.date is not None and args.start_date is None and args.end_date is None:
        start = end = args.date
    elif args.date is None and args.start_date is not None and args.end_date is not None:
        start, end = args.start_date, args.end_date
    else:
        parser.error("use --date or both --start-date and --end-date")

    bot_ids = None
    if args.j1_bot_id is not None or args.r2b_bot_id is not None:
        if args.j1_bot_id is None or args.r2b_bot_id is None:
            parser.error("provide both --j1-bot-id and --r2b-bot-id to confirm scope")
        bot_ids = (args.j1_bot_id, args.r2b_bot_id)

    try:
        export_daily(args.input, start, end, args.out_dir, bot_ids=bot_ids)
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
