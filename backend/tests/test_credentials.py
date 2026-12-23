import asyncio
import base64
import logging
from datetime import datetime, timezone
from decimal import Decimal
from os import environ
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from cryptography.exceptions import InvalidTag
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import delete, insert, select, update
from sqlalchemy.ext.asyncio import create_async_engine

from backend import auth, credentials, live, trading, user_stream
from backend.database import (
    admins, audit_log, exchange_credentials, live_equity_snapshots, live_fills, live_orders, live_risk_settings, paper_bot_intents,
    paper_bots,
    reconciliation_breaks, trading_controls,
)
from backend.schemas import LiveCredentialsUpdate, LiveOrderRequest
from backend.tests.test_live import PASSWORD, SECRET, USER, FakeBinance, Redis, _approved_research_run, settings

OTHER = "second"
OWN_KEY, OWN_SECRET = "ownkey0123456789abcd", "ownsecret0123456789"
THIRD_KEY, THIRD_SECRET = "thirdkey0123456789ab", "thirdsecret01234567"
MASTER = base64.b64encode(bytes(range(32))).decode()


def test_master_key_must_be_32_bytes(monkeypatch):
    monkeypatch.delenv("QT_CREDENTIALS_KEY", raising=False)
    assert credentials.master_key() is None
    monkeypatch.setenv("QT_CREDENTIALS_KEY", MASTER)
    assert credentials.master_key() == bytes(range(32))
    for bad in ("short", base64.b64encode(b"x" * 16).decode()):
        monkeypatch.setenv("QT_CREDENTIALS_KEY", bad)
        with pytest.raises(ValueError):
            credentials.master_key()


def test_ciphertext_is_random_and_bound_to_its_row_and_column():
    key = bytes(range(32))
    blob = credentials.encrypt(key, OWN_SECRET, USER, "demo", "api_secret")
    assert OWN_SECRET.encode() not in blob
    assert blob != credentials.encrypt(key, OWN_SECRET, USER, "demo", "api_secret")
    assert credentials.decrypt(key, blob, USER, "demo", "api_secret") == OWN_SECRET
    for where in ((OTHER, "demo", "api_secret"), (USER, "testnet", "api_secret"), (USER, "demo", "api_key")):
        with pytest.raises(InvalidTag):
            credentials.decrypt(key, blob, *where)
    with pytest.raises(InvalidTag):
        credentials.decrypt(bytes(32), blob, USER, "demo", "api_secret")


def test_credentials_body_hides_and_validates_the_key():
    body = LiveCredentialsUpdate(api_key=OWN_KEY, api_secret=OWN_SECRET, password=PASSWORD)
    assert OWN_KEY not in repr(body) and OWN_SECRET not in repr(body)
    with pytest.raises(ValidationError):
        LiveCredentialsUpdate(api_key="has space 0123456789", api_secret=OWN_SECRET, password=PASSWORD)
    with pytest.raises(ValidationError):
        LiveCredentialsUpdate(api_key=OWN_KEY, api_secret=OWN_SECRET)


