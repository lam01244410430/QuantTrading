"""Guarded exchange orders. The exchange is the source of truth; these tables mirror it."""
import logging
from datetime import datetime, timedelta, timezone
from decimal import Decimal, localcontext
from hashlib import sha256
from os import environ
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from starlette.concurrency import run_in_threadpool

from quanttrading.engine import ACCOUNTING

from . import auth, credentials, exchange, trading
from .database import (
    admins, audit_log, exchange_credentials, live_equity_snapshots, live_fills, live_orders, live_risk_settings,
    market_series_state, paper_bot_intents, paper_bots, reconciliation_breaks, trading_controls,
)
from .exchange import ExchangeError, ExchangeUnavailable
from .market import EXCHANGE, MARKET, QUOTE_ASSET, SYMBOLS, base_asset
from .schemas import (
    GlobalHaltStatus, LiveAccount, LiveActivity, LiveCredentialsUpdate, LiveFill, LiveHaltStatus, LiveOrder,
    LiveOrderList, LiveOrderRequest,
    LiveRiskSettingsUpdate, LiveRiskStatus, LiveStatus, PaperBalance, ReconciliationBreak,
    ReconciliationBreakList, TradingControls,
    LIVE_BOT_CAPITAL_USDT, LIVE_BOT_ENTRY_NOTIONAL_USDT,
)

logger = logging.getLogger(__name__)
ACTIVE = ("pending_submit", "new", "partially_filled")
EXCHANGE_STATUS = {
    "NEW": "new", "PENDING_NEW": "new", "PENDING_CANCEL": "new", "PARTIALLY_FILLED": "partially_filled",
    "FILLED": "filled", "CANCELED": "cancelled", "REJECTED": "rejected",
    "EXPIRED": "expired", "EXPIRED_IN_MATCH": "expired",
}
MAX_PRICE_DEVIATION_PCT = Decimal(environ.get("QT_MAX_PRICE_DEVIATION_PCT", "5"))
ORDER_RATE_LIMIT = int(environ.get("QT_ORDER_RATE_LIMIT", "30"))
ORDER_RATE_WINDOW_SECONDS = 60
MAX_ADAPTER_FAILURES = 5
# Real-money orders: a fixed ceiling per order, not configurable, on top of the user's own risk limits.
LIVE_MAX_ORDER_NOTIONAL_USDT = Decimal("20")
# A signed request older than the recvWindow can no longer be accepted by the exchange.
SUBMIT_GRACE = timedelta(seconds=60)
FILL_SYNC_WINDOW = timedelta(days=1)
BASELINE_PRICE_MAX_AGE = timedelta(minutes=5)
CONFIRM_LIMIT, CONFIRM_WINDOW_SECONDS = 5, 900
ADMIT = """
local count = redis.call('INCR', KEYS[1])
if count == 1 then redis.call('EXPIRE', KEYS[1], ARGV[2]) end
if count > tonumber(ARGV[1]) then return math.max(1, redis.call('TTL', KEYS[1])) end
return 0
"""


def _text(value) -> str:
    return format(Decimal(value).quantize(trading.QUANTUM), "f")


def _now() -> datetime:
    return datetime.now(timezone.utc)


async def _for_user(source, username: str):
    """`source` is one adapter used for every user (or None), or the `Accounts` registry."""
    return await source.adapter(username) if isinstance(source, credentials.Accounts) else source


def require_adapter(adapter):
    if exchange.mode() == "paper":
        raise HTTPException(409, detail="exchange_mode_paper")
    if adapter is None:
        raise HTTPException(503, detail="exchange_credentials_missing")
    return adapter


async def admit(
    redis, username: str, *, scope: str = "orders",
    limit: int = ORDER_RATE_LIMIT, window: int = ORDER_RATE_WINDOW_SECONDS,
) -> None:
    """Per-user request limit; fails closed when Redis is down."""
    key = "qt:{" + scope + "}:" + sha256(username.encode()).hexdigest()
    try:
        retry = await redis.eval(ADMIT, 1, key, limit, window)
    except Exception:
        raise HTTPException(503, detail="rate_limit_unavailable") from None
    if retry:
        raise HTTPException(429, detail="order_rate_limited", headers={"Retry-After": str(retry)})


async def _audit(connection, username: str, action: str, **detail) -> None:
    await connection.execute(insert(audit_log).values(username=username, action=action, detail=detail))


async def _settings(connection, username: str, *, lock: bool = False):
    await connection.execute(
        pg_insert(live_risk_settings).values(username=username).on_conflict_do_nothing()
    )
    query = select(live_risk_settings).where(live_risk_settings.c.username == username)
    return (await connection.execute(query.with_for_update() if lock else query)).mappings().one()


async def _controls(connection, *, lock: bool = False):
    query = select(trading_controls).where(trading_controls.c.id == 1)
    return (await connection.execute(query.with_for_update() if lock else query)).mappings().one()


def _risk_model(row) -> LiveRiskStatus:
    return LiveRiskStatus(
        live_enabled=row["live_enabled"],
        max_order_notional_usdt=_text(row["max_order_notional_usdt"]),
        max_position_notional_usdt=_text(row["max_position_notional_usdt"]),
        max_total_exposure_usdt=_text(row["max_total_exposure_usdt"]),
        max_open_orders=row["max_open_orders"],
        daily_loss_limit_usdt=_text(row["daily_loss_limit_usdt"]),
        halted=row["halted"], halted_at=row["halted_at"], halt_reason=row["halt_reason"],
    )


def _controls_model(row) -> TradingControls:
    return TradingControls(
        global_halt=row["global_halt"], exchange_halt=row["exchange_halt"],
        reason=row["reason"], set_by=row["set_by"], set_at=row["set_at"],
    )


def _order_model(row) -> LiveOrder:
    data = dict(row)
    data.pop("username", None)
    for field in ("quantity", "limit_price", "filled_quantity", "quote_quantity"):
        if data[field] is not None:
            data[field] = _text(data[field])
    return LiveOrder.model_validate(data)


async def _open_breaks(connection) -> int:
    return await connection.scalar(
        select(func.count()).select_from(reconciliation_breaks).where(reconciliation_breaks.c.resolved_at.is_(None))
    )


async def get_status(engine, username: str) -> LiveStatus:
    async with engine.begin() as connection:
        controls = await _controls(connection)
        own = (await connection.execute(
            select(exchange_credentials.c.key_hint).where(
                exchange_credentials.c.username == username, exchange_credentials.c.sandbox == exchange.sandbox(),
            )
        )).scalar()
        source = "user" if own is not None else "shared" if exchange.credentials() is not None else None
        return LiveStatus(
            mode=exchange.mode(), sandbox=exchange.sandbox(), credentials_configured=source is not None,
            credentials_source=source, credentials_key_hint=own,
            credentials_storage=credentials.master_key() is not None,
            controls=_controls_model(controls), risk=_risk_model(await _settings(connection, username)),
            open_breaks=await _open_breaks(connection), reconciled_at=controls["reconciled_at"],
        )


