from uuid import uuid4

from sqlalchemy import and_, column, update, values
from sqlalchemy.dialects.postgresql import insert

from .database import candle_identity, candle_outbox, candles


def identity(row):
    return {name: row[name] for name in candle_identity}


def matches(table, key):
    return and_(*(table.c[name] == value for name, value in key.items()))


async def save_candle(connection, candle, *, emit=True):
    """Upsert one candle and, for a closed one, its outbox event in the caller's transaction."""
    statement = insert(candles).values(candle)
    await connection.execute(statement.on_conflict_do_update(
        index_elements=list(candle_identity),
        set_={name: statement.excluded[name] for name in (
            "open", "high", "low", "close", "volume", "taker_buy_volume", "is_closed", "signal",
        )},
        where=candles.c.is_closed.is_(False),
    ))
    if not candle["is_closed"] or not emit:
        return 0
    event = await connection.scalar(insert(candle_outbox).values(id=uuid4(), **identity(candle)).on_conflict_do_nothing(
        index_elements=list(candle_identity),
    ).returning(candle_outbox.c.id))
    return int(event is not None)


async def save_history(connection, rows):
    """Upsert candles without events: seeded history and bars behind an unrepaired gap."""
    if not rows:
        return
    statement = insert(candles).values(rows)
    await connection.execute(statement.on_conflict_do_update(
        index_elements=list(candle_identity),
        set_={name: statement.excluded[name] for name in (
            "open", "high", "low", "close", "volume", "taker_buy_volume", "is_closed",
        )},
        where=candles.c.is_closed.is_(False),
    ))


async def repair_taker_buy_volume(connection, rows):
    updates = [
        [*(row[name] for name in candle_identity), row["taker_buy_volume"]]
        for row in rows
        if row.get("is_closed") and row.get("taker_buy_volume") is not None
    ]
    if not updates:
        return 0
    incoming = values(
        *(
            column(name, candles.c[name].type)
            for name in (*candle_identity, "taker_buy_volume")
        ),
        name="incoming",
    ).data(updates)
    result = await connection.execute(
        update(candles)
        .where(
            *(candles.c[name] == incoming.c[name] for name in candle_identity),
            candles.c.is_closed.is_(True),
            candles.c.taker_buy_volume.is_(None),
        )
        .values(taker_buy_volume=incoming.c.taker_buy_volume)
    )
    return result.rowcount or 0