@pytest.fixture
def env(replay_database, monkeypatch):
    if not environ.get("QT_DATABASE_URL"):
        pytest.skip("requires PostgreSQL")
    monkeypatch.setenv("QT_EXCHANGE_MODE", "testnet")
    monkeypatch.setenv("QT_BINANCE_TESTNET_API_KEY", "key")
    monkeypatch.setenv("QT_BINANCE_TESTNET_API_SECRET", SECRET)
    monkeypatch.setenv("QT_CREDENTIALS_KEY", MASTER)

    async def price(_connection, _symbol, _now=None):
        return Decimal("100")

    async def candle(_connection, _symbol):
        return SimpleNamespace(close=Decimal("100"), open_ts=datetime.now(timezone.utc))

    monkeypatch.setattr(trading, "_required_price", price)
    monkeypatch.setattr(trading, "_latest_candle", candle)
    shared, own, third = FakeBinance(), FakeBinance(OWN_KEY, OWN_SECRET), FakeBinance(THIRD_KEY, THIRD_SECRET)
    third.uid = 3

    def handler(request):
        return {OWN_KEY: own, THIRD_KEY: third}.get(request.headers.get("X-MBX-APIKEY"), shared).handler(request)

    def run(scenario):
        async def main():
            engine = create_async_engine(replay_database)
            client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
            try:
                async with engine.begin() as connection:
                    for username in (USER, OTHER):
                        await connection.execute(insert(admins).values(
                            username=username, password_hash=auth.hash_password(PASSWORD),
                        ))
                return await scenario(engine, client, credentials.Accounts(engine, client))
            finally:
                await client.aclose()
                await engine.dispose()
        return asyncio.run(main())

    return SimpleNamespace(run=run, shared=shared, own=own)


def body(**changes):
    return LiveCredentialsUpdate(**({"api_key": OWN_KEY, "api_secret": OWN_SECRET, "password": PASSWORD} | changes))


def limit():
    return LiveOrderRequest(symbol="BTCUSDT", side="BUY", type="LIMIT", quantity="0.1", limit_price="96")


async def enable(engine, accounts, *users):
    for username in users:
        await live.update_risk(engine, Redis(), username, settings())
    await live.reconcile(engine, accounts)


async def place(engine, accounts, username):
    return await live.place_order(engine, await accounts.adapter(username), username, limit())


def test_stored_key_is_encrypted_write_only_and_routes_only_its_owner(env, caplog):
    async def scenario(engine, client, accounts):
        caplog.set_level(logging.DEBUG)
        status = await live.set_credentials(engine, Redis(), client, USER, body())
        assert (status.credentials_source, status.credentials_key_hint) == ("user", OWN_KEY[-4:])
        assert OWN_KEY not in status.model_dump_json() and OWN_SECRET not in status.model_dump_json()
        other = await live.get_status(engine, OTHER)
        assert (other.credentials_source, other.credentials_key_hint) == ("shared", None)
        async with engine.connect() as connection:
            row = (await connection.execute(select(exchange_credentials))).mappings().one()
            audit = (await connection.execute(
                select(audit_log.c.detail).where(audit_log.c.action == "credentials.update")
            )).scalar_one()
        for secret in (OWN_KEY.encode(), OWN_SECRET.encode()):
            assert secret not in row["api_key"] and secret not in row["api_secret"]
        assert OWN_KEY not in str(audit) and OWN_SECRET not in str(audit)

        await enable(engine, accounts, USER, OTHER)
        await place(engine, accounts, USER)
        await place(engine, accounts, OTHER)
        assert (len(env.own.orders), len(env.shared.orders)) == (1, 1)
        # Each account sees only its own order, and neither is unknown to the other's reconciliation.
        assert await live.reconcile(engine, accounts) == 0
        assert OWN_KEY not in caplog.text and OWN_SECRET not in caplog.text

    env.run(scenario)