async def _confirm_password(connection, redis, username: str, password) -> None:
    await admit(redis, username, scope="confirm", limit=CONFIRM_LIMIT, window=CONFIRM_WINDOW_SECONDS)
    encoded = await connection.scalar(select(admins.c.password_hash).where(admins.c.username == username))
    if password is None or encoded is None or not await run_in_threadpool(
        auth.verify_password, password.get_secret_value(), encoded,
    ):
        raise HTTPException(403, detail="password_confirmation_required")


async def _bound(connection, username: str, adapter) -> bool:
    """Whether `adapter` is still the account `username` trades through. Call it under the user's settings lock."""
    stored = await connection.scalar(select(exchange_credentials.c.updated_at).where(
        exchange_credentials.c.username == username, exchange_credentials.c.sandbox == exchange.sandbox(),
    ))
    if adapter.owner is None:
        return stored is None
    return adapter.owner == username and stored == adapter.generation


async def _switch_account(connection, username: str) -> None:
    """Orders, bot positions and the day baseline belong to one exchange account; it changes only while flat.

    The caller holds the user's settings lock.
    """
    if await connection.scalar(select(func.count()).select_from(live_orders).where(
        live_orders.c.username == username, live_orders.c.status.in_((*ACTIVE, "unknown")),
    )):
        raise HTTPException(409, detail="open_orders_exist")
    # A bot order that reached the exchange but is not yet booked into the bot's position. Checked before the
    # positions, so a booking committed in between shows up in one of the two reads.
    if await connection.scalar(select(func.count()).select_from(
        paper_bot_intents.join(live_orders, live_orders.c.id == paper_bot_intents.c.id)
    ).where(live_orders.c.username == username, paper_bot_intents.c.status == "pending")):
        raise HTTPException(409, detail="exchange_bots_active")
    # A bot's position was bought in the old account; its next sell would come out of the new one.
    if await connection.scalar(select(func.count()).select_from(paper_bots).where(
        paper_bots.c.username == username, paper_bots.c.venue != "paper",
        (paper_bots.c.status == "running") | (paper_bots.c.position_qty > 0) | (
            (paper_bots.c.venue == "exchange") & (paper_bots.c.strategy == "rotation")
            & (paper_bots.c.state["positions"] != {})
        ),
    )):
        raise HTTPException(409, detail="exchange_bots_active")
    # Today's loss limit is measured against the old account; the next reconciliation takes a new baseline.
    await connection.execute(delete(live_equity_snapshots).where(
        live_equity_snapshots.c.username == username, live_equity_snapshots.c.day == _now().date(),
        live_equity_snapshots.c.sandbox == exchange.sandbox(),
    ))


async def set_credentials(engine, redis, client, username: str, body: LiveCredentialsUpdate) -> LiveStatus:
    """Store the user's own sandbox API key, after the sandbox itself accepted it."""
    if exchange.mode() == "paper":
        raise HTTPException(409, detail="exchange_mode_paper")
    key = credentials.master_key()
    if key is None:
        raise HTTPException(503, detail="credentials_storage_disabled")
    async with engine.begin() as connection:
        await _confirm_password(connection, redis, username, body.password)
    api_key, api_secret = body.api_key.get_secret_value(), body.api_secret.get_secret_value()
    try:
        account_id = await exchange.BinanceSpotAdapter(client, api_key, api_secret, exchange.sandbox_url()).account_id()
    except ExchangeError:
        raise HTTPException(422, detail="credentials_rejected") from None
    except ExchangeUnavailable:
        raise HTTPException(503, detail="exchange_unavailable") from None
    sandbox = exchange.sandbox()
    values = {
        "sandbox": sandbox, "key_hint": api_key[-4:], "failures": 0, "updated_at": _now(), "account_id": account_id,
        "api_key": credentials.encrypt(key, api_key, username, sandbox, "api_key"),
        "api_secret": credentials.encrypt(key, api_secret, username, sandbox, "api_secret"),
    }
    async with engine.begin() as connection:
        await _settings(connection, username, lock=True)
        current = (await connection.execute(
            select(exchange_credentials.c.sandbox, exchange_credentials.c.account_id, exchange_credentials.c.key_hint)
            .where(exchange_credentials.c.username == username)
        )).mappings().first()
        # Another key for the account already in use moves nothing, so it is accepted with orders open:
        # it is how a revoked or unreadable key is replaced.
        account_changed = current is None or account_id is None or (
            current["sandbox"], current["account_id"],
        ) != (sandbox, account_id)
        if account_changed:
            await _switch_account(connection, username)
        await connection.execute(
            pg_insert(exchange_credentials).values(username=username, **values)
            .on_conflict_do_update(index_elements=["username"], set_=values)
        )
        await _audit(
            connection, username, "credentials.update",
            operator_reason="operator exchange credential update",
            before={
                "configured": current is not None,
                "sandbox": current["sandbox"] if current is not None else None,
                "key_hint": current["key_hint"] if current is not None else None,
            },
            after={"configured": True, "sandbox": sandbox, "key_hint": api_key[-4:]},
            account_changed=account_changed,
            adapter_binding_invalidated=True,
            evidence_window="split_or_invalidate_per_ADR039",
        )
    return await get_status(engine, username)


async def delete_credentials(engine, username: str) -> LiveStatus:
    """Forget the user's stored key; the user is back on the shared account, if there is one."""
    async with engine.begin() as connection:
        await _settings(connection, username, lock=True)
        await _switch_account(connection, username)
        current = (await connection.execute(
            select(exchange_credentials.c.sandbox, exchange_credentials.c.key_hint)
            .where(exchange_credentials.c.username == username)
        )).mappings().first()
        removed = await connection.execute(
            delete(exchange_credentials).where(exchange_credentials.c.username == username)
        )
        if removed.rowcount:
            await _audit(
                connection, username, "credentials.delete",
                operator_reason="operator exchange credential delete",
                before={
                    "configured": True,
                    "sandbox": current["sandbox"] if current is not None else None,
                    "key_hint": current["key_hint"] if current is not None else None,
                },
                after={"configured": False, "sandbox": None, "key_hint": None},
                adapter_binding_invalidated=True,
                evidence_window="split_or_invalidate_per_ADR039",
            )
    return await get_status(engine, username)


async def get_risk(engine, username: str) -> LiveRiskStatus:
    async with engine.begin() as connection:
        return _risk_model(await _settings(connection, username))


