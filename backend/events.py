"""Server-Sent Events that tell one admin's dashboard when to refetch.

Events carry no account data: each is derived from committed PostgreSQL state,
so a client that reconnects only has to refetch once.
"""
import asyncio
import json
from time import monotonic

from sqlalchemy import func, select

from .database import ops_alerts, paper_bot_events, paper_bots, paper_risk_settings, paper_trade_orders

POLL_SECONDS = 1.0
HEARTBEAT_SECONDS = 15.0
MAX_STREAM_SECONDS = 600.0


async def snapshot(engine, username):
    async with engine.connect() as connection:
        orders = (await connection.execute(select(
            func.count(), func.max(paper_trade_orders.c.updated_at),
            func.count().filter(paper_trade_orders.c.status == "filled"),
        ).where(paper_trade_orders.c.username == username))).one()
        bot_events = (await connection.execute(select(
            func.count(), func.max(paper_bot_events.c.created_at),
        ).select_from(paper_bot_events.join(paper_bots)).where(paper_bots.c.username == username))).one()
        halted = await connection.scalar(select(paper_risk_settings.c.halted).where(
            paper_risk_settings.c.username == username))
        alerts = (await connection.execute(select(
            func.count().filter(ops_alerts.c.status == "open"), func.max(ops_alerts.c.opened_at),
            func.max(ops_alerts.c.resolved_at),
        ))).one()
    return {"orders": tuple(orders[:2]), "filled": orders[2], "bots": tuple(bot_events), "halted": bool(halted),
            "alerts": tuple(alerts)}


def changes(previous, current):
    """Event names for the difference between two snapshots."""
    names = []
    if current["filled"] > previous["filled"]:
        names.append("order.filled")
    elif current["orders"] != previous["orders"]:
        names.append("order.updated")
    if current["bots"] != previous["bots"]:
        names.append("bot.event")
    if current["halted"] and not previous["halted"]:
        names.append("risk.halted")
    if current.get("alerts") != previous.get("alerts"):
        names.append("ops.alert")
    return names


def frame(event, event_id, data=None):
    return f"id: {event_id}\nevent: {event}\ndata: {json.dumps(data or {})}\n\n"


async def stream(engine, username, *, poll=POLL_SECONDS, max_seconds=None,
                 heartbeat=HEARTBEAT_SECONDS, sleep=asyncio.sleep):
    started = last_sent = monotonic()
    max_seconds = MAX_STREAM_SECONDS if max_seconds is None else max_seconds
    sequence = 0
    previous = await snapshot(engine, username)
    # `ready` also follows every reconnect, which is the client's cue to refetch.
    yield "retry: 3000\n" + frame("ready", sequence)
    while monotonic() - started < max_seconds:
        await sleep(poll)
        current = await snapshot(engine, username)
        for name in changes(previous, current):
            sequence += 1
            last_sent = monotonic()
            yield frame(name, sequence)
        previous = current
        if monotonic() - last_sent >= heartbeat:
            last_sent = monotonic()
            yield ": keep-alive\n\n"