def test_credential_mutation_audits_have_nonsecret_before_after_state(env):
    async def scenario(engine, client, accounts):
        await live.set_credentials(engine, Redis(), client, USER, body())
        await live.set_credentials(
            engine, Redis(), client, USER, body(api_key=THIRD_KEY, api_secret=THIRD_SECRET),
        )
        await live.delete_credentials(engine, USER)
        async with engine.connect() as connection:
            return [tuple(row) for row in (await connection.execute(
                select(audit_log.c.action, audit_log.c.detail).where(
                    audit_log.c.username == USER,
                    audit_log.c.action.in_(("credentials.update", "credentials.delete")),
                ).order_by(audit_log.c.id)
            )).all()]

    rows = env.run(scenario)
    assert rows == [
        (
            "credentials.update",
            {
                "operator_reason": "operator exchange credential update",
                "before": {"configured": False, "sandbox": None, "key_hint": None},
                "after": {"configured": True, "sandbox": "testnet", "key_hint": "abcd"},
                "account_changed": True,
                "adapter_binding_invalidated": True,
                "evidence_window": "split_or_invalidate_per_ADR039",
            },
        ),
        (
            "credentials.update",
            {
                "operator_reason": "operator exchange credential update",
                "before": {"configured": True, "sandbox": "testnet", "key_hint": "abcd"},
                "after": {"configured": True, "sandbox": "testnet", "key_hint": "89ab"},
                "account_changed": True,
                "adapter_binding_invalidated": True,
                "evidence_window": "split_or_invalidate_per_ADR039",
            },
        ),
        (
            "credentials.delete",
            {
                "operator_reason": "operator exchange credential delete",
                "before": {"configured": True, "sandbox": "testnet", "key_hint": "89ab"},
                "after": {"configured": False, "sandbox": None, "key_hint": None},
                "adapter_binding_invalidated": True,
                "evidence_window": "split_or_invalidate_per_ADR039",
            },
        ),
    ]
    assert OWN_KEY not in str(rows) and OWN_SECRET not in str(rows)
    assert THIRD_KEY not in str(rows) and THIRD_SECRET not in str(rows)


def test_storing_needs_the_password_a_working_key_and_a_master_key(env, monkeypatch):
    async def scenario(engine, client, accounts):
        with pytest.raises(HTTPException) as error:
            await live.set_credentials(engine, Redis(), client, USER, body(password="wrong"))
        assert (error.value.status_code, error.value.detail) == (403, "password_confirmation_required")
        with pytest.raises(HTTPException) as error:
            await live.set_credentials(engine, Redis(), client, USER, body(api_secret="x" * 20))
        assert (error.value.status_code, error.value.detail) == (422, "credentials_rejected")
        monkeypatch.delenv("QT_CREDENTIALS_KEY")
        with pytest.raises(HTTPException) as error:
            await live.set_credentials(engine, Redis(), client, USER, body())
        assert (error.value.status_code, error.value.detail) == (503, "credentials_storage_disabled")
        monkeypatch.setenv("QT_EXCHANGE_MODE", "paper")
        with pytest.raises(HTTPException) as error:
            await live.set_credentials(engine, Redis(), client, USER, body())
        assert error.value.detail == "exchange_mode_paper"
        async with engine.connect() as connection:
            assert (await connection.execute(select(exchange_credentials))).first() is None

    env.run(scenario)


def test_the_account_cannot_change_under_open_orders(env):
    async def scenario(engine, client, accounts):
        await enable(engine, accounts, USER)
        order = await place(engine, accounts, USER)
        with pytest.raises(HTTPException) as error:
            await live.set_credentials(engine, Redis(), client, USER, body())
        assert (error.value.status_code, error.value.detail) == (409, "open_orders_exist")
        await live.cancel_order(engine, await accounts.adapter(USER), USER, order.id)
        await live.set_credentials(engine, Redis(), client, USER, body())
        order = await place(engine, accounts, USER)
        with pytest.raises(HTTPException) as error:
            await live.delete_credentials(engine, USER)
        assert error.value.detail == "open_orders_exist"
        await live.cancel_order(engine, await accounts.adapter(USER), USER, order.id)
        status = await live.delete_credentials(engine, USER)
        assert status.credentials_source == "shared"
        assert (await accounts.adapter(USER)).owner is None

    env.run(scenario)


def test_a_key_that_cannot_be_decrypted_never_falls_back_to_the_shared_account(env, monkeypatch):
    async def scenario(engine, client, accounts):
        await live.set_credentials(engine, Redis(), client, USER, body())
        monkeypatch.setenv("QT_CREDENTIALS_KEY", base64.b64encode(bytes(32)).decode())
        fresh = credentials.Accounts(engine, client)
        assert await fresh.adapter(USER) is None
        assert (await fresh.adapter(OTHER)).owner is None
        assert await fresh.owners() == {USER: None}
        assert await live.reconcile(engine, fresh) == 0
        async with engine.connect() as connection:
            assert await connection.scalar(select(trading_controls.c.reconciled_at)) is None

    env.run(scenario)