async def update_risk(engine, redis, username: str, body: LiveRiskSettingsUpdate) -> LiveRiskStatus:
    async with engine.begin() as connection:
        current = await _settings(connection, username, lock=True)
        limits_increased = (
            any(Decimal(getattr(body, name)) > Decimal(current[name]) for name in (
                "max_order_notional_usdt", "max_position_notional_usdt",
                "max_total_exposure_usdt", "daily_loss_limit_usdt",
            ))
            or body.max_open_orders > current["max_open_orders"]
        )
        if (body.live_enabled and not current["live_enabled"]) or limits_increased:
            await _confirm_password(connection, redis, username, body.password)
        values = body.model_dump(exclude={"password"})
        simple_values = {
            "live_enabled": values.pop("live_enabled"),
            "max_open_orders": values.pop("max_open_orders"),
        }
        decimal_values = {name: Decimal(value) for name, value in values.items()}
        before_simple = {field: current[field] for field in simple_values}
        before_decimal = {field: Decimal(current[field]) for field in decimal_values}
        after_values = {**simple_values, **decimal_values}
        before_values = {**before_simple, **before_decimal}
        ordered_fields = (
            "live_enabled", "max_order_notional_usdt", "max_position_notional_usdt",
            "max_total_exposure_usdt", "max_open_orders", "daily_loss_limit_usdt",
        )
        changed = [field for field in ordered_fields if after_values[field] != before_values[field]]
        if changed:
            await connection.execute(
                update(live_risk_settings).where(live_risk_settings.c.username == username).values(
                    **{field: after_values[field] for field in changed},
                    updated_at=_now(),
                )
            )
            before = {}
            after = {}
            for field in changed:
                if field in simple_values:
                    before[field] = before_simple[field]
                    after[field] = simple_values[field]
                else:
                    before[field] = _text(before_decimal[field])
                    after[field] = _text(decimal_values[field])
            await _audit(
                connection, username, "risk.update",
                operator_reason="operator live risk settings update",
                before=before,
                after=after,
                evidence_window="split_or_invalidate_per_ADR039",
            )
        return _risk_model(await _settings(connection, username))


async def _prices(connection, assets, *, now: datetime | None = None) -> dict[str, Decimal]:
    prices = {}
    freshest = now - BASELINE_PRICE_MAX_AGE if now is not None else None
    for asset in assets:
        row = await trading._latest_candle(connection, asset + QUOTE_ASSET)
        if row is not None and row.close > 0 and (freshest is None or row.open_ts >= freshest):
            prices[asset] = Decimal(row.close)
    return prices


async def _holdings(connection, balances, *, now: datetime | None = None) -> tuple[
    dict[str, Decimal], Decimal, tuple[str, ...]
]:
    """USDT value per tracked symbol, total equity and positive holdings without a usable mark."""
    tracked = {base_asset(symbol) for symbol in SYMBOLS}
    held = {
        asset: amount for asset, row in balances.items()
        if asset in tracked and (amount := row["free"] + row["locked"]) > 0
    }
    prices = await _prices(connection, held, now=now)
    with localcontext(ACCOUNTING):
        values = {asset + QUOTE_ASSET: held[asset] * prices[asset] for asset in held if asset in prices}
        quote = balances.get(QUOTE_ASSET, {"free": Decimal("0"), "locked": Decimal("0")})
        equity = quote["free"] + quote["locked"] + sum(values.values(), Decimal("0"))
    missing = tuple(sorted(asset for asset in held if asset not in prices))
    return values, equity, missing


async def _day_start_equity(connection, username: str, equity: Decimal, now: datetime) -> Decimal:
    await connection.execute(
        pg_insert(live_equity_snapshots).values(
            username=username, day=now.date(), sandbox=exchange.sandbox(), equity_usdt=equity,
        ).on_conflict_do_nothing()
    )
    return Decimal(await connection.scalar(
        select(live_equity_snapshots.c.equity_usdt).where(
            live_equity_snapshots.c.username == username, live_equity_snapshots.c.day == now.date(),
            live_equity_snapshots.c.sandbox == exchange.sandbox(),
        )
    ))


def pretrade_violation(
    *, controls, settings, symbol: str, side: str, limit_price: Decimal | None, protect_price: Decimal,
    quantity: Decimal,
    reference_price: Decimal, free_base: Decimal, free_quote: Decimal, holdings: dict[str, Decimal],
    open_buys: dict[str, Decimal], open_orders: int, day_start_equity: Decimal, equity: Decimal,
    missing_price_assets: tuple[str, ...] = (), series_status: str | None = None,
    own_account: bool = False, reduce_only: bool = False,
) -> str | None:
    """The one gate every exchange order passes before it is recorded or sent."""
    if controls["global_halt"]:
        return "global_halt"
    # `exchange_halt` is tripped by the shared key failing; a user's own key has its own failure halt.
    if controls["exchange_halt"] and not own_account:
        return "exchange_halt"
    if controls["sandbox"] != exchange.sandbox():
        return "sandbox_switch_pending"
    if not settings["live_enabled"]:
        return "live_disabled"
    if settings["halted"]:
        return "risk_halted"
    if symbol not in SYMBOLS:
        return "symbol_not_allowed"
    if series_status == "gap":
        return "stream_gap"
    if open_orders >= settings["max_open_orders"]:
        return "risk_open_orders"
    with localcontext(ACCOUNTING):
        if limit_price is not None:
            deviation = abs(limit_price - reference_price) / reference_price * Decimal("100")
            if deviation > MAX_PRICE_DEVIATION_PCT:
                return "risk_price_band"
        # A sell limit is only a floor, so a sell is valued at no less than the reference price.
        notional = quantity * (protect_price if side == "BUY" else max(protect_price, reference_price))
        if not reduce_only and notional > Decimal(settings["max_order_notional_usdt"]):
            return "risk_order_notional"
        if side == "SELL":
            return "insufficient_balance" if free_base < quantity else None
        # Buys increase exposure, so every positive tracked holding must have a fresh mark before
        # position, total-exposure and daily-loss limits can be trusted. Sells return above because
        # reducing spot inventory must remain possible during incomplete market data.
        if missing_price_assets:
            return "price_unavailable"
        if free_quote < notional:
            return "insufficient_balance"
        if day_start_equity - equity >= Decimal(settings["daily_loss_limit_usdt"]):
            return "risk_daily_loss"
        position = holdings.get(symbol, Decimal("0")) + open_buys.get(symbol, Decimal("0")) + notional
        if position > Decimal(settings["max_position_notional_usdt"]):
            return "risk_position_limit"
        exposure = sum(holdings.values(), Decimal("0")) + sum(open_buys.values(), Decimal("0")) + notional
        if exposure > Decimal(settings["max_total_exposure_usdt"]):
            return "risk_total_exposure"
    return None


