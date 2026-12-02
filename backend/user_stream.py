"""Binance user-data stream: pushes order and trade updates into the mirror between reconciliations."""
import asyncio
import hashlib
import hmac
import json
import logging
import random
import time
from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

from cryptography.exceptions import InvalidTag
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from . import credentials, exchange, live
from .database import exchange_credentials, live_fills, live_orders, trading_controls

logger = logging.getLogger(__name__)
# One per exchange environment, matching exchange.SANDBOX_URLS and exchange.LIVE_URL.
SANDBOX_WS_URLS = {
    exchange.LIVE_ENVIRONMENT: "wss://ws-api.binance.com:443/ws-api/v3",
    "testnet": "wss://ws-api.testnet.binance.vision/ws-api/v3",
    "demo": "wss://demo-ws-api.binance.com/ws-api/v3",
}
MAX_BACKOFF_SECONDS = 60.0


async def apply_event(engine, event: dict) -> bool:
    """Mirror one executionReport; anything it cannot place is left to reconciliation."""
    if event.get("e") != "executionReport":
        return False
    # A cancel report carries a new client order ID in `c` and the cancelled order's in `C`.
    ids = [value for value in (event.get("C"), event.get("c")) if value]
    async with engine.begin() as connection:
        if await connection.scalar(
            select(trading_controls.c.sandbox).where(trading_controls.c.id == 1)
        ) != exchange.sandbox():
            return False
        order = (await connection.execute(
            select(live_orders).where(live_orders.c.client_order_id.in_(ids), live_orders.c.symbol == event["s"])
        )).mappings().first()
        if order is None:
            return False
        await live._apply_exchange_order(connection, order["id"], {
            "orderId": event["i"], "status": event["X"], "executedQty": event["z"],
            "cummulativeQuoteQty": event.get("Z", "0"),
        })
        if event.get("x") == "TRADE" and int(event.get("t", -1)) >= 0:
            await connection.execute(pg_insert(live_fills).values(
                symbol=order["symbol"], trade_id=event["t"], order_id=order["id"],
                price=Decimal(event["L"]), quantity=Decimal(event["l"]),
                fee=Decimal(event.get("n") or "0"), fee_asset=event.get("N") or "",
                liquidity="maker" if event.get("m") else "taker",
                traded_at=datetime.fromtimestamp(event["T"] / 1000, timezone.utc),
            ).on_conflict_do_nothing())
    return True


async def _call(socket, method: str, params: dict | None = None) -> dict:
    request_id = uuid4().hex  # Binance accepts only ^[a-zA-Z0-9-_]{1,36}$
    await socket.send(json.dumps({"id": request_id, "method": method, **({"params": params} if params else {})}))
    while True:
        reply = json.loads(await asyncio.wait_for(socket.recv(), 10))
        if reply.get("id") == request_id or (reply.get("id") is None and "status" in reply):
            if reply.get("status") != 200:
                raise RuntimeError(f"{method} refused: {reply.get('status')} {(reply.get('error') or {}).get('code')}")
            return reply["result"]


async def session(engine, socket, api_key: str, api_secret: str) -> None:
    """Subscribe on an open socket and mirror events until it closes."""
    server = (await _call(socket, "time"))["serverTime"]
    params = {"apiKey": api_key, "timestamp": int(server)}
    payload = "&".join(f"{key}={value}" for key, value in sorted(params.items()))
    params["signature"] = hmac.new(api_secret.encode(), payload.encode(), hashlib.sha256).hexdigest()
    await _call(socket, "userDataStream.subscribe.signature", params)
    logger.info("User-data stream subscribed")
    async for raw in socket:
        event = json.loads(raw).get("event")
        if not isinstance(event, dict):
            continue
        if event.get("e") == "eventStreamTerminated":
            return
        try:
            await apply_event(engine, event)
        except Exception:
            logger.warning("User-data event %s could not be applied; reconciliation will catch up", event.get("e"))


ACCOUNT_POLL_SECONDS = 30.0


async def run(engine, *, connect=None, sleep=asyncio.sleep) -> None:
    """One subscription per exchange account: the shared key and every user's stored key."""
    if exchange.mode() == "paper":
        return
    if connect is None:
        from websockets.asyncio.client import connect
    streams: dict[tuple, asyncio.Task] = {}
    try:
        while True:
            wanted = await _accounts(engine)
            for account in set(streams) - set(wanted):
                streams.pop(account).cancel()
            for account, found in wanted.items():
                if account not in streams:
                    streams[account] = asyncio.create_task(_stream(engine, found, connect, sleep))
            await sleep(ACCOUNT_POLL_SECONDS)
    finally:
        for task in streams.values():
            task.cancel()
        await asyncio.gather(*streams.values(), return_exceptions=True)


async def _accounts(engine) -> dict[tuple, tuple[str, str]]:
    """Key pairs to subscribe with, keyed so that a replaced key restarts its stream."""
    wanted = {}
    if (shared := exchange.credentials()) is not None:
        wanted[(None, None)] = shared
    key = credentials.master_key()
    if key is None:
        return wanted
    try:
        async with engine.connect() as connection:
            rows = (await connection.execute(
                select(exchange_credentials).where(exchange_credentials.c.sandbox == exchange.sandbox())
            )).mappings().all()
    except Exception:
        logger.warning("Stored exchange credentials could not be read; keeping the shared stream only")
        return wanted
    for row in rows:
        try:
            wanted[(row["username"], row["updated_at"])] = tuple(
                credentials.decrypt(key, row[field], row["username"], row["sandbox"], field)
                for field in ("api_key", "api_secret")
            )
        except InvalidTag:
            continue
    return wanted


async def _stream(engine, found, connect, sleep) -> None:
    """Keep one subscription open with jittered backoff. Reconciliation stays the source of repair."""
    url, delay = SANDBOX_WS_URLS[exchange.sandbox()], 1.0
    while True:
        started = time.monotonic()
        try:
            async with connect(url) as socket:
                await session(engine, socket, *found)
        except asyncio.CancelledError:
            raise
        except Exception as error:
            logger.warning("User-data stream disconnected: %s", type(error).__name__)
        delay = 1.0 if time.monotonic() - started > MAX_BACKOFF_SECONDS else min(MAX_BACKOFF_SECONDS, delay * 2)
        await sleep(delay * random.uniform(0.5, 1.0))