def test_failures_of_a_users_own_key_halt_that_user_only(env):
    async def scenario(engine, client, accounts):
        await live.set_credentials(engine, Redis(), client, USER, body())
        await enable(engine, accounts, USER, OTHER)
        env.own.down = True
        for _ in range(live.MAX_ADAPTER_FAILURES):
            await live.reconcile(engine, accounts)
        async with engine.connect() as connection:
            halted = dict((await connection.execute(
                select(live_risk_settings.c.username, live_risk_settings.c.halted)
            )).all())
            controls = (await connection.execute(select(trading_controls))).mappings().one()
        assert halted == {USER: True, OTHER: False}
        assert not controls["exchange_halt"] and not controls["global_halt"]
        await place(engine, accounts, OTHER)

    env.run(scenario)


def test_reconciled_at_waits_for_every_exchange_account(env):
    async def scenario(engine, client, accounts):
        await live.set_credentials(engine, Redis(), client, USER, body())
        await enable(engine, accounts, USER, OTHER)
        order = await live.place_order(engine, await accounts.adapter(USER), USER, LiveOrderRequest(
            symbol="BTCUSDT", side="BUY", type="MARKET", quantity="0.1",
        ))
        async with engine.begin() as connection:
            await connection.execute(delete(live_fills).where(live_fills.c.order_id == order.id))
            await connection.execute(update(trading_controls).values(reconciled_at=None))
        env.own.trades_down = True
        await live.reconcile(engine, accounts)
        async with engine.connect() as connection:
            failed = (
                await connection.scalar(select(trading_controls.c.reconciled_at)),
                await connection.scalar(select(exchange_credentials.c.failures).where(
                    exchange_credentials.c.username == USER,
                )),
            )
        env.own.trades_down = False
        await live.reconcile(engine, accounts)
        async with engine.connect() as connection:
            recovered = (
                await connection.scalar(select(trading_controls.c.reconciled_at)),
                await connection.scalar(select(exchange_credentials.c.failures).where(
                    exchange_credentials.c.username == USER,
                )),
            )
        return failed, recovered

    failed, recovered = env.run(scenario)
    assert failed == (None, 1)
    assert recovered[0] is not None and recovered[1] == 0


def test_an_unknown_order_in_a_users_account_is_that_users_break(env):
    async def scenario(engine, client, accounts):
        await live.set_credentials(engine, Redis(), client, USER, body())
        await enable(engine, accounts, USER, OTHER)
        env.own.orders["manual"] = {
            "symbol": "BTCUSDT", "orderId": 5, "side": "BUY", "clientOrderId": "manual", "status": "NEW",
            "executedQty": "0", "cummulativeQuoteQty": "0",
        }
        assert await live.reconcile(engine, accounts) == 1
        async with engine.connect() as connection:
            assert (await connection.execute(select(reconciliation_breaks.c.username))).scalars().all() == [USER]
            assert not (await connection.execute(select(trading_controls.c.global_halt))).scalar_one()
        await place(engine, accounts, OTHER)

    env.run(scenario)


def test_user_stream_subscribes_once_per_account_and_follows_key_changes(env):
    async def scenario(engine, client, accounts):
        assert list(await user_stream._accounts(engine)) == [(None, None)]
        await live.set_credentials(engine, Redis(), client, USER, body())
        wanted = await user_stream._accounts(engine)
        assert sorted(wanted.values()) == sorted([("key", SECRET), (OWN_KEY, OWN_SECRET)])
        await live.set_credentials(engine, Redis(), client, USER, body())
        assert set(await user_stream._accounts(engine)) != set(wanted)
        async with engine.connect() as connection:
            assert await connection.scalar(select(live_orders.c.id)) is None

    env.run(scenario)