async def _adapter_failed(engine, adapter) -> None:
    async with engine.begin() as connection:
        if adapter.owner is not None:
            # A user's own key failing stops that user only; everyone else trades through other accounts.
            failures = await connection.scalar(
                update(exchange_credentials).where(exchange_credentials.c.username == adapter.owner)
                .values(failures=exchange_credentials.c.failures + 1).returning(exchange_credentials.c.failures)
            )
            if failures is not None and failures >= MAX_ADAPTER_FAILURES:
                await _set_user_halt(connection, adapter.owner, "adapter_failures")
            return
        failures = await connection.scalar(
            update(trading_controls).where(trading_controls.c.id == 1).values(
                adapter_failures=trading_controls.c.adapter_failures + 1,
            ).returning(trading_controls.c.adapter_failures)
        )
        if failures >= MAX_ADAPTER_FAILURES:
            # An unreachable exchange stops exchange orders only; paper orders do not depend on it.
            tripped = await connection.execute(
                update(trading_controls)
                .where(trading_controls.c.id == 1, trading_controls.c.exchange_halt.is_(False))
                .values(exchange_halt=True)
            )
            if tripped.rowcount:
                await _audit(connection, "system", "controls.exchange_halt", reason="adapter_failures")


async def _adapter_ok(connection, adapter) -> None:
    if adapter.owner is not None:
        await connection.execute(
            update(exchange_credentials)
            .where(exchange_credentials.c.username == adapter.owner, exchange_credentials.c.failures > 0)
            .values(failures=0)
        )
        return
    await connection.execute(
        update(trading_controls).where(trading_controls.c.id == 1, trading_controls.c.adapter_failures > 0)
        .values(adapter_failures=0)
    )


async def _apply_exchange_order(connection, order_id: UUID, remote: dict) -> None:
    await connection.execute(
        # A finished order is final, so a snapshot read before a cancel cannot reopen it.
        # Fills only grow, so an update that arrives late (stream and REST race) cannot take any back.
        update(live_orders).where(
            live_orders.c.id == order_id, live_orders.c.status.in_(ACTIVE),
            live_orders.c.filled_quantity <= Decimal(remote["executedQty"]),
        ).values(
            exchange_order_id=remote["orderId"], status=EXCHANGE_STATUS.get(remote["status"], "unknown"),
            filled_quantity=Decimal(remote["executedQty"]),
            quote_quantity=Decimal(remote.get("cummulativeQuoteQty", "0")), updated_at=_now(),
        )
    )


async def _sync_fills(engine, adapter, order) -> None:
    trades = await adapter.my_trades(order["symbol"], order["exchange_order_id"])
    if not trades:
        return
    async with engine.begin() as connection:
        await connection.execute(pg_insert(live_fills).values([{
            "symbol": order["symbol"], "trade_id": trade["id"], "order_id": order["id"],
            "price": Decimal(trade["price"]), "quantity": Decimal(trade["qty"]),
            "fee": Decimal(trade["commission"]), "fee_asset": trade["commissionAsset"],
            "liquidity": "maker" if trade.get("isMaker") else "taker",
            "traded_at": datetime.fromtimestamp(trade["time"] / 1000, timezone.utc),
        } for trade in trades]).on_conflict_do_nothing())


async def _order(engine, order_id: UUID):
    async with engine.connect() as connection:
        return (await connection.execute(select(live_orders).where(live_orders.c.id == order_id))).mappings().one()


async def _live_bot_capital(connection, username: str) -> Decimal:
    """USDT the user's real-money bots have put into open positions and entries not yet booked."""
    # An entry that reached the exchange counts in full until its fill is booked into the bot. Read before the
    # positions, so a booking committed in between is counted twice rather than not at all.
    unbooked = await connection.scalar(select(func.count()).select_from(
        paper_bot_intents.join(live_orders, live_orders.c.id == paper_bot_intents.c.id)
        .join(paper_bots, paper_bots.c.id == paper_bot_intents.c.bot_id)
    ).where(
        live_orders.c.username == username, live_orders.c.side == "BUY",
        paper_bot_intents.c.status == "pending", paper_bots.c.venue == "live",
    ))
    held = (await connection.execute(select(paper_bots.c.position_qty, paper_bots.c.state).where(
        paper_bots.c.username == username, paper_bots.c.venue == "live", paper_bots.c.position_qty > 0,
    ))).all()
    return sum(
        # A position with no recorded entry price counts as a whole entry.
        (
            Decimal(quantity) * Decimal(state["entry_price"]) if state.get("entry_price")
            else LIVE_BOT_ENTRY_NOTIONAL_USDT
            for quantity, state in held
        ), Decimal("0"),
    ) + unbooked * LIVE_BOT_ENTRY_NOTIONAL_USDT


def _existing_order_result(existing, username: str, body: LiveOrderRequest) -> LiveOrder | None:
    if existing is None:
        return None
    if (
        existing["username"] != username
        or existing["symbol"] != body.symbol
        or existing["side"] != body.side
        or existing["type"] != body.type
        or Decimal(existing["quantity"]) != Decimal(body.quantity)
        or (
            None if existing["limit_price"] is None else Decimal(existing["limit_price"])
        ) != (None if body.limit_price is None else Decimal(body.limit_price))
    ):
        raise HTTPException(409, detail="idempotency_key_reused")
    if existing["status"] == "pending_submit":
        raise HTTPException(503, detail="exchange_unavailable")
    return _order_model(existing)


