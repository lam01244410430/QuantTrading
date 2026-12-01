from uuid import uuid4

from sqlalchemy import and_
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
        set_={name: statement.excluded[name] for name in ("open", "high", "low", "close", "volume", "is_closed", "signal")},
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
        set_={name: statement.excluded[name] for name in ("open", "high", "low", "close", "volume", "is_closed")},
        where=candles.c.is_closed.is_(False),
    ))