def test_another_key_for_the_same_account_replaces_an_unusable_one_with_orders_open(env, monkeypatch):
    async def scenario(engine, client, accounts):
        await live.set_credentials(engine, Redis(), client, USER, body())
        await enable(engine, accounts, USER)
        order = await place(engine, accounts, USER)
        # The stored key becomes unreadable; the order it placed is still open.
        monkeypatch.setenv("QT_CREDENTIALS_KEY", base64.b64encode(bytes(32)).decode())
        fresh = credentials.Accounts(engine, client)
        assert await fresh.adapter(USER) is None
        # A key of another account is refused while the order is open.
        with pytest.raises(HTTPException) as error:
            await live.set_credentials(engine, Redis(), client, USER, body(api_key=THIRD_KEY, api_secret=THIRD_SECRET))
        assert error.value.detail == "open_orders_exist"
        status = await live.set_credentials(engine, Redis(), client, USER, body())
        assert status.credentials_source == "user"
        cancelled = await live.cancel_order(engine, await fresh.adapter(USER), USER, order.id)
        assert cancelled.status == "cancelled"

    env.run(scenario)


def test_the_account_cannot_change_while_an_exchange_bot_runs_or_holds_a_position(env):
    async def scenario(engine, client, accounts):
        bot_id = uuid4()
        async with engine.begin() as connection:
            research_run_id = await _approved_research_run(connection, {"fast": 5, "slow": 20})
            await connection.execute(insert(paper_bots).values(
                id=bot_id, username=USER, name="Sandbox bot", symbol="BTCUSDT", interval="15m",
                strategy="sma_cross", params={"fast": 5, "slow": 20}, order_notional_usdt=Decimal("20"),
                status="running", position_qty=Decimal("0.2"), venue="exchange",
                research_run_id=research_run_id,
            ))
        for change in ({"status": "stopped"}, {"position_qty": Decimal("0")}):
            with pytest.raises(HTTPException) as error:
                await live.set_credentials(engine, Redis(), client, USER, body())
            assert (error.value.status_code, error.value.detail) == (409, "exchange_bots_active")
            async with engine.begin() as connection:
                await connection.execute(update(paper_bots).where(paper_bots.c.id == bot_id).values(**change))
        await live.set_credentials(engine, Redis(), client, USER, body())
        async with engine.begin() as connection:
            await connection.execute(update(paper_bots).where(paper_bots.c.id == bot_id).values(status="running"))
        with pytest.raises(HTTPException) as error:
            await live.delete_credentials(engine, USER)
        assert error.value.detail == "exchange_bots_active"

    env.run(scenario)


def test_an_adapter_resolved_before_a_key_change_places_nothing(env):
    async def scenario(engine, client, accounts):
        await enable(engine, accounts, USER)
        stale = await accounts.adapter(USER)
        await live.set_credentials(engine, Redis(), client, USER, body())
        with pytest.raises(HTTPException) as error:
            await live.place_order(engine, stale, USER, limit())
        assert (error.value.status_code, error.value.detail) == (409, "credentials_changed")
        stale = await accounts.adapter(USER)
        await live.delete_credentials(engine, USER)
        with pytest.raises(HTTPException) as error:
            await live.place_order(engine, stale, USER, limit())
        assert error.value.detail == "credentials_changed"
        assert (env.shared.posts, env.own.posts) == (0, 0)
        async with engine.connect() as connection:
            assert await connection.scalar(select(live_orders.c.id)) is None
        await place(engine, accounts, USER)

    env.run(scenario)