async def place_order(
    engine, adapter, username: str, body: LiveOrderRequest, *,
    order_id: UUID | None = None, bot_id: UUID | None = None,
) -> LiveOrder:
    """Place one exchange order. A caller-chosen `order_id` makes a retry return the first attempt."""
    adapter = require_adapter(adapter)
    if order_id is not None:
        async with engine.connect() as connection:
            existing = (await connection.execute(
                select(live_orders).where(live_orders.c.id == order_id)
            )).mappings().first()
        existing_result = _existing_order_result(existing, username, body)
        if existing_result is not None:
            return existing_result
    quantity = Decimal(body.quantity)
    limit_price = Decimal(body.limit_price) if body.limit_price is not None else None
    # Open buys as they stood before the balances were read: a fill the user-data stream mirrors in between
    # is in neither the balances nor a later read of the orders, and must still count as exposure.
    async with engine.connect() as connection:
        before = dict((await connection.execute(
            select(live_orders.c.id, live_orders.c.filled_quantity).where(
                live_orders.c.username == username, live_orders.c.status.in_(ACTIVE), live_orders.c.side == "BUY",
            )
        )).all())
    try:
        filters = await adapter.filters(body.symbol)
        balances = await adapter.balances()
    except ExchangeUnavailable:
        await _adapter_failed(engine, adapter)
        raise HTTPException(503, detail="exchange_unavailable") from None
    except ExchangeError as error:
        raise HTTPException(502, detail=f"exchange_error_{error.code}") from None
    now, order_id = _now(), order_id or uuid4()
    client_order_id = "qt-" + order_id.hex
    base = base_asset(body.symbol)
    zero = {"free": Decimal("0"), "locked": Decimal("0")}
    duplicate_order = None
    async with engine.begin() as connection:
        settings = await _settings(connection, username, lock=True)
        controls = await _controls(connection)
        reference = await trading._required_price(connection, body.symbol, now)
        holdings, equity, missing_prices = await _holdings(connection, balances, now=now)
        rows = (await connection.execute(
            select(live_orders).where(
                live_orders.c.username == username,
                live_orders.c.status.in_(ACTIVE) | live_orders.c.id.in_(list(before)),
            )
        )).mappings().all()
        bot = None
        if bot_id is not None:
            bot = (await connection.execute(
                select(paper_bots.c.venue, paper_bots.c.strategy, paper_bots.c.position_qty, paper_bots.c.state).where(
                    paper_bots.c.id == bot_id, paper_bots.c.username == username,
                )
            )).mappings().first()
        reduce_only = False
        if bot is not None and bot["venue"] in ("exchange", "live") and body.side == "SELL":
            position = bot["position_qty"]
            if bot["venue"] == "exchange" and bot["strategy"] == "rotation":
                position = bot["state"].get("positions", {}).get(body.symbol, "0")
            reduce_only = quantity <= Decimal(position)
        active = [row for row in rows if row["status"] in ACTIVE]
        mark_assets = {
            base_asset(row["symbol"]) for row in rows if row["side"] == "BUY" and row["limit_price"] is None
        }
        marks = await _prices(connection, mark_assets, now=now)
        missing_prices = tuple(sorted(set(missing_prices).union(
            asset for asset in mark_assets if asset not in marks
        )))
        open_buys: dict[str, Decimal] = {}
        with localcontext(ACCOUNTING):
            # A MARKET order is sent as LIMIT IOC at the edge of the price band, so its cost is bounded.
            band = Decimal("1") + (MAX_PRICE_DEVIATION_PCT if body.side == "BUY" else -MAX_PRICE_DEVIATION_PCT) / 100
            protect = limit_price or filters.round_price(reference * band, up=body.side == "SELL")
            for row in rows:
                if row["side"] == "BUY":
                    filled = min(Decimal(row["filled_quantity"]), before.get(row["id"], row["filled_quantity"]))
                    remaining = Decimal(row["quantity"]) - filled
                    price = row["limit_price"]
                    if price is None:
                        price = marks.get(base_asset(row["symbol"]), reference) * (1 + MAX_PRICE_DEVIATION_PCT / 100)
                    open_buys[row["symbol"]] = open_buys.get(row["symbol"], Decimal("0")) + remaining * Decimal(price)
            # Real money: manual orders use a fixed ceiling; bot entries use their own per-entry and total caps.
            live_violation = None
            if exchange.mode() == "live":
                worst = quantity * max(protect, reference)
                if bot_id is None:
                    if worst > LIVE_MAX_ORDER_NOTIONAL_USDT:
                        live_violation = "live_order_cap"
                elif bot is None or bot["venue"] != "live":
                    live_violation = "live_bots_disabled"
                elif body.side == "BUY":
                    # A sale only lowers the money at risk, so the ceilings apply to entries.
                    if worst > LIVE_BOT_ENTRY_NOTIONAL_USDT:
                        live_violation = "live_order_cap"
                    elif await _live_bot_capital(connection, username) + worst > LIVE_BOT_CAPITAL_USDT:
                        live_violation = "live_bot_capital"
        # The key may have been saved or removed since the caller resolved `adapter`; the lock above orders the two.
        violation = (
            None if await _bound(connection, username, adapter) else "credentials_changed"
        ) or live_violation or pretrade_violation(
            own_account=adapter.owner is not None,
            controls=controls, settings=settings, symbol=body.symbol, side=body.side,
            limit_price=limit_price, protect_price=protect, quantity=quantity, reference_price=reference,
            free_base=balances.get(base, zero)["free"], free_quote=balances.get(QUOTE_ASSET, zero)["free"],
            holdings=holdings, open_buys=open_buys, open_orders=len(active),
            reduce_only=reduce_only,
            day_start_equity=(
                equity if missing_prices else await _day_start_equity(connection, username, equity, now)
            ),
            equity=equity, missing_price_assets=missing_prices,
            series_status=await connection.scalar(select(market_series_state.c.status).where(
                market_series_state.c.exchange == EXCHANGE, market_series_state.c.market == MARKET,
                market_series_state.c.symbol == body.symbol, market_series_state.c.timeframe == "1m",
            )),
        ) or filters.violation(quantity, protect, limit=True)
        if violation is None:
            inserted = await connection.execute(
                pg_insert(live_orders).values(
                    id=order_id, username=username, mode=exchange.mode(), client_order_id=client_order_id,
                    symbol=body.symbol, side=body.side, type=body.type, quantity=quantity,
                    limit_price=limit_price, status="pending_submit", bot_id=bot_id,
                    created_at=now, updated_at=now,
                ).on_conflict_do_nothing(index_elements=[live_orders.c.id])
            )
            if inserted.rowcount == 0:
                existing = (await connection.execute(
                    select(live_orders).where(live_orders.c.id == order_id).with_for_update()
                )).mappings().first()
                if existing is None:
                    raise HTTPException(503, detail="exchange_unavailable")
                duplicate_order = _existing_order_result(existing, username, body)
        if duplicate_order is None:
            audit_detail = body.model_dump(exclude={"client_request_id"})
            if violation == "price_unavailable":
                audit_detail["missing_price_assets"] = list(missing_prices)
            intervention = {}
            if violation is None and bot_id is None:
                intervention = {
                    "operator_reason": "operator manual live order submit",
                    "evidence_window": "split_or_invalidate_per_ADR039",
                }
            await _audit(
                connection, username, "order.submit" if violation is None else "order.blocked",
                client_order_id=client_order_id, reason=violation,
                initiator="bot" if bot_id is not None else "manual",
                **intervention,
                **audit_detail,
            )
    if duplicate_order is not None:
        return duplicate_order
    if violation is not None:
        raise HTTPException(409, detail=violation)
    try:
        remote = await adapter.place_order(
            symbol=body.symbol, side=body.side, quantity=quantity, price=protect,
            time_in_force="GTC" if body.type == "LIMIT" else "IOC", client_order_id=client_order_id,
        )
    except ExchangeError as error:
        async with engine.begin() as connection:
            await connection.execute(update(live_orders).where(live_orders.c.id == order_id).values(
                status="rejected", reject_reason=f"exchange_{error.code}", updated_at=_now(),
            ))
            await _audit(connection, username, "order.rejected", client_order_id=client_order_id, code=error.code)
        raise HTTPException(409, detail="exchange_rejected") from None
    except ExchangeUnavailable:
        # Outcome unknown: the row stays `pending_submit` and reconciliation looks it up by client order ID.
        await _adapter_failed(engine, adapter)
        return _order_model(await _order(engine, order_id))
    async with engine.begin() as connection:
        await _adapter_ok(connection, adapter)
        await _apply_exchange_order(connection, order_id, remote)
    async with engine.begin() as connection:
        settings = await _settings(connection, username, lock=True)
        controls = await _controls(connection)
        order = (await connection.execute(
            select(live_orders).where(live_orders.c.id == order_id)
        )).mappings().one()
        cancel = order["status"] in ACTIVE and (
            settings["halted"] or controls["global_halt"]
            or (controls["exchange_halt"] and adapter.owner is None)
        )
    if cancel:
        await _cancel_at_exchange(engine, adapter, order)
        order = await _order(engine, order_id)
    if order["filled_quantity"] > 0:
        try:
            await _sync_fills(engine, adapter, order)
        except (ExchangeError, ExchangeUnavailable):
            logger.warning("Fill sync deferred to reconciliation")
    return _order_model(order)