def test_a_failing_shared_key_does_not_stop_a_user_with_their_own_key(env):
    async def scenario(engine, client, accounts):
        await live.set_credentials(engine, Redis(), client, USER, body())
        await enable(engine, accounts, USER, OTHER)
        own, shared = await place(engine, accounts, USER), await place(engine, accounts, OTHER)
        env.shared.down = True
        for _ in range(live.MAX_ADAPTER_FAILURES):
            await live.reconcile(engine, accounts)
        async with engine.connect() as connection:
            assert (await connection.execute(select(trading_controls.c.exchange_halt))).scalar_one()
        env.shared.down = False
        await live.reconcile(engine, accounts)
        async with engine.connect() as connection:
            statuses = dict((await connection.execute(select(live_orders.c.id, live_orders.c.status))).all())
        # The halt sweep cancels what rests in the shared account and leaves the user's own account alone.
        assert (statuses[own.id], statuses[shared.id]) == ("new", "cancelled")
        await place(engine, accounts, USER)
        with pytest.raises(HTTPException) as error:
            await place(engine, accounts, OTHER)
        assert error.value.detail == "exchange_halt"

    env.run(scenario)


def test_reconciliation_does_not_take_a_day_baseline_from_an_account_the_user_left(env):
    async def scenario(engine, client, accounts):
        await enable(engine, accounts, USER)
        shared = await accounts.adapter(USER)
        env.own.balances["USDT"] = ["800", "0"]
        await live.set_credentials(engine, Redis(), client, USER, body())

        async def baseline():
            async with engine.connect() as connection:
                return (await connection.execute(select(live_equity_snapshots.c.equity_usdt))).scalars().all()

        assert await baseline() == []
        # A pass that began before the switch still holds the shared adapter and counts the user as its own.
        await live._snapshot_equity(engine, shared, lambda column: column == USER)
        assert await baseline() == []
        await live.reconcile(engine, accounts)
        assert await baseline() == [Decimal("800")]

    env.run(scenario)


def test_a_missing_master_key_does_not_move_a_stored_key_to_the_shared_account(env, monkeypatch):
    async def scenario(engine, client, accounts):
        await live.set_credentials(engine, Redis(), client, USER, body())
        monkeypatch.delenv("QT_CREDENTIALS_KEY")
        fresh = credentials.Accounts(engine, client)
        assert await fresh.adapter(USER) is None
        assert (await fresh.adapter(OTHER)).owner is None
        assert (await live.get_status(engine, USER)).credentials_source == "user"

    env.run(scenario)


def test_the_account_cannot_change_while_a_bot_order_is_not_yet_booked_into_its_bot(env):
    async def scenario(engine, client, accounts):
        await enable(engine, accounts, USER)
        bot_id, intent_id = uuid4(), uuid4()
        async with engine.begin() as connection:
            research_run_id = await _approved_research_run(connection, {"fast": 5, "slow": 20})
            await connection.execute(insert(paper_bots).values(
                id=bot_id, username=USER, name="Sandbox bot", symbol="BTCUSDT", interval="15m",
                strategy="sma_cross", params={"fast": 5, "slow": 20}, order_notional_usdt=Decimal("20"),
                status="stopped", venue="exchange", research_run_id=research_run_id,
            ))
            await connection.execute(insert(paper_bot_intents).values(
                id=intent_id, bot_id=bot_id, exchange="binance", market="spot", symbol="BTCUSDT",
                timeframe="15m", open_ts=live._now(), action="BUY",
            ))
        adapter = await accounts.adapter(USER)
        order = await live.place_order(engine, adapter, USER, limit(), order_id=intent_id, bot_id=bot_id)
        await live.cancel_order(engine, adapter, USER, order.id)
        with pytest.raises(HTTPException) as error:
            await live.set_credentials(engine, Redis(), client, USER, body())
        assert (error.value.status_code, error.value.detail) == (409, "exchange_bots_active")
        async with engine.begin() as connection:
            await connection.execute(update(paper_bot_intents).values(status="placed"))
        await live.set_credentials(engine, Redis(), client, USER, body())

    env.run(scenario)