async def _cancel_at_exchange(engine, adapter, order) -> str:
    """Cancel one mirrored order; report a real cancel, prior settlement or an unknown outcome."""
    async with engine.connect() as connection:
        # The adapter addresses another account than the one this order rests in.
        if (await _controls(connection))["sandbox"] != exchange.sandbox():
            return "unavailable"
    effective = False
    try:
        try:
            remote = await adapter.cancel_order(order["symbol"], order["client_order_id"])
            effective = remote is not None and remote.get("status") == "CANCELED"
        except ExchangeError as error:
            if error.code != exchange.UNKNOWN_ORDER:
                raise
            remote = await adapter.get_order(order["symbol"], order["client_order_id"])
    except (ExchangeError, ExchangeUnavailable):
        return "unavailable"
    if remote is None and (
        order["status"] != "pending_submit" or _now() - order["created_at"] < SUBMIT_GRACE
    ):
        return "unavailable"
    async with engine.begin() as connection:
        if remote is None:
            await connection.execute(update(live_orders).where(live_orders.c.id == order["id"]).values(
                status="rejected", reject_reason="not_submitted", updated_at=_now(),
            ))
        else:
            await _apply_exchange_order(connection, order["id"], remote)
        if effective:
            await _audit(connection, order["username"], "order.cancel", client_order_id=order["client_order_id"])
    if remote is not None and Decimal(remote["executedQty"]) > 0:
        try:
            await _sync_fills(engine, adapter, await _order(engine, order["id"]))
        except (ExchangeError, ExchangeUnavailable):
            logger.warning("Fill sync deferred to reconciliation")
    if effective:
        return "cancelled"
    if remote is not None and EXCHANGE_STATUS.get(remote.get("status"), "unknown") in (*ACTIVE, "unknown"):
        return "unavailable"
    return "settled"


async def cancel_order(engine, adapter, username: str, order_id: UUID) -> LiveOrder:
    adapter = require_adapter(adapter)
    async with engine.connect() as connection:
        order = (await connection.execute(
            select(live_orders).where(live_orders.c.id == order_id, live_orders.c.username == username)
        )).mappings().first()
    if order is None:
        raise HTTPException(404, detail="Order not found")
    if order["status"] not in ACTIVE:
        raise HTTPException(409, detail="order_not_open")
    async with engine.connect() as connection:
        if (await _controls(connection))["sandbox"] != exchange.sandbox():
            raise HTTPException(409, detail="sandbox_switch_pending")
    if await _cancel_at_exchange(engine, adapter, order) == "unavailable":
        raise HTTPException(503, detail="exchange_unavailable")
    return _order_model(await _order(engine, order_id))


async def list_orders(engine, username: str, *, limit: int = 50) -> LiveOrderList:
    async with engine.connect() as connection:
        rows = (await connection.execute(
            select(live_orders).where(live_orders.c.username == username)
            # Open orders first, so one is never pushed out of the page by newer closed ones.
            .order_by(live_orders.c.status.in_(ACTIVE).desc(), live_orders.c.created_at.desc(), live_orders.c.id)
            .limit(limit)
        )).mappings().all()
    return LiveOrderList(orders=[_order_model(row) for row in rows])


async def sandbox_activity(engine, username: str, symbol: str) -> LiveActivity:
    if exchange.mode() != "testnet":
        return LiveActivity(orders=[], fills=[])
    owner = (live_orders.c.username == username, live_orders.c.symbol == symbol, live_orders.c.mode == "testnet")
    async with engine.connect() as connection:
        if (await _controls(connection))["sandbox"] != exchange.sandbox():
            return LiveActivity(orders=[], fills=[])
        # The legacy mirror stores the mode but not the individual sandbox.
        # Only include orders created during the current binding.
        bound_at = await connection.scalar(select(audit_log.c.created_at).where(
            audit_log.c.action == "controls.sandbox",
        ).order_by(audit_log.c.id.desc()).limit(1))
        if bound_at is not None:
            owner += (live_orders.c.created_at >= bound_at,)
        active = live_orders.c.status.in_(ACTIVE)
        selected = select(live_orders).where(*owner).order_by(live_orders.c.created_at.desc(), live_orders.c.id)
        open_orders = (await connection.execute(selected.where(active))).mappings().all()
        history = (await connection.execute(selected.where(~active).limit(50))).mappings().all()
        rows = (await connection.execute(
            select(live_fills, live_orders.c.side).join(live_orders, live_fills.c.order_id == live_orders.c.id)
            .where(*owner).order_by(live_fills.c.traded_at.desc(), live_fills.c.trade_id.desc()).limit(50)
        )).mappings().all()
    return LiveActivity(
        orders=[_order_model(row) for row in (*open_orders, *history)],
        fills=[LiveFill(trade_id=row["trade_id"], order_id=row["order_id"], symbol=row["symbol"], side=row["side"],
                        price=_text(row["price"]), quantity=_text(row["quantity"]), fee=_text(row["fee"]),
                        fee_asset=row["fee_asset"], filled_at=row["traded_at"]) for row in rows],
    )


async def get_account(engine, adapter) -> LiveAccount:
    adapter = require_adapter(adapter)
    try:
        balances = await adapter.balances()
    except (ExchangeError, ExchangeUnavailable):
        raise HTTPException(503, detail="exchange_unavailable") from None
    async with engine.connect() as connection:
        _, equity, _missing = await _holdings(connection, balances)
    return LiveAccount(
        mode=exchange.mode(), equity_usdt=_text(equity),
        balances=[
            PaperBalance(asset=asset, free=_text(row["free"]), locked=_text(row["locked"]))
            for asset, row in sorted(balances.items())
        ],
    )


async def _cancel_all(engine, source, username: str | None) -> tuple[int, int]:
    async with engine.connect() as connection:
        query = select(live_orders).where(live_orders.c.status.in_(ACTIVE))
        if username is not None:
            query = query.where(live_orders.c.username == username)
        orders = (await connection.execute(query.order_by(live_orders.c.created_at))).mappings().all()
    cancelled = failed = 0
    for order in orders:
        adapter = await _for_user(source, order["username"])
        if adapter is None:
            failed += 1
            continue
        outcome = await _cancel_at_exchange(engine, adapter, order)
        cancelled += outcome == "cancelled"
        failed += outcome == "unavailable"
    return cancelled, failed


async def _set_user_halt(connection, username: str, reason: str) -> None:
    await _settings(connection, username)
    now = _now()
    result = await connection.execute(
        update(live_risk_settings).where(
            live_risk_settings.c.username == username, live_risk_settings.c.halted.is_(False),
        ).values(halted=True, halted_at=now, halt_reason=reason, updated_at=now)
    )
    if result.rowcount:
        await _audit(connection, username, "risk.halt", reason=reason)


async def _set_global_halt(connection, username: str, reason: str) -> None:
    result = await connection.execute(
        update(trading_controls).where(trading_controls.c.id == 1, trading_controls.c.global_halt.is_(False))
        .values(global_halt=True, reason=reason, set_by=username, set_at=_now())
    )
    if result.rowcount:
        await _audit(connection, username, "controls.global_halt", reason=reason)


async def halt_user(engine, adapter, username: str, reason: str = "manual") -> LiveHaltStatus:
    """Per-user kill switch: block new orders first, then cancel what is open at the exchange."""
    async with engine.begin() as connection:
        await _set_user_halt(connection, username, reason)
    cancelled, failed = await _cancel_all(engine, adapter, username)
    return LiveHaltStatus(
        **(await get_risk(engine, username)).model_dump(), cancelled_orders=cancelled, failed_cancels=failed,
    )


async def resume_user(engine, redis, username: str, password) -> LiveRiskStatus:
    async with engine.begin() as connection:
        await _confirm_password(connection, redis, username, password)
        await _controls(connection, lock=True)
        settings_row = await _settings(connection, username, lock=True)
        credential_failures = await connection.scalar(
            select(exchange_credentials.c.failures)
            .where(exchange_credentials.c.username == username)
            .with_for_update()
        )
        # A break commits its halt under the same row lock. Check only after that lock so a
        # concurrently committed break cannot be missed because it was invisible before the wait.
        if await _open_breaks(connection):
            raise HTTPException(409, detail="open_reconciliation_breaks")
        effective = settings_row["halted"] or bool(credential_failures)
        if settings_row["halted"]:
            await connection.execute(
                update(live_risk_settings).where(live_risk_settings.c.username == username).values(
                    halted=False, halted_at=None, halt_reason=None, updated_at=_now(),
                )
            )
            settings_row = await _settings(connection, username)
        if credential_failures:
            await connection.execute(
                update(exchange_credentials).where(exchange_credentials.c.username == username).values(failures=0)
            )
        if effective:
            await _audit(connection, username, "risk.resume")
        return _risk_model(settings_row)


async def halt_global(engine, source, username: str, reason: str = "manual") -> GlobalHaltStatus:
    """Global kill switch: every paper and exchange order is refused until it is lifted."""
    async with engine.begin() as connection:
        await _set_global_halt(connection, username, reason)
    cancelled, failed = await _cancel_all(engine, source, None)
    async with engine.connect() as connection:
        controls = _controls_model(await _controls(connection))
    return GlobalHaltStatus(**controls.model_dump(), cancelled_orders=cancelled, failed_cancels=failed)


async def resume_global(engine, redis, username: str, password) -> TradingControls:
    async with engine.begin() as connection:
        await _confirm_password(connection, redis, username, password)
        controls = await _controls(connection, lock=True)
        # Same ordering as user resume: the break transaction commits its halt under this lock,
        # so the open-break gate is reliable only once the lock has been won.
        if await _open_breaks(connection):
            raise HTTPException(409, detail="open_reconciliation_breaks")
        effective = any((
            controls["global_halt"],
            controls["exchange_halt"],
            controls["adapter_failures"],
        ))
        if effective:
            await connection.execute(update(trading_controls).where(trading_controls.c.id == 1).values(
                global_halt=False, exchange_halt=False, reason=None, set_by=username, set_at=_now(),
                adapter_failures=0,
            ))
            await _audit(connection, username, "controls.global_resume")
        return _controls_model(await _controls(connection))


async def list_breaks(engine, *, limit: int = 50) -> ReconciliationBreakList:
    async with engine.connect() as connection:
        rows = (await connection.execute(
            select(reconciliation_breaks).order_by(
                reconciliation_breaks.c.resolved_at.is_(None).desc(), reconciliation_breaks.c.created_at.desc(),
            ).limit(limit)
        )).mappings().all()
    return ReconciliationBreakList(breaks=[ReconciliationBreak.model_validate(dict(row)) for row in rows])


async def resolve_break(engine, username: str, break_id: UUID) -> ReconciliationBreak:
    async with engine.begin() as connection:
        row = (await connection.execute(
            update(reconciliation_breaks).where(
                reconciliation_breaks.c.id == break_id, reconciliation_breaks.c.resolved_at.is_(None),
            ).values(resolved_at=_now()).returning(reconciliation_breaks)
        )).mappings().first()
        if row is None:
            raise HTTPException(404, detail="Break not found")
        await _audit(connection, username, "reconciliation.resolve", id=str(break_id), kind=row["kind"])
        return ReconciliationBreak.model_validate(dict(row))


async def _record_break(connection, username: str | None, kind: str, ref: str, **detail) -> bool:
    created = await connection.scalar(
        pg_insert(reconciliation_breaks).values(
            id=uuid4(), username=username, kind=kind, ref=ref, detail=detail,
        ).on_conflict_do_nothing().returning(reconciliation_breaks.c.id)
    )
    if created is None:
        return False
    # Hold the same rows resume locks, even when the halt update below is already a no-op.
    # Only then can a committed break never slip past resume's post-lock open-break check.
    await _controls(connection, lock=True)
    if username is not None:
        await _settings(connection, username, lock=True)
    # A known owner is halted; an order nobody here placed halts everything.
    if username is None:
        await _set_global_halt(connection, "system", f"reconciliation_{kind}"[:64])
    else:
        await _set_user_halt(connection, username, f"reconciliation_{kind}"[:64])
    return True


async def _snapshot_equity(engine, adapter, mine) -> None:
    """Fix the day-start equity of each enabled user of this account at the first reconciliation of the UTC day."""
    try:
        balances = await adapter.balances()
    except (ExchangeError, ExchangeUnavailable):
        return
    tracked = {base_asset(symbol) for symbol in SYMBOLS}
    async with engine.begin() as connection:
        # A baseline from missing or stale prices would stay wrong all day; wait for fresh ones.
        for asset, row in balances.items():
            if asset in tracked and row["free"] + row["locked"] > 0:
                candle = await trading._latest_candle(connection, asset + QUOTE_ASSET)
                if candle is None or _now() - candle.open_ts > BASELINE_PRICE_MAX_AGE:
                    return
        _, equity, _missing = await _holdings(connection, balances)
        users = (await connection.execute(
            select(live_risk_settings.c.username).where(
                live_risk_settings.c.live_enabled, mine(live_risk_settings.c.username),
            )
        )).scalars().all()
        for username in users:
            # A key saved or removed since this pass began moved the user to another account.
            await _settings(connection, username, lock=True)
            if await _bound(connection, username, adapter):
                await _day_start_equity(connection, username, equity, _now())


async def _sweep_halted(engine, source) -> None:
    """While a halt is active nothing may rest at the exchange, whatever set the halt."""
    own = set(await source.owners()) if isinstance(source, credentials.Accounts) else set()
    async with engine.connect() as connection:
        controls = await _controls(connection)
        halted = set((await connection.execute(
            select(live_risk_settings.c.username).where(live_risk_settings.c.halted)
        )).scalars().all())
        open_for = (await connection.execute(
            select(live_orders.c.username).where(live_orders.c.status.in_(ACTIVE)).distinct()
        )).scalars().all()
    for username in open_for:
        # The exchange halt concerns the shared account only.
        if controls["global_halt"] or username in halted or (controls["exchange_halt"] and username not in own):
            await _cancel_all(engine, source, username)


async def _bind_sandbox(engine) -> bool:
    """The mirror belongs to one exchange account; adopt a new sandbox only once no order is open in the old one."""
    current = exchange.sandbox()
    async with engine.begin() as connection:
        controls = (await connection.execute(
            select(trading_controls).where(trading_controls.c.id == 1).with_for_update()
        )).mappings().one()
        if controls["sandbox"] == current:
            return True
        if await connection.scalar(select(func.count()).select_from(live_orders).where(live_orders.c.status.in_(ACTIVE))):
            return False
        await connection.execute(update(trading_controls).where(trading_controls.c.id == 1).values(sandbox=current))
        if exchange.LIVE_ENVIRONMENT in (current, controls["sandbox"]):
            # Consent given for test funds is not consent for real money (or the reverse): everyone opts in again.
            await connection.execute(update(live_risk_settings).values(live_enabled=False))
        await _audit(connection, "system", "controls.sandbox", previous=controls["sandbox"], current=current)
        return True


async def reconcile(engine, source) -> int:
    """Pull exchange order and trade state into the mirror, one exchange account at a time."""
    if source is None or not await _bind_sandbox(engine):
        return 0
    if isinstance(source, credentials.Accounts):
        owners = await source.owners()
        accounts = [(source.shared, tuple(owners))] + [(adapter, ()) for adapter in owners.values()]
    else:
        accounts = [(source, ())]
    breaks = 0
    attempted, complete = False, True
    for adapter, others in accounts:
        if adapter is None:
            # A stored key that cannot be decrypted is an account whose orders cannot be reconciled.
            attempted, complete = True, False
            continue
        account_breaks, account_complete = await _reconcile_account(engine, adapter, others)
        breaks += account_breaks
        attempted = True
        complete = complete and account_complete
    if attempted and complete:
        async with engine.begin() as connection:
            await connection.execute(
                update(trading_controls).where(trading_controls.c.id == 1).values(reconciled_at=_now())
            )
    await _sweep_halted(engine, source)
    return breaks


async def _reconcile_account(engine, adapter, others: tuple[str, ...]) -> tuple[int, bool]:
    """Reconcile the users of one account: the key's owner, or everyone without a stored key (`others` have one)."""
    def mine(column):
        return column == adapter.owner if adapter.owner is not None else column.not_in(others)

    async with engine.connect() as connection:
        orders = (await connection.execute(
            select(live_orders).where(live_orders.c.status.in_(ACTIVE), mine(live_orders.c.username))
            .order_by(live_orders.c.created_at)
        )).mappings().all()
    try:
        exchange_open = await adapter.open_orders()
        remotes = [await adapter.get_order(order["symbol"], order["client_order_id"]) for order in orders]
    except (ExchangeError, ExchangeUnavailable):
        await _adapter_failed(engine, adapter)
        return 0, False
    breaks = 0
    for order, remote in zip(orders, remotes):
        async with engine.begin() as connection:
            if remote is not None:
                await _apply_exchange_order(connection, order["id"], remote)
            elif order["status"] != "pending_submit":
                await connection.execute(update(live_orders).where(live_orders.c.id == order["id"]).values(
                    status="unknown", updated_at=_now(),
                ))
                breaks += await _record_break(
                    connection, order["username"], "missing_exchange_order", order["client_order_id"],
                    symbol=order["symbol"], status=order["status"],
                )
            elif _now() - order["created_at"] >= SUBMIT_GRACE:
                await connection.execute(update(live_orders).where(live_orders.c.id == order["id"]).values(
                    status="rejected", reject_reason="not_submitted", updated_at=_now(),
                ))
    # Finished orders whose stored trades do not add up yet, however they finished.
    recorded = func.coalesce(
        select(func.sum(live_fills.c.quantity)).where(live_fills.c.order_id == live_orders.c.id).scalar_subquery(), 0,
    )
    async with engine.connect() as connection:
        unsynced = (await connection.execute(
            select(live_orders).where(
                live_orders.c.status.not_in(ACTIVE), live_orders.c.exchange_order_id.is_not(None),
                live_orders.c.filled_quantity > 0, recorded != live_orders.c.filled_quantity,
                live_orders.c.updated_at > _now() - FILL_SYNC_WINDOW, mine(live_orders.c.username),
            )
        )).mappings().all()
    fill_sync_failed = False
    for current in unsynced:
        try:
            await _sync_fills(engine, adapter, current)
        except (ExchangeError, ExchangeUnavailable):
            await _adapter_failed(engine, adapter)
            fill_sync_failed = True
            break
        async with engine.begin() as connection:
            stored = await connection.scalar(
                select(func.coalesce(func.sum(live_fills.c.quantity), 0)).where(
                    live_fills.c.order_id == current["id"],
                )
            )
            # Trades can trail the order status briefly; only a lasting difference is a break.
            if Decimal(stored) != Decimal(current["filled_quantity"]) and (
                _now() - current["updated_at"] >= SUBMIT_GRACE
            ):
                breaks += await _record_break(
                    connection, current["username"], "fill_mismatch", current["client_order_id"],
                    order_filled=str(current["filled_quantity"]), trades_filled=str(stored),
                )
    async with engine.begin() as connection:
        known = set((await connection.execute(select(live_orders.c.client_order_id))).scalars().all())
        for remote in exchange_open:
            if remote.get("clientOrderId") not in known:
                # An order nobody here placed: in a user's own account it concerns that user only.
                breaks += await _record_break(
                    connection, adapter.owner, "unknown_exchange_order", str(remote["orderId"]),
                    symbol=remote.get("symbol"), side=remote.get("side"),
                )
        if not fill_sync_failed:
            await _adapter_ok(connection, adapter)
    await _snapshot_equity(engine, adapter, mine)
    return breaks, not fill_sync_failed
