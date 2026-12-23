import asyncio
import hashlib
import hmac
import json
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_DOWN
from os import environ
from types import SimpleNamespace
from urllib.parse import parse_qsl, urlsplit
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from sqlalchemy import delete, func, insert, select, text, update
from sqlalchemy.ext.asyncio import create_async_engine

from backend import auth, bots, exchange, live, main as api_main, market as market_data, trading, user_stream
from backend.database import (
    admins, audit_log, backtests, candles, exchange_credentials, live_equity_snapshots, live_fills, live_orders,
    live_risk_settings, paper_balances, paper_bot_intents, paper_bots, paper_trade_orders, trading_controls,
)
from backend.schemas import (
    ConsensusBotCreate, LiveOrderRequest, LiveRiskSettingsUpdate, PaperBotCreate, PaperOrderRequest,
    RsiReversionBotCreate, SmaCrossBotCreate,
)

pytestmark = pytest.mark.skipif(not environ.get("QT_DATABASE_URL"), reason="requires PostgreSQL")
USER, PASSWORD, SECRET = "owner", "correct horse", "testnet-secret"
FILTERS = {"symbols": [{"symbol": "BTCUSDT", "status": "TRADING", "filters": [
    {"filterType": "PRICE_FILTER", "minPrice": "0.01", "maxPrice": "1000000", "tickSize": "0.01"},
    {"filterType": "LOT_SIZE", "minQty": "0.00001", "maxQty": "9000", "stepSize": "0.00001"},
    {"filterType": "NOTIONAL", "minNotional": "5"},
]}]}


class FakeBinance:
    """In-memory Spot testnet: verifies signatures, keeps orders by client order ID."""

    def __init__(self, key="key", secret=SECRET):
        self.key, self.secret = key, secret
        self.orders, self.trades, self.posts, self.cancels = {}, [], 0, 0
        self.balances = {"USDT": ["1000", "0"], "BTC": ["0", "0"]}
        self.fail_next_post = self.down = self.trades_down = False
        self.uid = 1 if key == "key" else 2
        self.fill_market = True
        self.next_market_fill = None

    def handler(self, request: httpx.Request) -> httpx.Response:
        path, query = request.url.path, request.url.query.decode()
        if path == "/api/v3/time":
            return httpx.Response(200, json={"serverTime": int(datetime.now(timezone.utc).timestamp() * 1000)})
        if path == "/api/v3/exchangeInfo":
            return httpx.Response(200, json=FILTERS)
        if self.down:
            return httpx.Response(503, text="down")
        signed, _, signature = query.rpartition("&signature=")
        expected = hmac.new(self.secret.encode(), signed.encode(), hashlib.sha256).hexdigest()
        if request.headers.get("X-MBX-APIKEY") != self.key or signature != expected:
            return httpx.Response(401, json={"code": -2014, "msg": "bad signature"})
        params = dict(parse_qsl(signed))
        if path == "/api/v3/account":
            return httpx.Response(200, json={"uid": self.uid, "balances": [
                {"asset": asset, "free": free, "locked": locked} for asset, (free, locked) in self.balances.items()
            ]})
        if path == "/api/v3/openOrders":
            return httpx.Response(200, json=[o for o in self.orders.values() if o["status"] == "NEW"])
        if path == "/api/v3/myTrades":
            if self.trades_down:
                return httpx.Response(503, text="trades unavailable")
            return httpx.Response(200, json=[t for t in self.trades if t["orderId"] == int(params["orderId"])])
        if request.method == "POST":
            self.posts += 1
            order = {
                "symbol": params["symbol"], "orderId": 1000 + self.posts, "side": params["side"],
                "clientOrderId": params["newClientOrderId"], "status": "NEW",
                "executedQty": "0", "cummulativeQuoteQty": "0",
            }
            if params["timeInForce"] == "IOC" and self.fill_market:
                requested = Decimal(params["quantity"])
                forced_fill = self.next_market_fill
                filled = requested if forced_fill is None else min(requested, forced_fill)
                self.next_market_fill = None
                order |= {
                    "status": "FILLED" if filled == requested else "EXPIRED",
                    "executedQty": format(filled, "f"),
                    "cummulativeQuoteQty": format(
                        Decimal("10") if forced_fill is None else filled * Decimal("100"), "f",
                    ),
                }
                if filled > 0:
                    self.trades.append({
                        "id": 7000 + self.posts, "orderId": order["orderId"], "price": "100",
                        "qty": format(filled, "f"), "commission": "0.01", "commissionAsset": "USDT",
                        "isMaker": False, "time": 1_700_000_000_000,
                    })
            self.orders[order["clientOrderId"]] = order
            if self.fail_next_post:
                self.fail_next_post = False
                return httpx.Response(504, text="timeout")
            return httpx.Response(200, json=order)
        order = self.orders.get(params["origClientOrderId"])
        if order is None:
            code = -2011 if request.method == "DELETE" else -2013
            return httpx.Response(400, json={"code": code, "msg": "Unknown order sent."})
        if request.method == "DELETE":
            self.cancels += 1
            order["status"] = "CANCELED"
        return httpx.Response(200, json=order)


@pytest.fixture
def env(replay_database, monkeypatch):
    monkeypatch.setenv("QT_EXCHANGE_MODE", "testnet")
    monkeypatch.setenv("QT_BINANCE_TESTNET_API_KEY", "key")
    monkeypatch.setenv("QT_BINANCE_TESTNET_API_SECRET", SECRET)

    async def price(_connection, _symbol, _now=None):
        return Decimal("100")

    async def candle(_connection, _symbol):
        return SimpleNamespace(close=Decimal("100"), open_ts=datetime.now(timezone.utc))

    monkeypatch.setattr(trading, "_required_price", price)
    monkeypatch.setattr(trading, "_latest_candle", candle)
    fake = FakeBinance()

    def run(scenario):
        async def main():
            engine = create_async_engine(replay_database)
            client = httpx.AsyncClient(transport=httpx.MockTransport(lambda request: fake.handler(request)))
            try:
                async with engine.begin() as connection:
                    if await connection.scalar(select(admins.c.username)) is None:
                        await connection.execute(insert(admins).values(
                            username=USER, password_hash=auth.hash_password(PASSWORD),
                        ))
                adapter = exchange.BinanceSpotAdapter(client, "key", SECRET, "https://fake.test")
                return await scenario(engine, adapter)
            finally:
                await client.aclose()
                await engine.dispose()
        return asyncio.run(main())

    return SimpleNamespace(run=run, fake=fake)


class NoBooks:
    async def get(self, _symbol):
        return None


class Redis:
    def __init__(self):
        self.count = 0

    async def eval(self, _script, _keys, _key, limit, window):
        self.count += 1
        return window if self.count > limit else 0


def settings(**changes):
    return LiveRiskSettingsUpdate(**({
        "live_enabled": True, "max_order_notional_usdt": "50", "max_position_notional_usdt": "200",
        "max_total_exposure_usdt": "500", "max_open_orders": 5, "daily_loss_limit_usdt": "50",
        "password": PASSWORD,
    } | changes))


def market(quantity="0.1", side="BUY"):
    return LiveOrderRequest(symbol="BTCUSDT", side=side, type="MARKET", quantity=quantity)


def limit(price="99", quantity="0.1"):
    return LiveOrderRequest(symbol="BTCUSDT", side="BUY", type="LIMIT", quantity=quantity, limit_price=price)


async def detail(awaitable):
    with pytest.raises(HTTPException) as raised:
        await awaitable
    return raised.value.status_code, raised.value.detail


def test_mode_defaults_to_paper_and_live_needs_the_acknowledgement(monkeypatch):
    monkeypatch.delenv("QT_EXCHANGE_MODE", raising=False)
    monkeypatch.delenv("QT_LIVE_TRADING", raising=False)
    assert exchange.mode() == "paper"
    monkeypatch.setenv("QT_EXCHANGE_MODE", "live")
    for acknowledgement in (None, "", "true", "1", "REAL-MONEY"):
        if acknowledgement is not None:
            monkeypatch.setenv("QT_LIVE_TRADING", acknowledgement)
        with pytest.raises(ValueError):
            exchange.mode()
    # The acknowledgement alone opens nothing.
    monkeypatch.setenv("QT_LIVE_TRADING", "real-money")
    for mode in ("paper", "testnet"):
        monkeypatch.setenv("QT_EXCHANGE_MODE", mode)
        assert exchange.sandbox() == "testnet"
        with pytest.raises(ValueError):
            exchange.BinanceSpotAdapter(None, "k", "s", "https://api.binance.com")


def test_api_lifespan_rejects_unacknowledged_live_mode(monkeypatch):
    monkeypatch.setenv("QT_ADMIN_USERNAME", "admin")
    monkeypatch.setenv("QT_JWT_SECRET", "x" * 32)
    monkeypatch.setenv("QT_EXCHANGE_MODE", "live")
    monkeypatch.delenv("QT_LIVE_TRADING", raising=False)

    async def enter():
        async with api_main.lifespan(FastAPI()):
            pass

    with pytest.raises(ValueError, match="QT_LIVE_TRADING=real-money"):
        asyncio.run(enter())


def test_live_mode_uses_the_mainnet_host_and_only_the_live_key_variables(monkeypatch):
    monkeypatch.setenv("QT_EXCHANGE_MODE", "live")
    monkeypatch.setenv("QT_LIVE_TRADING", "real-money")
    monkeypatch.setenv("QT_BINANCE_SANDBOX", "demo")
    monkeypatch.setenv("QT_BINANCE_TESTNET_API_KEY", "sandbox-key")
    monkeypatch.setenv("QT_BINANCE_TESTNET_API_SECRET", "sandbox-secret")
    monkeypatch.delenv("QT_BINANCE_LIVE_API_KEY", raising=False)
    monkeypatch.delenv("QT_BINANCE_LIVE_API_SECRET", raising=False)
    assert (exchange.sandbox(), exchange.sandbox_url()) == ("mainnet", "https://api.binance.com")
    # A sandbox key is never sent to mainnet.
    assert exchange.credentials() is None and exchange.BinanceSpotAdapter.from_env(None) is None
    monkeypatch.setenv("QT_BINANCE_LIVE_API_KEY", "live-key")
    monkeypatch.setenv("QT_BINANCE_LIVE_API_SECRET", "live-secret")
    adapter = exchange.BinanceSpotAdapter.from_env(None)
    assert (adapter._base, adapter._key) == ("https://api.binance.com", "live-key")
    assert urlsplit(user_stream.SANDBOX_WS_URLS["mainnet"]).hostname == "ws-api.binance.com"
    for url in ("https://api.binance.us", "https://api1.binance.com", "https://fapi.binance.com"):
        with pytest.raises(ValueError):
            exchange.BinanceSpotAdapter(None, "k", "s", url)


@pytest.fixture
def live_env(env, monkeypatch):
    monkeypatch.setenv("QT_EXCHANGE_MODE", "live")
    monkeypatch.setenv("QT_LIVE_TRADING", "real-money")
    monkeypatch.setenv("QT_BINANCE_LIVE_API_KEY", "key")
    monkeypatch.setenv("QT_BINANCE_LIVE_API_SECRET", SECRET)
    return env


def test_live_risk_update_audits_only_effective_changes(live_env):
    async def scenario(engine, _adapter):
        await live.update_risk(engine, Redis(), USER, settings())
        await live.update_risk(engine, Redis(), USER, settings(max_order_notional_usdt="50.0"))
        await live.update_risk(engine, Redis(), USER, settings(max_order_notional_usdt="40"))
        async with engine.connect() as connection:
            return (await connection.execute(
                select(audit_log.c.detail).where(
                    audit_log.c.username == USER,
                    audit_log.c.action == "risk.update",
                ).order_by(audit_log.c.id)
            )).scalars().all()

    assert live_env.run(scenario) == [
        {
            "operator_reason": "operator live risk settings update",
            "before": {"live_enabled": False},
            "after": {"live_enabled": True},
            "evidence_window": "split_or_invalidate_per_ADR039",
        },
        {
            "operator_reason": "operator live risk settings update",
            "before": {"max_order_notional_usdt": "50.00000000"},
            "after": {"max_order_notional_usdt": "40.00000000"},
            "evidence_window": "split_or_invalidate_per_ADR039",
        },
    ]


def test_switching_to_mainnet_makes_every_user_opt_in_again(live_env, monkeypatch):
    async def scenario(engine, adapter):
        monkeypatch.setenv("QT_EXCHANGE_MODE", "testnet")
        await live.update_risk(engine, Redis(), USER, settings())
        monkeypatch.setenv("QT_EXCHANGE_MODE", "live")
        await live.reconcile(engine, adapter)
        refused = await detail(live.place_order(engine, adapter, USER, market()))
        async with engine.connect() as connection:
            bound = await connection.scalar(select(trading_controls.c.sandbox))
        await live.update_risk(engine, Redis(), USER, settings())
        monkeypatch.setenv("QT_EXCHANGE_MODE", "testnet")
        await live.reconcile(engine, adapter)
        back = await detail(live.place_order(engine, adapter, USER, market()))
        return refused, bound, back, (await live.get_status(engine, USER)).sandbox

    assert live_env.run(scenario) == ((409, "live_disabled"), "mainnet", (409, "live_disabled"), "testnet")
    assert live_env.fake.posts == 0


def test_mainnet_manual_orders_are_capped_at_20_usdt(live_env):
    async def scenario(engine, adapter):
        await live.reconcile(engine, adapter)
        # The user's own limits are far above the fixed ceiling; the ceiling still wins.
        await live.update_risk(engine, Redis(), USER, settings(max_order_notional_usdt="1000"))
        refused = [
            await detail(live.place_order(engine, adapter, USER, limit("100", "0.21"))),      # 21 USDT
            await detail(live.place_order(engine, adapter, USER, market("0.2"))),            # 21 at the band edge
            await detail(live.place_order(engine, adapter, USER, limit("50", "0.3"))),       # 30 at the market price
        ]
        posts = live_env.fake.posts
        resting = await live.place_order(engine, adapter, USER, limit("100", "0.2"))          # exactly 20 USDT
        filled = await live.place_order(engine, adapter, USER, market("0.19"))
        bot_id, intent_id = await _exchange_bot()(engine)
        await bots.execute_intents(engine, adapter=adapter)
        intent, position, orders, _ = await _bot_state(engine, bot_id, intent_id)
        # The order gate itself also refuses a bot order, whoever calls it.
        refused.append(await detail(live.place_order(
            engine, adapter, USER, market("0.1"), order_id=uuid4(), bot_id=bot_id,
        )))
        async with engine.connect() as connection:
            blocked = (await connection.execute(
                select(audit_log.c.detail["reason"].astext).where(audit_log.c.action == "order.blocked")
            )).scalars().all()
        return refused, posts, (resting.status, resting.mode, filled.status), (
            intent["status"], intent["detail"], position, orders), blocked

    refused, posts, placed, bot, blocked = live_env.run(scenario)
    assert refused == [(409, "live_order_cap")] * 3 + [(409, "live_bots_disabled")] and posts == 0
    assert placed == ("new", "live", "filled")
    assert bot == ("rejected", "live_bots_disabled", 0, [])
    assert blocked == ["live_order_cap"] * 3 + ["live_bots_disabled"]
    assert live_env.fake.posts == 2


def test_mainnet_place_order_accepts_live_strategy_bots_but_not_exchange_bots(live_env):
    async def scenario(engine, adapter):
        await live.reconcile(engine, adapter)
        await live.update_risk(engine, Redis(), USER, settings())
        params = {"period": 14, "oversold": 30, "overbought": 70}
        async with engine.begin() as connection:
            research_run_id = await _approved_research_run(
                connection, params, strategy="rsi_reversion",
            )
        bot = await bots.create_bot(engine, USER, RsiReversionBotCreate(
            name="Researched live RSI", symbol="BTCUSDT", interval="15m", strategy="rsi_reversion",
            params=params, order_notional_usdt="10", venue="live",
            research_run_id=research_run_id, password=PASSWORD,
        ), redis=Redis())
        exchange_bot_id = uuid4()
        async with engine.begin() as connection:
            await connection.execute(insert(paper_bots).values(
                id=exchange_bot_id, username=USER, name="Sandbox bot", symbol="BTCUSDT", interval="15m",
                strategy="sma_cross", params={"fast": 5, "slow": 20}, order_notional_usdt="20",
                status="running", position_qty=Decimal("0"), venue="exchange",
            ))
        accepted = await live.place_order(
            engine, adapter, USER, market("0.05"), order_id=uuid4(), bot_id=bot.id,
        )
        refused = await detail(live.place_order(
            engine, adapter, USER, market("0.05"), order_id=uuid4(), bot_id=exchange_bot_id,
        ))
        return accepted.mode, accepted.status, refused

    assert live_env.run(scenario) == ("live", "filled", (409, "live_bots_disabled"))
    assert live_env.fake.posts == 1


def test_testnet_rotation_topup_is_sized_at_protected_price(env):
    async def scenario(engine, adapter):
        await live.reconcile(engine, adapter)
        await live.update_risk(engine, Redis(), USER, settings())
        env.fake.balances["USDT"] = ["10", "0"]
        bot_id, intent_id = uuid4(), uuid4()
        now = datetime.now(timezone.utc)
        rotation_spec = {
            "symbols": ["BTCUSDT", "ETHUSDT"], "feature": "momentum", "period": 20,
            "direction": "high", "top_k": 1, "rebalance_bars": 7, "weighting": "equal",
            "absolute_filter": False, "regime_sma": None, "composite": None, "hedge": None,
            "enforce_policy_caps": False,
        }
        async with engine.begin() as connection:
            await connection.execute(insert(paper_bots).values(
                id=bot_id, username=USER, name="Sandbox rotation", symbol="BTCUSDT", interval="1d",
                strategy="rotation", rotation_spec=rotation_spec, params={"period": 20, "top_k": 1, "rebalance_bars": 7},
                order_notional_usdt=Decimal("20"), status="running", venue="exchange", state={"positions": {}},
            ))
            await connection.execute(insert(paper_bot_intents).values(
                id=intent_id, bot_id=bot_id, exchange=market_data.EXCHANGE, market=market_data.MARKET,
                symbol="BTCUSDT", timeframe="1d", open_ts=now, action="BUY", detail="rotation",
                target_notional=Decimal("20"), policy_version=bots.ROTATION_RUNTIME_POLICY_VERSION,
            ))

        assert await bots.execute_intents(engine, now=now, adapter=adapter) == 1
        async with engine.connect() as connection:
            order = (await connection.execute(select(live_orders).where(live_orders.c.id == intent_id))).mappings().one()
            intent = (await connection.execute(select(paper_bot_intents).where(
                paper_bot_intents.c.id == intent_id,
            ))).mappings().one()
            return order["quantity"], intent["status"], intent["detail"]

    quantity, status, detail_text = env.run(scenario)
    assert quantity == Decimal("0.09523")
    assert (status, detail_text) == ("placed", "rotation")
    assert env.fake.posts == 1


def test_testnet_rotation_topup_uses_rounded_protected_price(env, monkeypatch):
    async def price(_connection, _symbol, _now=None):
        return Decimal("10.04")

    monkeypatch.setattr(trading, "_required_price", price)

    async def scenario(engine, adapter):
        await live.reconcile(engine, adapter)
        await live.update_risk(engine, Redis(), USER, settings())
        env.fake.balances["USDT"] = ["5.001", "0"]
        bot_id, intent_id = uuid4(), uuid4()
        now = datetime.now(timezone.utc)
        rotation_spec = {
            "symbols": ["BTCUSDT", "ETHUSDT"], "feature": "momentum", "period": 20,
            "direction": "high", "top_k": 1, "rebalance_bars": 7, "weighting": "equal",
            "absolute_filter": False, "regime_sma": None, "composite": None, "hedge": None,
            "enforce_policy_caps": False,
        }
        async with engine.begin() as connection:
            await connection.execute(insert(paper_bots).values(
                id=bot_id, username=USER, name="Rounded sandbox rotation", symbol="BTCUSDT", interval="1d",
                strategy="rotation", rotation_spec=rotation_spec, params={"period": 20, "top_k": 1, "rebalance_bars": 7},
                order_notional_usdt=Decimal("20"), status="running", venue="exchange", state={"positions": {}},
            ))
            await connection.execute(insert(paper_bot_intents).values(
                id=intent_id, bot_id=bot_id, exchange=market_data.EXCHANGE, market=market_data.MARKET,
                symbol="BTCUSDT", timeframe="1d", open_ts=now, action="BUY", detail="rotation",
                target_notional=Decimal("20"), policy_version=bots.ROTATION_RUNTIME_POLICY_VERSION,
            ))

        assert await bots.execute_intents(engine, now=now, adapter=adapter) == 1
        async with engine.connect() as connection:
            order = (await connection.execute(select(live_orders).where(live_orders.c.id == intent_id))).mappings().one()
            intent = (await connection.execute(select(paper_bot_intents).where(
                paper_bot_intents.c.id == intent_id,
            ))).mappings().one()
            return order["quantity"], intent["status"]

    quantity, status = env.run(scenario)
    assert quantity == Decimal("0.47447")
    assert quantity * Decimal("10.54") >= Decimal("5")
    assert status == "placed"
    assert env.fake.posts == 1


def test_exchange_bots_cannot_be_created_in_live_mode(live_env):
    async def scenario(engine, _adapter):
        async with engine.begin() as connection:
            run_id = await _approved_research_run(connection, {"fast": 5, "slow": 20})
        body = SmaCrossBotCreate(
            name="Mainnet bot", symbol="BTCUSDT", interval="15m", strategy="sma_cross",
            params={"fast": 5, "slow": 20}, order_notional_usdt="20", venue="exchange",
            research_run_id=run_id,
        )
        return await detail(bots.create_bot(engine, USER, body))

    assert live_env.run(scenario) == (409, "live_bots_disabled")


def test_exchange_bots_require_approved_research_to_create_and_start(env):
    async def scenario(engine, _adapter):
        body = SmaCrossBotCreate(
            name="Researched sandbox bot", symbol="BTCUSDT", interval="15m", strategy="sma_cross",
            params={"fast": 5, "slow": 20}, order_notional_usdt="20", venue="exchange",
        )
        missing_create = await detail(bots.create_bot(engine, USER, body))
        now = datetime.now(timezone.utc)
        async with engine.begin() as connection:
            bad_run = await _approved_research_run(connection, body.params.model_dump(), now=now, sharpe="0")
            stale_run = await _approved_research_run(
                connection, body.params.model_dump(), now=now, created_at=now - timedelta(days=31),
            )
            missing_bot_id, bad_bot_id, stale_bot_id = uuid4(), uuid4(), uuid4()
            for bot_id, research_run_id in (
                (missing_bot_id, None), (bad_bot_id, bad_run), (stale_bot_id, stale_run),
            ):
                await connection.execute(insert(paper_bots).values(
                    id=bot_id, username=USER, name="Stopped sandbox bot", symbol="BTCUSDT", interval="15m",
                    strategy="sma_cross", params=body.params.model_dump(), order_notional_usdt="20",
                    status="stopped", position_qty=0, venue="exchange", research_run_id=research_run_id,
                ))
        bad_body = body.model_copy(update={"research_run_id": bad_run})
        bad_create = await detail(bots.create_bot(engine, USER, bad_body))
        missing_start = await detail(bots.set_bot_status(engine, USER, missing_bot_id, "running"))
        bad_start = await detail(bots.set_bot_status(engine, USER, bad_bot_id, "running"))
        stale_start = await detail(bots.set_bot_status(engine, USER, stale_bot_id, "running"))
        async with engine.begin() as connection:
            mismatched_run = await _approved_research_run(
                connection, {"fast": 6, "slow": 20}, now=now,
            )
            good_run = await _approved_research_run(connection, body.params.model_dump(), now=now)
        mismatched_relink = await detail(bots.set_bot_status(
            engine, USER, stale_bot_id, "running", research_run_id=mismatched_run,
        ))
        relinked = await bots.set_bot_status(
            engine, USER, stale_bot_id, "running", research_run_id=good_run,
        )
        paper = await bots.create_bot(engine, USER, body.model_copy(update={
            "name": "Paper relink bot", "venue": "paper", "research_run_id": None,
        }))
        paper_relinked = await bots.set_bot_status(
            engine, USER, paper.id, "running", research_run_id=bad_run,
        )
        good = await bots.create_bot(engine, USER, body.model_copy(update={"research_run_id": good_run}))
        await bots.set_bot_status(engine, USER, good.id, "stopped")
        started = await bots.set_bot_status(engine, USER, good.id, "running")
        return (
            missing_create, bad_create, missing_start, bad_start, stale_start, mismatched_relink,
            (relinked.status, relinked.research.approved, str(relinked.research.run_id) == str(good_run)),
            (paper_relinked.status, paper_relinked.research.approved, str(paper_relinked.research.run_id) == str(bad_run)),
            good.research.approved, started.status,
        )

    assert env.run(scenario) == (
        (409, "research_required"), (409, "research_not_approved"),
        (409, "research_required"), (409, "research_not_approved"), (409, "research_stale"),
        (409, "research_mismatch"),
        ("running", True, True),
        ("running", False, True),
        True, "running",
    )


def test_a_sandbox_bot_keeps_its_position_when_the_backend_moves_to_mainnet(live_env):
    async def scenario(engine, adapter):
        # The mainnet account holds no BTC; the bot's 0.2 BTC is in the sandbox account.
        live_env.fake.balances["BTC"] = ["0", "0"]
        bot_id, intent_id = await _exchange_bot("SELL", "0.2")(engine)
        await bots.execute_intents(engine, adapter=adapter)
        intent, position, orders, _ = await _bot_state(engine, bot_id, intent_id)
        return intent["status"], intent["detail"], position, len(orders)

    assert live_env.run(scenario) == ("rejected", "live_bots_disabled", Decimal("0.2"), 0)


async def _live_bot(engine, action="BUY", position="0", detail=None, **values):
    bot_id, intent_id, now = uuid4(), uuid4(), datetime.now(timezone.utc)
    async with engine.begin() as connection:
        await connection.execute(insert(paper_bots).values({
            "id": bot_id, "username": USER, "name": f"Mainnet {bot_id}", "symbol": "BTCUSDT", "interval": "15m",
            "strategy": "consensus", "params": {}, "order_notional_usdt": Decimal("10"), "status": "running",
            "position_qty": Decimal(position), "venue": "live",
            "state": {"voters": ["rsi_reversion"]} | ({"entry_price": "100"} if Decimal(position) else {}),
        } | values))
        await connection.execute(insert(paper_bot_intents).values(
            id=intent_id, bot_id=bot_id, exchange="binance", market="spot", symbol="BTCUSDT",
            timeframe="15m", open_ts=now - timedelta(minutes=15), action=action, status="pending", detail=detail,
        ))
    return bot_id, intent_id


def test_mainnet_bot_exit_over_user_notional_cap_reduces_booked_position(live_env, monkeypatch):
    async def risen_price(_connection, _symbol, _now=None):
        return Decimal("300")

    monkeypatch.setattr(trading, "_required_price", risen_price)

    async def scenario(engine, adapter):
        await live.reconcile(engine, adapter)
        await live.update_risk(engine, Redis(), USER, settings(max_order_notional_usdt="50"))
        live_env.fake.balances["BTC"] = ["0.2", "0"]
        bot = await _live_bot(engine, "SELL", "0.2", "stop_loss")
        await bots.execute_intents(engine, adapter=adapter)
        intent, position, orders, _ = await _bot_state(engine, *bot)
        return intent["status"], position, orders[0]["status"], orders[0]["quantity"]

    assert live_env.run(scenario) == ("placed", Decimal("0"), "filled", Decimal("0.2"))
    assert live_env.fake.posts == 1


def test_manual_sell_over_user_notional_cap_is_rejected(env):
    async def scenario(engine, adapter):
        await live.update_risk(engine, Redis(), USER, settings(max_order_notional_usdt="50"))
        env.fake.balances["BTC"] = ["1", "0"]
        return await detail(live.place_order(engine, adapter, USER, market("0.6", side="SELL")))

    assert env.run(scenario) == (409, "risk_order_notional")
    assert env.fake.posts == 0


def test_mainnet_bot_buy_over_user_notional_cap_is_rejected(live_env):
    async def scenario(engine, adapter):
        await live.reconcile(engine, adapter)
        await live.update_risk(engine, Redis(), USER, settings(max_order_notional_usdt="5"))
        bot_id, _ = await _live_bot(engine)
        return await detail(live.place_order(
            engine, adapter, USER, market("0.06"), order_id=uuid4(), bot_id=bot_id,
        ))

    assert live_env.run(scenario) == (409, "risk_order_notional")
    assert live_env.fake.posts == 0


def test_mainnet_bot_sell_over_booked_position_is_not_exempt(live_env):
    async def scenario(engine, adapter):
        await live.reconcile(engine, adapter)
        await live.update_risk(engine, Redis(), USER, settings(max_order_notional_usdt="50"))
        live_env.fake.balances["BTC"] = ["1", "0"]
        bot_id, _ = await _live_bot(engine, "SELL", "0.1", "stop_loss")
        return await detail(live.place_order(
            engine, adapter, USER, market("0.6", side="SELL"), order_id=uuid4(), bot_id=bot_id,
        ))

    assert live_env.run(scenario) == (409, "risk_order_notional")
    assert live_env.fake.posts == 0


def test_halted_mainnet_bot_exit_is_still_rejected(live_env, monkeypatch):
    async def risen_price(_connection, _symbol, _now=None):
        return Decimal("300")

    monkeypatch.setattr(trading, "_required_price", risen_price)

    async def scenario(engine, adapter):
        await live.reconcile(engine, adapter)
        await live.update_risk(engine, Redis(), USER, settings(max_order_notional_usdt="50"))
        live_env.fake.balances["BTC"] = ["0.2", "0"]
        bot_id, _ = await _live_bot(engine, "SELL", "0.2", "stop_loss")
        await live.halt_user(engine, adapter, USER)
        return await detail(live.place_order(
            engine, adapter, USER, market("0.2", side="SELL"), order_id=uuid4(), bot_id=bot_id,
        ))

    assert live_env.run(scenario) == (409, "risk_halted")
    assert live_env.fake.posts == 0


def test_mainnet_consensus_bots_enter_with_10_usdt_inside_a_50_usdt_total(live_env):
    async def scenario(engine, adapter):
        await live.reconcile(engine, adapter)
        await live.update_risk(engine, Redis(), USER, settings(max_open_orders=20))
        results = []
        for _ in range(6):
            bot_id, intent_id = await _live_bot(engine)
            await bots.execute_intents(engine, adapter=adapter)
            intent, position, orders, _ = await _bot_state(engine, bot_id, intent_id)
            results.append((intent["status"], intent["detail"], position, len(orders)))
        # The order gate refuses an oversized entry and enforces the shared cap for every live strategy.
        bot_id, _ = await _live_bot(engine, status="stopped")
        oversized = await detail(live.place_order(
            engine, adapter, USER, market("0.096"), order_id=uuid4(), bot_id=bot_id,
        ))
        other, _ = await _live_bot(engine, strategy="sma_cross", params={"fast": 5, "slow": 20}, status="stopped")
        capital = await detail(live.place_order(
            engine, adapter, USER, market("0.01"), order_id=uuid4(), bot_id=other,
        ))
        return results, oversized, capital

    results, oversized, capital = live_env.run(scenario)
    # 10 USDT at the 5% band edge: 0.09523 BTC, 9.52 USDT at the fill. Five entries fit under 50 USDT.
    assert results[:5] == [("placed", "exchange", Decimal("0.09523"), 1)] * 5
    assert results[5] == ("rejected", "live_bot_capital", 0, 0)
    assert (oversized, capital) == ((409, "live_order_cap"), (409, "live_bot_capital"))
    assert live_env.fake.posts == 5


def test_mainnet_bot_sells_everything_when_half_is_under_the_exchange_minimum(live_env):
    async def scenario(engine, adapter):
        await live.reconcile(engine, adapter)
        await live.update_risk(engine, Redis(), USER, settings())
        live_env.fake.balances["BTC"] = ["1", "0"]
        # Half of 0.09523 BTC is 4.5 USDT at the band edge, under the 5 USDT minimum; half of 0.2 BTC is not.
        small = await _live_bot(engine, "SELL", "0.09523", "btc_guard")
        large = await _live_bot(engine, "SELL", "0.2", "btc_guard")
        stop = await _live_bot(engine, "SELL", "0.09523", "stop_loss")
        await bots.execute_intents(engine, adapter=adapter)
        states = [
            ((state := await _bot_state(engine, *bot))[0]["status"], state[1], state[2][0]["quantity"])
            for bot in (small, large, stop)
        ]
        # A stopped real-money bot that still holds coins stays, so its position keeps counting toward the total.
        async with engine.begin() as connection:
            await connection.execute(update(paper_bots).values(status="stopped"))
        held = await detail(bots.remove_bot(engine, USER, large[0], adapter))
        await bots.remove_bot(engine, USER, small[0], adapter)
        # Sold by hand: the account holds no BTC, so nothing is left to count.
        live_env.fake.balances["BTC"] = ["0", "0"]
        await bots.remove_bot(engine, USER, large[0], adapter)
        return states, held

    assert live_env.run(scenario) == ([
        ("placed", 0, Decimal("0.09523")), ("placed", Decimal("0.1"), Decimal("0.1")),
        ("placed", 0, Decimal("0.09523")),
    ], (409, "bot_position_open"))


def test_consensus_live_sell_closes_sub_lot_dust(live_env):
    async def scenario(engine, adapter):
        await live.reconcile(engine, adapter)
        await live.update_risk(engine, Redis(), USER, settings())
        live_env.fake.balances["BTC"] = ["0.1", "0"]
        bot = await _live_bot(engine, "SELL", "0.1", "stop_loss")
        live_env.fake.next_market_fill = Decimal("0.099995")
        assert await bots.execute_intents(engine, adapter=adapter) == 1
        intent, position, orders, _ = await _bot_state(engine, *bot)
        async with engine.connect() as connection:
            state = await connection.scalar(select(paper_bots.c.state).where(paper_bots.c.id == bot[0]))
        return intent["status"], position, state, orders[0]["filled_quantity"]

    assert live_env.run(scenario) == ("placed", Decimal("0"), {"stopped": True}, Decimal("0.099995"))


def test_exchange_bot_position_shrinks_to_what_the_account_holds_before_a_sale(live_env):
    async def scenario(engine, adapter):
        await live.reconcile(engine, adapter)
        await live.update_risk(engine, Redis(), USER, settings())
        # The buy fee was taken in BTC: the account holds less than the booked fill.
        live_env.fake.balances["BTC"] = ["0.09513", "0"]
        bot = await _live_bot(engine, "SELL", "0.09523", "stop_loss")
        await bots.execute_intents(engine, adapter=adapter)
        intent, position, orders, _ = await _bot_state(engine, *bot)
        return intent["status"], position, orders[0]["quantity"]

    assert live_env.run(scenario) == ("placed", 0, Decimal("0.09513"))


def test_live_bot_validation_requires_fixed_entry_and_research(live_env):
    def body(**changes):
        return ConsensusBotCreate(**({
            "name": "Mainnet bot", "symbol": "BTCUSDT", "interval": "15m", "strategy": "consensus",
            "order_notional_usdt": "10", "venue": "live",
        } | changes))

    app = FastAPI()

    @app.post("/paper/bots")
    async def validate_bot(request: PaperBotCreate):
        return request.model_dump()

    async def validation_statuses():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test",
        ) as client:
            base = {
                "name": "Mainnet RSI", "symbol": "BTCUSDT", "interval": "15m", "strategy": "rsi_reversion",
                "params": {"period": 14, "oversold": 30, "overbought": 70},
                "order_notional_usdt": "10", "venue": "live", "password": PASSWORD,
            }
            responses = await asyncio.gather(*(
                client.post("/paper/bots", json={**base, **changes})
                for changes in (
                    {"order_notional_usdt": "20"},
                    {"order_notional_usdt": "10.5"},
                    {"risk_pct": "1"},
                )
            ))
            return [response.status_code for response in responses]

    assert asyncio.run(validation_statuses()) == [422, 422, 422]

    async def scenario(engine, _adapter):
        return await detail(bots.create_bot(engine, USER, body(password=PASSWORD), redis=Redis()))

    assert live_env.run(scenario) == (409, "research_required")


def test_live_consensus_create_and_start_require_walk_forward_research(live_env):
    def body(**changes):
        return ConsensusBotCreate(**({
            "name": "Mainnet bot", "symbol": "BTCUSDT", "interval": "15m", "strategy": "consensus",
            "order_notional_usdt": "10", "venue": "live",
        } | changes))

    async def scenario(engine, _adapter):
        missing_create = await detail(bots.create_bot(engine, USER, body(), redis=Redis()))
        bot_id = uuid4()
        async with engine.begin() as connection:
            await connection.execute(insert(paper_bots).values(
                id=bot_id, username=USER, name="Mainnet bot", symbol="BTCUSDT", interval="15m",
                strategy="consensus", params={}, order_notional_usdt="10", status="stopped",
                position_qty=0, venue="live",
            ))
        missing_start = await detail(bots.set_bot_status(
            engine, USER, bot_id, "running", redis=Redis(),
        ))
        return missing_create, missing_start

    assert live_env.run(scenario) == (
        (409, "research_required"),
        (409, "research_required"),
    )


def test_researched_rsi_live_bot_uses_fixed_entry_and_respects_total_cap(live_env):
    async def scenario(engine, adapter):
        await live.reconcile(engine, adapter)
        await live.update_risk(engine, Redis(), USER, settings())
        params = {"period": 14, "oversold": 30, "overbought": 70}
        now = datetime.now(timezone.utc)
        async with engine.begin() as connection:
            research_run_id = await _approved_research_run(
                connection, params, now=now, strategy="rsi_reversion",
            )
        created = []
        for index in range(6):
            bot = await bots.create_bot(engine, USER, RsiReversionBotCreate(
                name=f"Researched live RSI {index}", symbol="BTCUSDT", interval="15m",
                strategy="rsi_reversion", params=params, order_notional_usdt="10", venue="live",
                research_run_id=research_run_id, password=PASSWORD,
            ), redis=Redis())
            created.append(bot)
        assert all(bot.research and bot.research.approved for bot in created)
        async with engine.begin() as connection:
            await connection.execute(update(paper_bots).where(
                paper_bots.c.id.in_([bot.id for bot in created[:4]]),
            ).values(position_qty=Decimal("0.1"), state={}))
            first_intent_id, second_intent_id = uuid4(), uuid4()
            for intent_id, bot, created_at in (
                (first_intent_id, created[4], now - timedelta(seconds=1)),
                (second_intent_id, created[5], now),
            ):
                await connection.execute(insert(paper_bot_intents).values(
                    id=intent_id, bot_id=bot.id, exchange="binance", market="spot", symbol="BTCUSDT",
                    timeframe="15m", open_ts=now - timedelta(minutes=15), action="BUY", status="pending",
                    created_at=created_at,
                ))
            before = await live._live_bot_capital(connection, USER)
        await bots.execute_intents(engine, adapter=adapter)
        first = await _bot_state(engine, created[4].id, first_intent_id)
        second = await _bot_state(engine, created[5].id, second_intent_id)
        async with engine.connect() as connection:
            after = await live._live_bot_capital(connection, USER)
            state = await connection.scalar(select(paper_bots.c.state).where(paper_bots.c.id == created[4].id))
        quantity = first[2][0]["quantity"]
        top_of_band = Decimal("100") * (1 + live.MAX_PRICE_DEVIATION_PCT / 100)
        expected_quantity = (Decimal("10") / top_of_band).quantize(Decimal("0.00001"), rounding=ROUND_DOWN)
        return (
            before, first[0]["status"], first[0]["detail"], first[1], quantity, after, state,
            second[0]["status"], second[0]["detail"], second[1], second[2],
            quantity == expected_quantity, quantity * top_of_band <= Decimal("10"),
        )

    result = live_env.run(scenario)
    before, first_status, first_detail, first_position, quantity, after, state, second_status, second_detail, \
        second_position, second_orders, quantity_matches, worst_fill_within_entry = result
    assert before == Decimal("40")
    assert (first_status, first_detail) == ("placed", "exchange")
    assert first_position == quantity == Decimal("0.09523")
    assert after == Decimal("50") and state == {}
    assert (second_status, second_detail, second_position, second_orders) == ("rejected", "live_bot_capital", 0, [])
    assert quantity_matches and worst_fill_within_entry
    assert live_env.fake.posts == 1


def test_sandbox_selects_testnet_or_demo_and_nothing_else(monkeypatch):
    monkeypatch.setenv("QT_EXCHANGE_MODE", "testnet")
    monkeypatch.setenv("QT_BINANCE_TESTNET_API_KEY", "k")
    monkeypatch.setenv("QT_BINANCE_TESTNET_API_SECRET", "s")
    monkeypatch.delenv("QT_BINANCE_SANDBOX", raising=False)
    assert exchange.BinanceSpotAdapter.from_env(None)._base == "https://testnet.binance.vision"
    monkeypatch.setenv("QT_BINANCE_SANDBOX", "demo")
    assert exchange.BinanceSpotAdapter.from_env(None)._base == "https://demo-api.binance.com"
    monkeypatch.setenv("QT_BINANCE_SANDBOX", "live")
    with pytest.raises(ValueError):
        exchange.BinanceSpotAdapter.from_env(None)
    for url in ("https://xdemo-api.binance.com", "https://api.binance.com", "https://api.binance.us"):
        with pytest.raises(ValueError):
            exchange.BinanceSpotAdapter(None, "k", "s", url)


def test_filters_reject_bad_steps_ticks_and_notional():
    filters = exchange.parse_filters(FILTERS, "BTCUSDT")
    assert filters.violation(Decimal("0.1"), Decimal("100"), limit=True) is None
    assert filters.violation(Decimal("0.100001"), Decimal("100"), limit=True) == "filter_lot_size"
    assert filters.violation(Decimal("0.1"), Decimal("100.001"), limit=True) == "filter_price"
    assert filters.violation(Decimal("0.01"), Decimal("100"), limit=False) == "filter_notional"


def test_manual_order_submit_audit_carries_intervention_detail(env):
    async def scenario(engine, adapter):
        await live.update_risk(engine, Redis(), USER, settings())
        order = await live.place_order(engine, adapter, USER, market())
        async with engine.connect() as connection:
            details = (await connection.execute(
                select(audit_log.c.detail).where(
                    audit_log.c.username == USER,
                    audit_log.c.action == "order.submit",
                )
            )).scalars().all()
        return order.client_order_id, details

    client_order_id, details = env.run(scenario)
    assert details == [{
        "client_order_id": client_order_id,
        "reason": None,
        "initiator": "manual",
        "operator_reason": "operator manual live order submit",
        "evidence_window": "split_or_invalidate_per_ADR039",
        "symbol": "BTCUSDT",
        "side": "BUY",
        "type": "MARKET",
        "quantity": "0.1",
        "limit_price": None,
    }]


def test_orders_are_refused_until_enabled_with_the_password(env):
    async def scenario(engine, adapter):
        assert await detail(live.place_order(engine, adapter, USER, market())) == (409, "live_disabled")
        assert await detail(live.update_risk(engine, Redis(), USER, settings(password=None))) == (
            403, "password_confirmation_required")
        assert await detail(live.update_risk(engine, Redis(), USER, settings(password="wrong"))) == (
            403, "password_confirmation_required")
        assert (await live.update_risk(engine, Redis(), USER, settings())).live_enabled is True
        order = await live.place_order(engine, adapter, USER, market())
        async with engine.connect() as connection:
            fills = (await connection.execute(select(live_fills))).mappings().all()
            actions = (await connection.execute(select(audit_log.c.action).order_by(audit_log.c.id))).scalars().all()
        return order, fills, actions

    order, fills, actions = env.run(scenario)
    assert (order.status, order.mode, order.filled_quantity, order.exchange_order_id) == (
        "filled", "testnet", "0.10000000", 1001)
    assert order.client_order_id.startswith("qt-") and len(order.client_order_id) <= 36
    assert [(fill["trade_id"], fill["liquidity"]) for fill in fills] == [(7001, "taker")]
    assert actions == ["order.blocked", "risk.update", "order.submit"]
    assert env.fake.posts == 1


@pytest.mark.parametrize("halt", ["user", "global"])
def test_order_sent_during_halt_is_cancelled_immediately(env, halt):
    async def scenario(engine, adapter):
        await live.update_risk(engine, Redis(), USER, settings())
        send = adapter.place_order

        async def send_then_halt(**kwargs):
            remote = await send(**kwargs)
            async with engine.begin() as connection:
                if halt == "user":
                    await live._set_user_halt(connection, USER, "send_race")
                else:
                    await live._set_global_halt(connection, USER, "send_race")
            return remote

        adapter.place_order = send_then_halt
        order = await live.place_order(engine, adapter, USER, limit())
        remote_status = env.fake.orders[order.client_order_id]["status"]
        return order.status, remote_status, env.fake.cancels

    assert env.run(scenario) == ("cancelled", "CANCELED", 1)


def test_manual_order_idempotency_returns_existing_order_and_rejects_reuse(env):
    async def scenario(engine, adapter):
        await live.update_risk(engine, Redis(), USER, settings())
        request_id = uuid4()
        body = LiveOrderRequest(
            symbol="BTCUSDT", side="BUY", type="MARKET", quantity="0.1",
            client_request_id=request_id,
        )
        first = await live.place_order(engine, adapter, USER, body, order_id=request_id)
        retry = await live.place_order(engine, adapter, USER, body, order_id=request_id)
        changed = LiveOrderRequest(
            symbol="BTCUSDT", side="BUY", type="MARKET", quantity="0.2",
            client_request_id=request_id,
        )
        mismatch = await detail(live.place_order(engine, adapter, USER, changed, order_id=request_id))
        return first, retry, mismatch

    first, retry, mismatch = env.run(scenario)
    assert first.id == retry.id
    assert mismatch == (409, "idempotency_key_reused")
    assert env.fake.posts == 1


@pytest.mark.parametrize(
    ("status", "existing_symbol", "expected"),
    [
        ("pending_submit", "BTCUSDT", (503, "exchange_unavailable")),
        ("new", "BTCUSDT", (200, "new")),
        ("new", "ETHUSDT", (409, "idempotency_key_reused")),
    ],
)
def test_concurrent_manual_order_idempotency_uses_inserted_row(env, status, existing_symbol, expected):
    async def scenario(engine, adapter):
        await live.update_risk(engine, Redis(), USER, settings())
        request_id = uuid4()
        body = limit()
        original_balances = adapter.balances

        async def balances_with_concurrent_order():
            balances = await original_balances()
            async with engine.begin() as connection:
                await connection.execute(insert(live_orders).values(
                    id=request_id, username=USER, mode="testnet", client_order_id="qt-" + request_id.hex,
                    symbol=existing_symbol, side=body.side, type=body.type, quantity=Decimal(body.quantity),
                    limit_price=Decimal(body.limit_price), status=status,
                ))
            return balances

        adapter.balances = balances_with_concurrent_order
        try:
            order = await live.place_order(engine, adapter, USER, body, order_id=request_id)
            outcome = (200, order.status)
        except HTTPException as error:
            outcome = (error.status_code, error.detail)
        async with engine.connect() as connection:
            audit_count = await connection.scalar(select(func.count()).select_from(audit_log).where(
                audit_log.c.username == USER, audit_log.c.action == "order.submit",
            ))
        return outcome, audit_count

    assert env.run(scenario) == (expected, 0)
    assert env.fake.posts == 0


def test_paper_mode_never_reaches_the_exchange(env, monkeypatch):
    monkeypatch.setenv("QT_EXCHANGE_MODE", "paper")

    async def scenario(engine, adapter):
        return await detail(live.place_order(engine, adapter, USER, market()))

    assert env.run(scenario) == (409, "exchange_mode_paper")
    assert env.fake.posts == 0


def test_risk_limits_block_before_submission(env):
    async def scenario(engine, adapter):
        await live.update_risk(engine, Redis(), USER, settings(max_open_orders=2))
        results = [
            await detail(live.place_order(engine, adapter, USER, market("0.6"))),       # 60 > 50
            await detail(live.place_order(engine, adapter, USER, limit("90"))),         # 10% from mid
            await detail(live.place_order(engine, adapter, USER, market(side="SELL"))), # no BTC
            await detail(live.place_order(engine, adapter, USER, market("0.01"))),      # below min notional
        ]
        env.fake.balances["BTC"] = ["1.8", "0"]                                         # 180 held
        results.append(await detail(live.place_order(engine, adapter, USER, market("0.3"))))
        await live.update_risk(engine, Redis(), USER, settings(
            max_open_orders=2, max_position_notional_usdt="1000", max_total_exposure_usdt="190"))
        results.append(await detail(live.place_order(engine, adapter, USER, market("0.3"))))
        env.fake.balances["BTC"] = ["0", "0"]
        await live.place_order(engine, adapter, USER, limit())
        await live.place_order(engine, adapter, USER, limit())
        results.append(await detail(live.place_order(engine, adapter, USER, limit())))
        return results

    assert env.run(scenario) == [
        (409, "risk_order_notional"), (409, "risk_price_band"), (409, "insufficient_balance"),
        (409, "filter_notional"), (409, "risk_position_limit"), (409, "risk_total_exposure"),
        (409, "risk_open_orders"),
    ]
    assert env.fake.posts == 2


def test_buy_fails_closed_when_a_positive_holding_has_a_stale_mark(env, monkeypatch):
    async def scenario(engine, adapter):
        await live.update_risk(engine, Redis(), USER, settings())
        env.fake.balances["BTC"] = ["1", "0"]
        env.fake.balances["ETH"] = ["1", "0"]

        async def marks(_connection, symbol):
            age = timedelta(hours=1) if symbol in {"ETHUSDT", "BNBUSDT"} else timedelta(0)
            return SimpleNamespace(close=Decimal("100"), open_ts=datetime.now(timezone.utc) - age)

        monkeypatch.setattr(trading, "_latest_candle", marks)
        _, zero_equity, zero_missing = await live._holdings(None, {
            "USDT": {"free": Decimal("1000"), "locked": Decimal("0")},
            "BNB": {"free": Decimal("0"), "locked": Decimal("0")},
        }, now=datetime.now(timezone.utc))
        blocked = await detail(live.place_order(engine, adapter, USER, market()))
        sale = await live.place_order(engine, adapter, USER, market("0.1", side="SELL"))
        async with engine.connect() as connection:
            baselines = await connection.scalar(select(func.count()).select_from(live_equity_snapshots))
            audit_detail = await connection.scalar(select(audit_log.c.detail).where(
                audit_log.c.action == "order.blocked", audit_log.c.detail["reason"].astext == "price_unavailable",
            ))
        return blocked, sale.status, baselines, zero_equity, zero_missing, audit_detail["missing_price_assets"]

    assert env.run(scenario) == ((409, "price_unavailable"), "filled", 0, Decimal("1000"), (), ["ETH"])
    assert env.fake.posts == 1


def test_buy_fails_closed_when_an_open_market_buy_has_a_stale_mark(env, monkeypatch):
    async def scenario(engine, adapter):
        await live.update_risk(engine, Redis(), USER, settings())

        async def marks(_connection, symbol):
            age = timedelta(hours=1) if symbol == "ETHUSDT" else timedelta(0)
            return SimpleNamespace(close=Decimal("100"), open_ts=datetime.now(timezone.utc) - age)

        monkeypatch.setattr(trading, "_latest_candle", marks)
        order_id = uuid4()
        async with engine.begin() as connection:
            await connection.execute(insert(live_orders).values(
                id=order_id, username=USER, mode="testnet", client_order_id="qt-" + order_id.hex,
                symbol="ETHUSDT", side="BUY", type="MARKET", quantity=Decimal("0.1"), status="new",
            ))
        blocked = await detail(live.place_order(engine, adapter, USER, market()))
        async with engine.connect() as connection:
            audit_detail = await connection.scalar(select(audit_log.c.detail).where(
                audit_log.c.action == "order.blocked", audit_log.c.detail["reason"].astext == "price_unavailable",
            ))
        return blocked, audit_detail["missing_price_assets"]

    assert env.run(scenario) == ((409, "price_unavailable"), ["ETH"])
    assert env.fake.posts == 0


def test_daily_loss_limit_blocks_new_buys(env):
    async def scenario(engine, adapter):
        await live.update_risk(engine, Redis(), USER, settings())
        await live.place_order(engine, adapter, USER, limit())      # snapshots 1000 USDT for the day
        env.fake.balances["USDT"] = ["940", "0"]
        return await detail(live.place_order(engine, adapter, USER, limit()))

    assert env.run(scenario) == (409, "risk_daily_loss")


def test_user_kill_switch_cancels_exchange_orders_and_blocks_new_ones(env):
    async def scenario(engine, adapter):
        await live.update_risk(engine, Redis(), USER, settings())
        order = await live.place_order(engine, adapter, USER, limit())
        halted = await live.halt_user(engine, adapter, USER)
        blocked = await detail(live.place_order(engine, adapter, USER, limit()))
        await live.resume_user(engine, Redis(), USER, settings().password)
        again = await live.place_order(engine, adapter, USER, limit())
        cancelled = await live.cancel_order(engine, adapter, USER, again.id)
        return order, halted, blocked, cancelled

    order, halted, blocked, cancelled = env.run(scenario)
    assert (halted.halted, halted.halt_reason, halted.cancelled_orders, halted.failed_cancels) == (
        True, "manual", 1, 0)
    assert env.fake.orders[order.client_order_id]["status"] == "CANCELED"
    assert blocked == (409, "risk_halted")
    assert cancelled.status == "cancelled"


def test_cancel_that_finds_an_already_filled_order_is_not_counted_or_audited(env, monkeypatch):
    async def scenario(engine, adapter):
        await live.update_risk(engine, Redis(), USER, settings())
        manual = await live.place_order(engine, adapter, USER, limit())

        async def cancel_unknown(*_args, **_kwargs):
            raise exchange.ExchangeError(400, exchange.UNKNOWN_ORDER, "Unknown order sent.")

        async def get_filled(_symbol, client_order_id):
            return env.fake.orders[client_order_id] | {
                "status": "FILLED", "executedQty": "0.1", "cummulativeQuoteQty": "9.9",
            }

        monkeypatch.setattr(adapter, "cancel_order", cancel_unknown)
        monkeypatch.setattr(adapter, "get_order", get_filled)
        direct = await live.cancel_order(engine, adapter, USER, manual.id)
        resting = await live.place_order(engine, adapter, USER, limit())
        halted = await live.halt_user(engine, adapter, USER)
        async with engine.connect() as connection:
            audits = (await connection.execute(select(audit_log.c.id).where(
                audit_log.c.username == USER,
                audit_log.c.action == "order.cancel",
            ))).scalars().all()
        return direct.status, halted.cancelled_orders, halted.failed_cancels, len(audits), resting.status

    assert env.run(scenario) == ("filled", 0, 0, 0, "new")


def test_cancel_that_leaves_the_exchange_order_active_counts_as_failed(env, monkeypatch):
    async def scenario(engine, adapter):
        await live.update_risk(engine, Redis(), USER, settings())
        order = await live.place_order(engine, adapter, USER, limit())

        async def cancel_unknown(*_args, **_kwargs):
            raise exchange.ExchangeError(400, exchange.UNKNOWN_ORDER, "Unknown order sent.")

        async def get_active(_symbol, client_order_id):
            return env.fake.orders[client_order_id]

        monkeypatch.setattr(adapter, "cancel_order", cancel_unknown)
        monkeypatch.setattr(adapter, "get_order", get_active)
        direct = await detail(live.cancel_order(engine, adapter, USER, order.id))
        halted = await live.halt_user(engine, adapter, USER)
        async with engine.connect() as connection:
            audits = (await connection.execute(select(audit_log.c.id).where(
                audit_log.c.username == USER,
                audit_log.c.action == "order.cancel",
            ))).scalars().all()
        return direct, halted.cancelled_orders, halted.failed_cancels, len(audits)

    assert env.run(scenario) == ((503, "exchange_unavailable"), 0, 1, 0)


def test_cancel_missing_an_acknowledged_order_counts_as_failed(env, monkeypatch):
    async def scenario(engine, adapter):
        await live.update_risk(engine, Redis(), USER, settings())
        order = await live.place_order(engine, adapter, USER, limit())

        async def cancel_unknown(*_args, **_kwargs):
            raise exchange.ExchangeError(400, exchange.UNKNOWN_ORDER, "Unknown order sent.")

        async def get_missing(*_args, **_kwargs):
            return None

        monkeypatch.setattr(adapter, "cancel_order", cancel_unknown)
        monkeypatch.setattr(adapter, "get_order", get_missing)
        direct = await detail(live.cancel_order(engine, adapter, USER, order.id))
        halted = await live.halt_user(engine, adapter, USER)
        async with engine.connect() as connection:
            audits = (await connection.execute(select(audit_log.c.id).where(
                audit_log.c.username == USER,
                audit_log.c.action == "order.cancel",
            ))).scalars().all()
            mirror = (await connection.execute(select(live_orders.c.status).where(
                live_orders.c.id == order.id,
            ))).scalar_one()
        return direct, halted.cancelled_orders, halted.failed_cancels, len(audits), mirror

    assert env.run(scenario) == ((503, "exchange_unavailable"), 0, 1, 0, "new")


def test_live_and_global_resume_require_password_confirmation(env):
    async def scenario(engine, _adapter):
        async with engine.begin() as connection:
            await live._settings(connection, USER)
            await live._set_user_halt(connection, USER, "test")
        user_missing = await detail(live.resume_user(engine, Redis(), USER, None))
        user_resumed = await live.resume_user(engine, Redis(), USER, settings().password)
        async with engine.begin() as connection:
            await live._set_global_halt(connection, USER, "test")
        global_missing = await detail(live.resume_global(engine, Redis(), USER, None))
        global_resumed = await live.resume_global(engine, Redis(), USER, settings().password)
        return user_missing, user_resumed.halted, global_missing, global_resumed.global_halt

    assert env.run(scenario) == (
        (403, "password_confirmation_required"), False,
        (403, "password_confirmation_required"), False,
    )


def test_repeated_user_resume_is_not_a_new_intervention(env):
    async def scenario(engine, _adapter):
        clean = await live.resume_user(engine, Redis(), USER, settings().password)
        async with engine.begin() as connection:
            await live._set_user_halt(connection, USER, "test")
        resumed = await live.resume_user(engine, Redis(), USER, settings().password)
        repeated = await live.resume_user(engine, Redis(), USER, settings().password)
        async with engine.connect() as connection:
            audits = (await connection.execute(select(audit_log.c.id).where(
                audit_log.c.username == USER,
                audit_log.c.action == "risk.resume",
            ))).scalars().all()
        return clean.halted, resumed.halted, repeated.halted, len(audits)

    assert env.run(scenario) == (False, False, False, 1)


def test_user_resume_clears_credential_failures_without_a_halt(env):
    async def scenario(engine, _adapter):
        async with engine.begin() as connection:
            await live._settings(connection, USER)
            await connection.execute(insert(exchange_credentials).values(
                username=USER, sandbox=exchange.sandbox(), api_key=b"key", api_secret=b"secret",
                key_hint="hint", failures=2,
            ))
        resumed = await live.resume_user(engine, Redis(), USER, settings().password)
        repeated = await live.resume_user(engine, Redis(), USER, settings().password)
        async with engine.connect() as connection:
            failures = await connection.scalar(select(exchange_credentials.c.failures).where(
                exchange_credentials.c.username == USER,
            ))
            audits = (await connection.execute(select(audit_log.c.id).where(
                audit_log.c.username == USER,
                audit_log.c.action == "risk.resume",
            ))).scalars().all()
        return resumed.halted, repeated.halted, failures, len(audits)

    assert env.run(scenario) == (False, False, 0, 1)


def test_repeated_global_resume_is_not_a_new_intervention(env):
    async def scenario(engine, _adapter):
        clean = await live.resume_global(engine, Redis(), USER, settings().password)
        async with engine.begin() as connection:
            await live._set_global_halt(connection, USER, "test")
        resumed = await live.resume_global(engine, Redis(), USER, settings().password)
        repeated = await live.resume_global(engine, Redis(), USER, settings().password)
        async with engine.connect() as connection:
            audits = (await connection.execute(select(audit_log.c.id).where(
                audit_log.c.action == "controls.global_resume",
            ))).scalars().all()
        return clean.global_halt, resumed.global_halt, repeated.global_halt, len(audits)

    assert env.run(scenario) == (False, False, False, 1)


@pytest.mark.parametrize("field", [
    "max_order_notional_usdt", "max_position_notional_usdt", "max_total_exposure_usdt",
    "max_open_orders", "daily_loss_limit_usdt",
])
def test_increasing_each_live_risk_limit_requires_password(env, field):
    async def scenario(engine, _adapter):
        async with engine.begin() as connection:
            await live._settings(connection, USER, lock=True)
            await connection.execute(update(live_risk_settings).where(
                live_risk_settings.c.username == USER,
            ).values(
                live_enabled=False,
                max_order_notional_usdt=10, max_position_notional_usdt=10,
                max_total_exposure_usdt=10, max_open_orders=1, daily_loss_limit_usdt=10,
            ))
        values = {
            "live_enabled": False, "max_order_notional_usdt": "10",
            "max_position_notional_usdt": "10", "max_total_exposure_usdt": "10",
            "max_open_orders": 1, "daily_loss_limit_usdt": "10",
        }
        target = "11" if field != "max_open_orders" else 2
        missing = await detail(live.update_risk(
            engine, Redis(), USER, LiveRiskSettingsUpdate(**(values | {field: target})),
        ))
        accepted = await live.update_risk(
            engine, Redis(), USER,
            LiveRiskSettingsUpdate(**(values | {field: target, "password": PASSWORD})),
        )
        accepted_value = getattr(accepted, field)
        return missing, accepted_value if field == "max_open_orders" else Decimal(accepted_value)

    expected = 2 if field == "max_open_orders" else Decimal("11")
    assert env.run(scenario) == ((403, "password_confirmation_required"), expected)


def test_global_kill_switch_blocks_exchange_and_paper_orders(env):
    async def scenario(engine, adapter):
        await live.update_risk(engine, Redis(), USER, settings())
        await live.place_order(engine, adapter, USER, limit())
        halted = await live.halt_global(engine, adapter, USER)
        blocked = await detail(live.place_order(engine, adapter, USER, limit()))
        paper = await detail(trading.create_order(engine, USER, PaperOrderRequest(
            symbol="BTCUSDT", side="BUY", type="LIMIT", quantity="1", limit_price="100",
        ), NoBooks()))
        resumed = await live.resume_global(engine, Redis(), USER, settings().password)
        return halted, blocked, paper, resumed

    halted, blocked, paper, resumed = env.run(scenario)
    assert (halted.global_halt, halted.cancelled_orders) == (True, 1)
    assert blocked == (409, "global_halt") and paper == (409, "global_halt")
    assert resumed.global_halt is False


def test_a_timed_out_submission_is_recovered_by_client_order_id_without_resubmitting(env):
    async def scenario(engine, adapter):
        await live.update_risk(engine, Redis(), USER, settings())
        env.fake.fail_next_post = True
        pending = await live.place_order(engine, adapter, USER, market())
        breaks = await live.reconcile(engine, adapter)
        return pending, breaks, (await live.list_orders(engine, USER)).orders[0]

    pending, breaks, order = env.run(scenario)
    assert pending.status == "pending_submit"
    assert (breaks, order.status, order.filled_quantity, env.fake.posts) == (0, "filled", "0.10000000", 1)


def test_an_order_that_never_reached_the_exchange_is_closed_after_the_grace_period(env):
    async def scenario(engine, adapter):
        await live.update_risk(engine, Redis(), USER, settings())
        env.fake.fail_next_post = True
        pending = await live.place_order(engine, adapter, USER, market())
        del env.fake.orders[pending.client_order_id]
        assert await live.reconcile(engine, adapter) == 0
        first = (await live.list_orders(engine, USER)).orders[0].status
        async with engine.begin() as connection:
            await connection.execute(update(live_orders).values(
                created_at=datetime.now(timezone.utc) - timedelta(minutes=2)))
        assert await live.reconcile(engine, adapter) == 0
        return first, (await live.list_orders(engine, USER)).orders[0]

    first, order = env.run(scenario)
    assert first == "pending_submit"
    assert (order.status, order.reject_reason) == ("rejected", "not_submitted")


def test_reconciliation_breaks_halt_trading_until_resolved(env):
    async def scenario(engine, adapter):
        await live.update_risk(engine, Redis(), USER, settings())
        order = await live.place_order(engine, adapter, USER, limit())
        del env.fake.orders[order.client_order_id]
        env.fake.orders["manual"] = {
            "symbol": "BTCUSDT", "orderId": 55, "side": "BUY", "clientOrderId": "manual",
            "status": "NEW", "executedQty": "0", "cummulativeQuoteQty": "0",
        }
        first = await live.reconcile(engine, adapter)
        second = await live.reconcile(engine, adapter)
        status = await live.get_status(engine, USER)
        blocked = await detail(live.resume_global(engine, Redis(), USER, settings().password))
        breaks = (await live.list_breaks(engine)).breaks
        for item in breaks:
            await live.resolve_break(engine, USER, item.id)
        await live.resume_global(engine, Redis(), USER, settings().password)
        await live.resume_user(engine, Redis(), USER, settings().password)
        return first, second, status, blocked, sorted(item.kind for item in breaks), await live.get_status(engine, USER)

    first, second, status, blocked, kinds, after = env.run(scenario)
    assert (first, second) == (2, 0)
    assert kinds == ["missing_exchange_order", "unknown_exchange_order"]
    assert (status.risk.halted, status.risk.halt_reason, status.controls.global_halt, status.open_breaks) == (
        True, "reconciliation_missing_exchange_order", True, 2)
    assert blocked == (409, "open_reconciliation_breaks")
    assert (after.risk.halted, after.controls.global_halt, after.open_breaks) == (False, False, 0)
    assert after.reconciled_at is not None


async def _wait_for_lock(connection, blocker_pid: int) -> bool:
    for _ in range(1000):
        waiting = await connection.scalar(text(
            "SELECT 1 FROM pg_stat_activity "
            "WHERE datname = current_database() "
            "AND pid <> pg_backend_pid() "
            "AND :blocker_pid = ANY(pg_blocking_pids(pid)) "
            "LIMIT 1"
        ), {"blocker_pid": blocker_pid})
        if waiting:
            return True
        await asyncio.sleep(0.01)
    return False


def test_global_resume_rechecks_breaks_after_winning_the_halt_lock(env, monkeypatch):
    async def scenario(engine, _adapter):
        async def confirmed(*_args, **_kwargs):
            pass

        monkeypatch.setattr(live, "_confirm_password", confirmed)
        locked = asyncio.Event()
        allow_commit = asyncio.Event()

        async with engine.begin() as connection:
            await connection.execute(update(trading_controls).values(
                global_halt=True, exchange_halt=False, adapter_failures=0,
            ))

        breaking_pid = None

        async def breaking():
            nonlocal breaking_pid
            async with engine.begin() as connection:
                breaking_pid = await connection.scalar(text("SELECT pg_backend_pid()"))
                assert await live._record_break(
                    connection, None, "missing_exchange_order", f"race-{uuid4()}",
                )
                locked.set()
                await allow_commit.wait()

        breaking_task = asyncio.create_task(breaking())
        await asyncio.wait_for(locked.wait(), 5)
        resume_task = asyncio.create_task(detail(live.resume_global(engine, Redis(), USER, settings().password)))
        async with engine.connect() as connection:
            assert await _wait_for_lock(connection, breaking_pid)
        allow_commit.set()
        blocked = await asyncio.wait_for(resume_task, 5)
        await asyncio.wait_for(breaking_task, 5)
        status = await live.get_status(engine, USER)
        return blocked, status.controls.global_halt, status.open_breaks

    assert env.run(scenario) == ((409, "open_reconciliation_breaks"), True, 1)


def test_user_resume_rechecks_breaks_after_winning_the_halt_locks(env, monkeypatch):
    async def scenario(engine, _adapter):
        async def confirmed(*_args, **_kwargs):
            pass

        monkeypatch.setattr(live, "_confirm_password", confirmed)
        await live.update_risk(engine, Redis(), USER, settings())
        async with engine.begin() as connection:
            await connection.execute(update(live_risk_settings).where(
                live_risk_settings.c.username == USER,
            ).values(halted=True))
        locked = asyncio.Event()
        allow_commit = asyncio.Event()

        breaking_pid = None

        async def breaking():
            nonlocal breaking_pid
            async with engine.begin() as connection:
                breaking_pid = await connection.scalar(text("SELECT pg_backend_pid()"))
                assert await live._record_break(
                    connection, USER, "missing_exchange_order", f"race-{uuid4()}",
                )
                locked.set()
                await allow_commit.wait()

        breaking_task = asyncio.create_task(breaking())
        await asyncio.wait_for(locked.wait(), 5)
        resume_task = asyncio.create_task(detail(live.resume_user(engine, Redis(), USER, settings().password)))
        async with engine.connect() as connection:
            assert await _wait_for_lock(connection, breaking_pid)
        allow_commit.set()
        blocked = await asyncio.wait_for(resume_task, 5)
        await asyncio.wait_for(breaking_task, 5)
        status = await live.get_status(engine, USER)
        return blocked, status.risk.halted, status.open_breaks

    assert env.run(scenario) == ((409, "open_reconciliation_breaks"), True, 1)


def test_repeated_adapter_failures_halt_exchange_orders_but_not_paper(env):
    async def scenario(engine, adapter):
        await live.update_risk(engine, Redis(), USER, settings())
        env.fake.down = True
        for _ in range(live.MAX_ADAPTER_FAILURES):
            await live.reconcile(engine, adapter)
        env.fake.down = False
        halted = (await live.get_status(engine, USER)).controls
        blocked = await detail(live.place_order(engine, adapter, USER, limit()))
        paper = await trading.create_order(engine, USER, PaperOrderRequest(
            symbol="BTCUSDT", side="BUY", type="LIMIT", quantity="1", limit_price="100",
        ), NoBooks())
        resumed = await live.resume_global(engine, Redis(), USER, settings().password)
        placed = await live.place_order(engine, adapter, USER, limit())
        return halted, blocked, paper, resumed, placed

    halted, blocked, paper, resumed, placed = env.run(scenario)
    assert (halted.global_halt, halted.exchange_halt) == (False, True)
    assert blocked == (409, "exchange_halt")
    assert paper.status == "open"
    assert (resumed.global_halt, resumed.exchange_halt) == (False, False)
    assert placed.status == "new"


def test_fill_sync_adapter_failures_accumulate_until_the_exchange_halt(env):
    async def scenario(engine, adapter):
        await live.update_risk(engine, Redis(), USER, settings())
        order = await live.place_order(engine, adapter, USER, market())
        async with engine.begin() as connection:
            await connection.execute(delete(live_fills).where(live_fills.c.order_id == order.id))

        async def unavailable_trades(_symbol, _order_id):
            raise exchange.ExchangeUnavailable("trade read unavailable")

        adapter.my_trades = unavailable_trades
        states = []
        for _ in range(live.MAX_ADAPTER_FAILURES):
            await live.reconcile(engine, adapter)
            async with engine.connect() as connection:
                states.append(tuple((await connection.execute(select(
                    trading_controls.c.adapter_failures, trading_controls.c.exchange_halt,
                ))).one()))
        async with engine.connect() as connection:
            reconciled_at = await connection.scalar(select(trading_controls.c.reconciled_at))
        return states, reconciled_at

    states, reconciled_at = env.run(scenario)
    assert states == [
        (count, count == live.MAX_ADAPTER_FAILURES) for count in range(1, live.MAX_ADAPTER_FAILURES + 1)
    ]
    assert reconciled_at is None


def test_sandbox_switch_waits_for_open_orders_and_resets_the_day_baseline(env, monkeypatch):
    async def scenario(engine, adapter):
        await live.update_risk(engine, Redis(), USER, settings())
        order = await live.place_order(engine, adapter, USER, limit())
        monkeypatch.setenv("QT_BINANCE_SANDBOX", "demo")
        env.fake.orders.clear()
        env.fake.balances["USDT"] = ["400", "0"]                                        # the other account
        await live.reconcile(engine, adapter)
        blocked = await detail(live.place_order(engine, adapter, USER, limit()))
        uncancelled = await detail(live.cancel_order(engine, adapter, USER, order.id))
        swept = await live._cancel_all(engine, adapter, None)
        async with engine.connect() as connection:
            held = await connection.scalar(select(live_orders.c.status).where(live_orders.c.id == order.id))
        async with engine.begin() as connection:
            await connection.execute(update(live_orders).values(status="cancelled"))
        await live.reconcile(engine, adapter)
        async with engine.connect() as connection:
            baselines = dict((await connection.execute(
                select(live_equity_snapshots.c.sandbox, live_equity_snapshots.c.equity_usdt)
            )).all())
            bound = await connection.scalar(select(trading_controls.c.sandbox))
        return (blocked, uncancelled, swept), held, baselines, bound, (await live.list_breaks(engine)).breaks

    refused, held, baselines, bound, breaks = env.run(scenario)
    assert refused == ((409, "sandbox_switch_pending"), (409, "sandbox_switch_pending"), (0, 1))
    assert held == "new" and breaks == []
    assert baselines == {"testnet": Decimal("1000"), "demo": Decimal("400")} and bound == "demo"


def test_password_confirmation_is_throttled(env):
    async def scenario(engine, adapter):
        redis = Redis()
        for _ in range(live.CONFIRM_LIMIT):
            await detail(live.update_risk(engine, redis, USER, settings(password="wrong")))
        return await detail(live.update_risk(engine, redis, USER, settings()))

    assert env.run(scenario) == (429, "order_rate_limited")


def test_a_partial_fill_cancelled_later_keeps_its_trades(env):
    async def scenario(engine, adapter):
        await live.update_risk(engine, Redis(), USER, settings())
        order = await live.place_order(engine, adapter, USER, limit())
        remote = env.fake.orders[order.client_order_id]
        remote |= {"status": "PARTIALLY_FILLED", "executedQty": "0.04", "cummulativeQuoteQty": "3.96"}
        env.fake.trades.append({
            "id": 9001, "orderId": remote["orderId"], "price": "99", "qty": "0.04",
            "commission": "0", "commissionAsset": "BTC", "isMaker": True, "time": 1_700_000_000_000,
        })
        cancelled = await live.cancel_order(engine, adapter, USER, order.id)
        async with engine.connect() as connection:
            fills = (await connection.execute(select(live_fills.c.trade_id, live_fills.c.liquidity))).all()
        return cancelled, [tuple(fill) for fill in fills], await live.reconcile(engine, adapter)

    cancelled, fills, breaks = env.run(scenario)
    assert (cancelled.status, cancelled.filled_quantity) == ("cancelled", "0.04000000")
    assert fills == [(9001, "maker")] and breaks == 0


def test_reconcile_cancels_orders_resting_under_a_halt_and_fixes_the_day_baseline(env):
    async def scenario(engine, adapter):
        await live.update_risk(engine, Redis(), USER, settings())
        order = await live.place_order(engine, adapter, USER, limit())
        async with engine.begin() as connection:
            await connection.execute(delete(live_equity_snapshots))
            await live._set_user_halt(connection, USER, "test")
        await live.reconcile(engine, adapter)
        async with engine.connect() as connection:
            baseline = await connection.scalar(select(live_equity_snapshots.c.equity_usdt))
        return (await live.list_orders(engine, USER)).orders[0].status, baseline, order

    status, baseline, order = env.run(scenario)
    assert (status, baseline) == ("cancelled", Decimal("1000"))
    assert env.fake.orders[order.client_order_id]["status"] == "CANCELED"


def test_repeated_user_halt_only_audits_the_transition(env):
    async def scenario(engine, adapter):
        async with engine.begin() as connection:
            await live._set_user_halt(connection, USER, "first")
            first_count = await connection.scalar(
                select(func.count()).select_from(audit_log).where(
                    audit_log.c.username == USER, audit_log.c.action == "risk.halt",
                )
            )
        async with engine.begin() as connection:
            await live._set_user_halt(connection, USER, "repeated")
            repeated_count = await connection.scalar(
                select(func.count()).select_from(audit_log).where(
                    audit_log.c.username == USER, audit_log.c.action == "risk.halt",
                )
            )
            audit_ids = (await connection.execute(
                select(audit_log.c.id).where(
                    audit_log.c.username == USER, audit_log.c.action == "risk.halt",
                )
            )).scalars().all()
            await connection.execute(delete(audit_log).where(audit_log.c.id.in_(audit_ids)))
        return first_count, repeated_count

    assert env.run(scenario) == (1, 1)


def test_market_sell_is_valued_at_the_reference_price_and_stale_prices_delay_the_baseline(env, monkeypatch):
    async def scenario(engine, adapter):
        await live.update_risk(engine, Redis(), USER, settings())
        env.fake.balances["BTC"] = ["1", "0"]
        blocked = await detail(live.place_order(engine, adapter, USER, market("0.52", side="SELL")))  # 52 > 50

        async def stale(_connection, _symbol):
            return SimpleNamespace(close=Decimal("1"), open_ts=datetime.now(timezone.utc) - timedelta(hours=1))

        async with engine.begin() as connection:
            await connection.execute(delete(live_equity_snapshots))
        monkeypatch.setattr(trading, "_latest_candle", stale)
        await live.reconcile(engine, adapter)
        async with engine.connect() as connection:
            return blocked, await connection.scalar(select(live_equity_snapshots.c.equity_usdt))

    assert env.run(scenario) == ((409, "risk_order_notional"), None)


def test_market_orders_are_sent_as_ioc_limits_inside_the_price_band(env):
    async def scenario(engine, adapter):
        await live.update_risk(engine, Redis(), USER, settings())
        await live.place_order(engine, adapter, USER, market())

    seen = []
    handler = env.fake.handler

    def spy(request):
        if request.method == "POST":
            seen.append(dict(parse_qsl(request.url.query.decode())))
        return handler(request)

    env.fake.handler = spy
    env.run(scenario)
    assert [(p["type"], p["timeInForce"], p["price"]) for p in seen] == [("LIMIT", "IOC", "105.00")]


async def _approved_research_run(connection, params, *, now=None, strategy="sma_cross", sharpe="1.2", efficiency="0.8",
                                 profitable_folds=4, fills=3, fee_rate="0.001", slippage_bps="5",
                                 created_at=None, test_end=None):
    now = now or datetime.now(timezone.utc)
    run_id = uuid4()
    fold = {
        "params": params, "test_end": int((test_end or now).timestamp()),
        "out_of_sample": {"fills": fills},
    }
    await connection.execute(insert(backtests).values(
        id=run_id, username=USER, status="succeeded", created_at=created_at or now,
        request={
            "symbol": "BTCUSDT", "interval": "15m", "strategy": strategy,
            "fee_rate": fee_rate, "slippage_bps": slippage_bps,
        },
        result={
            "walk_forward": {
                "folds": [fold, fold, fold, fold], "out_of_sample_sharpe": sharpe,
                "efficiency": efficiency, "profitable_folds": profitable_folds,
            },
            "robustness": {"trials": 6, "deflated_sharpe": "0.6000"},
        },
    ))
    return run_id


def _exchange_bot(action="BUY", position="0", *, state=None):
    async def create(engine):
        bot_id, intent_id, now = uuid4(), uuid4(), datetime.now(timezone.utc)
        async with engine.begin() as connection:
            research_run_id = await _approved_research_run(connection, {"fast": 5, "slow": 20}, now=now)
            await connection.execute(insert(paper_bots).values(
                id=bot_id, username=USER, name="Sandbox bot", symbol="BTCUSDT", interval="15m",
                strategy="sma_cross", params={"fast": 5, "slow": 20}, order_notional_usdt=Decimal("20"),
                status="running", position_qty=Decimal(position), venue="exchange", state=state or {},
                research_run_id=research_run_id,
            ))
            await connection.execute(insert(paper_bot_intents).values(
                id=intent_id, bot_id=bot_id, exchange="binance", market="spot", symbol="BTCUSDT",
                timeframe="15m", open_ts=now - timedelta(minutes=15), action=action, status="pending",
            ))
        return bot_id, intent_id
    return create


async def _bot_state(engine, bot_id, intent_id):
    async with engine.connect() as connection:
        intent = (await connection.execute(
            select(paper_bot_intents).where(paper_bot_intents.c.id == intent_id)
        )).mappings().one()
        position = await connection.scalar(select(paper_bots.c.position_qty).where(paper_bots.c.id == bot_id))
        orders = (await connection.execute(
            select(live_orders).where(live_orders.c.bot_id == bot_id)
        )).mappings().all()
        paper = await connection.scalar(select(func.count()).select_from(paper_trade_orders))
    return intent, Decimal(position), orders, paper


async def _seed_bot_candles(connection, closes, latest_open):
    interval = timedelta(minutes=15)
    first_open = latest_open - interval * (len(closes) - 1)
    rows = []
    for index, close in enumerate(closes):
        price = Decimal(str(close))
        rows.append({
            "exchange": market_data.EXCHANGE, "market": market_data.MARKET, "symbol": "BTCUSDT", "timeframe": "15m",
            "open_ts": first_open + interval * index, "open": price, "high": price, "low": price, "close": price,
            "volume": Decimal("1"), "is_closed": True, "signal": 0,
        })
    await connection.execute(insert(candles), rows)


async def _bot_snapshot(engine, bot_id):
    async with engine.connect() as connection:
        bot = (await connection.execute(
            select(paper_bots.c.position_qty, paper_bots.c.state).where(paper_bots.c.id == bot_id)
        )).mappings().one()
        intents = (await connection.execute(
            select(paper_bot_intents).where(paper_bot_intents.c.bot_id == bot_id)
            .order_by(paper_bot_intents.c.open_ts)
        )).mappings().all()
    return Decimal(bot["position_qty"]), bot["state"], intents


def test_exchange_bot_intent_places_one_sandbox_order_through_the_risk_gate(env):
    async def scenario(engine, adapter):
        bot_id, intent_id = await _exchange_bot()(engine)
        # Exchange orders are off by default: the bot is refused like any other order.
        assert await bots.execute_intents(engine, adapter=adapter) == 0
        intent, position, orders, _ = await _bot_state(engine, bot_id, intent_id)
        assert (intent["status"], intent["detail"], position, orders) == ("rejected", "live_disabled", 0, [])

        await live.update_risk(engine, Redis(), USER, settings())
        bot_id, intent_id = await _exchange_bot()(engine)
        assert await bots.execute_intents(engine, adapter=adapter) == 1
        intent, position, orders, paper = await _bot_state(engine, bot_id, intent_id)
        assert (intent["status"], position, paper) == ("placed", Decimal("0.2"), 0)
        assert [(o["id"], o["side"], o["type"], o["status"]) for o in orders] == [
            (intent_id, "BUY", "MARKET", "filled"),
        ]
        return bot_id

    env.run(scenario)
    assert env.fake.posts == 1


def test_exchange_bot_does_not_resubmit_after_an_unknown_outcome(env):
    async def scenario(engine, adapter):
        await live.update_risk(engine, Redis(), USER, settings())
        bot_id, intent_id = await _exchange_bot()(engine)
        env.fake.fail_next_post = True
        assert await bots.execute_intents(engine, adapter=adapter) == 0
        intent, position, orders, _ = await _bot_state(engine, bot_id, intent_id)
        assert (intent["status"], position, orders[0]["status"]) == ("pending", 0, "pending_submit")

        # Still unknown: the retry must not send a second order.
        assert await bots.execute_intents(engine, adapter=adapter) == 0
        assert env.fake.posts == 1

        await live.reconcile(engine, adapter)
        assert await bots.execute_intents(engine, adapter=adapter) == 1
        intent, position, orders, _ = await _bot_state(engine, bot_id, intent_id)
        assert (intent["status"], position, len(orders)) == ("placed", Decimal("0.2"), 1)

    env.run(scenario)
    assert env.fake.posts == 1


def test_exchange_bot_books_a_timed_out_fill_after_the_bot_stopped(env):
    async def scenario(engine, adapter):
        await live.update_risk(engine, Redis(), USER, settings())
        bot_id, intent_id = await _exchange_bot()(engine)
        env.fake.fail_next_post = True
        assert await bots.execute_intents(engine, adapter=adapter) == 0
        await bots.set_bot_status(engine, USER, bot_id, "stopped")
        await live.reconcile(engine, adapter)
        assert await bots.execute_intents(engine, adapter=adapter) == 1
        intent, position, *_ = await _bot_state(engine, bot_id, intent_id)
        assert (intent["status"], position) == ("placed", Decimal("0.2"))

    env.run(scenario)
    assert env.fake.posts == 1


def test_exchange_bot_books_a_timed_out_sell_after_the_balance_is_gone(env):
    async def scenario(engine, adapter):
        await live.update_risk(engine, Redis(), USER, settings())
        env.fake.balances["BTC"] = ["0.2", "0"]
        bot_id, intent_id = await _exchange_bot("SELL", "0.2")(engine)
        env.fake.fail_next_post = True
        assert await bots.execute_intents(engine, adapter=adapter) == 0
        env.fake.balances["BTC"] = ["0", "0"]
        await live.reconcile(engine, adapter)
        assert await bots.execute_intents(engine, adapter=adapter) == 1
        intent, position, orders, _ = await _bot_state(engine, bot_id, intent_id)
        assert (intent["status"], position, orders[0]["status"]) == ("placed", 0, "filled")

    env.run(scenario)


def test_exchange_bot_waits_for_an_unknown_order_before_acting_again(env):
    async def scenario(engine, adapter):
        await live.update_risk(engine, Redis(), USER, settings())
        env.fake.balances["BTC"] = ["0.2", "0"]
        bot_id, first = await _exchange_bot("SELL", "0.2")(engine)
        env.fake.fail_next_post = True
        assert await bots.execute_intents(engine, adapter=adapter) == 0
        env.fake.balances["BTC"] = ["0", "0"]
        second = uuid4()
        async with engine.begin() as connection:
            await connection.execute(insert(paper_bot_intents).values(
                id=second, bot_id=bot_id, exchange="binance", market="spot", symbol="BTCUSDT", timeframe="15m",
                open_ts=datetime.now(timezone.utc), action="SELL", status="pending",
            ))
        assert await bots.execute_intents(engine, adapter=adapter) == 0
        intent, position, *_ = await _bot_state(engine, bot_id, second)
        assert (intent["status"], position) == ("pending", Decimal("0.2"))

    env.run(scenario)
    assert env.fake.posts == 1


def test_exchange_bot_keeps_its_position_while_the_holdings_are_reserved(env):
    async def scenario(engine, adapter):
        await live.update_risk(engine, Redis(), USER, settings())
        env.fake.balances["BTC"] = ["0", "0.2"]
        bot_id, intent_id = await _exchange_bot("SELL", "0.2")(engine)
        assert await bots.execute_intents(engine, adapter=adapter) == 0
        intent, position, *_ = await _bot_state(engine, bot_id, intent_id)
        assert (intent["status"], intent["detail"], position) == ("rejected", "insufficient_balance", Decimal("0.2"))

        env.fake.balances["BTC"] = ["0", "0"]
        bot_id, intent_id = await _exchange_bot("SELL", "0.2", state={"exiting": True})(engine)
        assert await bots.execute_intents(engine, adapter=adapter) == 0
        intent, position, *_ = await _bot_state(engine, bot_id, intent_id)
        async with engine.connect() as connection:
            state = await connection.scalar(select(paper_bots.c.state).where(paper_bots.c.id == bot_id))
        assert (intent["status"], intent["detail"], position) == ("rejected", "filter_lot_size", 0)
        assert not state.get("exiting")

    env.run(scenario)
    assert env.fake.posts == 0


def test_exchange_bot_waits_for_a_caller_that_has_the_exchange_client(env):
    async def scenario(engine, adapter):
        await live.update_risk(engine, Redis(), USER, settings())
        bot_id, intent_id = await _exchange_bot()(engine)
        assert await bots.execute_intents(engine) == 0
        intent, *_ = await _bot_state(engine, bot_id, intent_id)
        assert intent["status"] == "pending"

    env.run(scenario)
    assert env.fake.posts == 0


def test_exchange_bot_sells_what_the_exchange_account_holds(env):
    async def scenario(engine, adapter):
        await live.update_risk(engine, Redis(), USER, settings())
        env.fake.balances["BTC"] = ["0.15", "0"]
        bot_id, intent_id = await _exchange_bot("SELL", "0.2")(engine)
        assert await bots.execute_intents(engine, adapter=adapter) == 1
        intent, position, orders, _ = await _bot_state(engine, bot_id, intent_id)
        # The bot cannot own more than the account holds, so nothing is left booked after the sale.
        assert (intent["status"], position) == ("placed", Decimal("0"))
        assert [(o["side"], Decimal(o["quantity"])) for o in orders] == [("SELL", Decimal("0.15"))]

    env.run(scenario)


@pytest.mark.parametrize("first_fill", [Decimal("0"), Decimal("0.05")])
def test_exchange_sma_exit_retries_without_a_new_crossover_and_reenters(env, first_fill):
    async def scenario(engine, adapter):
        await live.update_risk(engine, Redis(), USER, settings())
        env.fake.balances["BTC"] = ["0.2", "0"]
        bot_id = uuid4()
        params = {"fast": 2, "slow": 3}
        latest_open = datetime.now(timezone.utc).replace(second=0, microsecond=0) - timedelta(minutes=30)
        async with engine.begin() as connection:
            await connection.execute(insert(paper_bots).values(
                id=bot_id, username=USER, name="Retry SMA exit", symbol="BTCUSDT", interval="15m",
                strategy="sma_cross", params=params, order_notional_usdt=Decimal("20"), status="running",
                position_qty=Decimal("0.2"), venue="exchange",
            ))
            await _seed_bot_candles(connection, [1, 4, 4, 1], latest_open)
            assert await bots.decide(connection, bot_id, latest_open + timedelta(minutes=15))
        _, _, intents = await _bot_snapshot(engine, bot_id)
        first_intent_id = intents[-1]["id"]
        assert intents[-1]["action"] == "SELL"

        env.fake.next_market_fill = first_fill
        await bots.execute_intents(engine, now=latest_open + timedelta(minutes=15), adapter=adapter)
        first, _, *_ = await _bot_state(engine, bot_id, first_intent_id)
        position, state, _ = await _bot_snapshot(engine, bot_id)
        assert first["status"] == ("rejected" if first_fill == 0 else "placed")
        assert position == Decimal("0.2") - first_fill
        assert state.get("exiting") is True

        env.fake.balances["BTC"] = [format(position, "f"), "0"]
        retry_open = latest_open + timedelta(minutes=15)
        async with engine.begin() as connection:
            await _seed_bot_candles(connection, [1], retry_open)
            assert await bots.decide(connection, bot_id, retry_open + timedelta(minutes=15))
        position, _, intents = await _bot_snapshot(engine, bot_id)
        assert intents[-1]["action"] == "SELL"
        retry_intent_id = intents[-1]["id"]
        assert await bots.execute_intents(
            engine, now=retry_open + timedelta(minutes=15), adapter=adapter,
        ) == 1
        retry, position, *_ = await _bot_state(engine, bot_id, retry_intent_id)
        position, state, _ = await _bot_snapshot(engine, bot_id)
        assert (retry["status"], position) == ("placed", Decimal("0"))
        assert not state.get("exiting")

        next_open = retry_open + timedelta(minutes=15)
        async with engine.begin() as connection:
            await _seed_bot_candles(connection, [1], next_open)
            assert not await bots.decide(connection, bot_id, next_open + timedelta(minutes=15))
        next_open += timedelta(minutes=15)
        async with engine.begin() as connection:
            await _seed_bot_candles(connection, [2], next_open)
            assert await bots.decide(connection, bot_id, next_open + timedelta(minutes=15))
        position, state, intents = await _bot_snapshot(engine, bot_id)
        return [intent["action"] for intent in intents], position, state

    actions, position, state = env.run(scenario)
    assert actions == ["SELL", "SELL", "BUY"]
    assert position == 0 and not state.get("exiting")


def test_paper_sma_position_does_not_retry_an_exit_without_a_signal(env):
    async def scenario(engine, _adapter):
        bot_id = uuid4()
        params = {"fast": 2, "slow": 3}
        latest_open = datetime.now(timezone.utc).replace(second=0, microsecond=0)
        async with engine.begin() as connection:
            await connection.execute(insert(paper_bots).values(
                id=bot_id, username=USER, name="Paper SMA exit", symbol="BTCUSDT", interval="15m",
                strategy="sma_cross", params=params, order_notional_usdt=Decimal("20"), status="running",
                position_qty=Decimal("0.2"), venue="paper", state={"exiting": True},
            ))
            await connection.execute(insert(paper_balances).values(
                username=USER, asset="BTC", free=Decimal("0.2"), locked=Decimal("0"),
            ))
            await _seed_bot_candles(connection, [1, 4, 4, 1, 1], latest_open)
            decided = await bots.decide(connection, bot_id, latest_open + timedelta(minutes=15))
        position, state, intents = await _bot_snapshot(engine, bot_id)
        return decided, position, state, intents

    decided, position, state, intents = env.run(scenario)
    assert not decided and position == Decimal("0.2")
    assert state.get("exiting") is True and intents == []


def test_rate_limit_returns_retry_after():
    async def scenario():
        redis = Redis()
        for _ in range(live.ORDER_RATE_LIMIT):
            await live.admit(redis, USER)
        with pytest.raises(HTTPException) as raised:
            await live.admit(redis, USER)
        return raised.value

    error = asyncio.run(scenario())
    assert (error.status_code, error.detail, error.headers) == (429, "order_rate_limited", {"Retry-After": "60"})


def test_sandbox_activity_limited_to_the_owner_and_chart_symbol(env):
    async def scenario(engine, adapter):
        await live.update_risk(engine, Redis(), USER, settings())
        resting = await live.place_order(engine, adapter, USER, limit())
        async with engine.begin() as connection:
            await connection.execute(insert(live_fills).values(
                symbol="BTCUSDT", trade_id=42, order_id=resting.id, price=99, quantity=Decimal(".04"),
                fee=Decimal(".001"), fee_asset="BTC", liquidity="maker", traded_at=live._now(),
            ))
        selected = await live.sandbox_activity(engine, USER, "BTCUSDT")
        assert [order.id for order in selected.orders] == [resting.id]
        assert [(fill.trade_id, fill.side, fill.fee_asset) for fill in selected.fills] == [(42, "BUY", "BTC")]
        for user, symbol in ((USER, "ETHUSDT"), ("other", "BTCUSDT")):
            result = await live.sandbox_activity(engine, user, symbol)
            assert result.orders == result.fills == []

    env.run(scenario)


def test_sandbox_activity_does_not_relabel_orders_or_fills_from_previous_sandbox(env, monkeypatch):
    async def scenario(engine, adapter):
        monkeypatch.setenv("QT_BINANCE_SANDBOX", "testnet")
        await live.update_risk(engine, Redis(), USER, settings())
        old = await live.place_order(engine, adapter, USER, limit())
        await live.cancel_order(engine, adapter, USER, old.id)
        async with engine.begin() as connection:
            await connection.execute(insert(live_fills).values(
                symbol="BTCUSDT", trade_id=42, order_id=old.id, price=99, quantity=Decimal(".04"),
                fee=Decimal(".001"), fee_asset="BTC", liquidity="maker", traded_at=live._now(),
            ))
        assert (await live.sandbox_activity(engine, USER, "BTCUSDT")).fills
        monkeypatch.setenv("QT_BINANCE_SANDBOX", "demo")
        assert await live._bind_sandbox(engine)
        new = await live.place_order(engine, adapter, USER, limit())
        selected = await live.sandbox_activity(engine, USER, "BTCUSDT")
        assert [order.id for order in selected.orders] == [new.id]
        assert selected.fills == []

    env.run(scenario)


def test_open_orders_and_unresolved_breaks_are_listed_first(env):
    async def scenario(engine, adapter):
        await live.update_risk(engine, Redis(), USER, settings())
        resting = await live.place_order(engine, adapter, USER, limit())
        for _ in range(2):
            newer = await live.place_order(engine, adapter, USER, limit())
            await live.cancel_order(engine, adapter, USER, newer.id)
        orders = (await live.list_orders(engine, USER, limit=1)).orders
        del env.fake.orders[resting.client_order_id]
        await live.reconcile(engine, adapter)
        old = (await live.list_breaks(engine)).breaks[0]
        async with engine.begin() as connection:
            await connection.execute(insert(live.reconciliation_breaks).values(
                id=uuid4(), kind="balance", ref="later", detail={}, resolved_at=live._now(),
            ))
        return resting, orders, old, (await live.list_breaks(engine, limit=1)).breaks

    resting, orders, old, breaks = env.run(scenario)
    assert [order.id for order in orders] == [resting.id]
    assert [item.id for item in breaks] == [old.id] and breaks[0].resolved_at is None




def _report(order, **changes):
    return {
        "e": "executionReport", "s": order.symbol, "c": order.client_order_id, "C": "", "i": 77,
        "x": "TRADE", "X": "PARTIALLY_FILLED", "l": "0.04", "z": "0.04", "L": "99", "Z": "3.96",
        "n": "0.00004", "N": "BTC", "t": 9001, "m": True, "T": 1_700_000_000_000,
    } | changes


async def _mirror(engine, order_id):
    async with engine.connect() as connection:
        row = (await connection.execute(select(live_orders).where(live_orders.c.id == order_id))).mappings().one()
        fills = (await connection.execute(
            select(live_fills.c.trade_id, live_fills.c.liquidity).order_by(live_fills.c.trade_id)
        )).all()
    return row["status"], row["filled_quantity"], [tuple(fill) for fill in fills]


def test_user_stream_reports_update_the_mirror_and_late_ones_cannot_undo_fills(env):
    async def scenario(engine, adapter):
        await live.update_risk(engine, Redis(), USER, settings())
        await live.reconcile(engine, adapter)
        order = await live.place_order(engine, adapter, USER, limit())
        assert await user_stream.apply_event(engine, _report(order))
        partial = await _mirror(engine, order.id)
        full = _report(order, X="FILLED", l="0.06", z="0.1", Z="9.9", t=9002, m=False)
        assert await user_stream.apply_event(engine, full)
        # Redelivery and an older report arriving late change nothing.
        assert await user_stream.apply_event(engine, full)
        assert await user_stream.apply_event(engine, _report(order))
        assert not await user_stream.apply_event(engine, _report(order, c="someone-else"))
        assert not await user_stream.apply_event(engine, {"e": "outboundAccountPosition"})
        return partial, await _mirror(engine, order.id)

    partial, final = env.run(scenario)
    assert partial == ("partially_filled", Decimal("0.04"), [(9001, "maker")])
    assert final == ("filled", Decimal("0.1"), [(9001, "maker"), (9002, "taker")])


def test_user_stream_cancel_report_is_matched_by_the_original_client_order_id(env):
    async def scenario(engine, adapter):
        await live.update_risk(engine, Redis(), USER, settings())
        await live.reconcile(engine, adapter)
        order = await live.place_order(engine, adapter, USER, limit())
        await user_stream.apply_event(engine, _report(
            order, c="cancel-request", C=order.client_order_id, x="CANCELED", X="CANCELED", l="0", z="0", Z="0", t=-1,
        ))
        return await _mirror(engine, order.id)

    assert env.run(scenario) == ("cancelled", Decimal("0"), [])


def test_user_stream_ignores_reports_while_the_mirror_belongs_to_another_sandbox(env, monkeypatch):
    async def scenario(engine, adapter):
        await live.update_risk(engine, Redis(), USER, settings())
        await live.reconcile(engine, adapter)
        order = await live.place_order(engine, adapter, USER, limit())
        monkeypatch.setenv("QT_BINANCE_SANDBOX", "demo")
        return await user_stream.apply_event(engine, _report(order)), await _mirror(engine, order.id)

    assert env.run(scenario) == (False, ("new", Decimal("0"), []))


class FakeSocket:
    def __init__(self, events):
        self.sent, self.replies, self.events = [], [], list(events)

    async def send(self, raw):
        request = json.loads(raw)
        self.sent.append(request)
        if not re.fullmatch(r"[a-zA-Z0-9-_]{1,36}", request["id"]):  # Binance's rule; it answers with a null id
            self.replies.append(json.dumps({"id": None, "status": 400, "error": {"code": -1135}}))
            return
        result = {"serverTime": 1_700_000_000_000} if request["method"] == "time" else {"subscriptionId": 0}
        self.replies.append(json.dumps({"id": request["id"], "status": 200, "result": result}))

    async def recv(self):
        return self.replies.pop(0)

    def __aiter__(self):
        return self

    async def __anext__(self):
        if not self.events:
            raise StopAsyncIteration
        return json.dumps(self.events.pop(0))


def test_user_stream_session_signs_the_subscription_and_applies_events(env):
    async def scenario(engine, adapter):
        await live.update_risk(engine, Redis(), USER, settings())
        await live.reconcile(engine, adapter)
        order = await live.place_order(engine, adapter, USER, limit())
        socket = FakeSocket([
            {"subscriptionId": 0, "event": {"e": "outboundAccountPosition", "B": []}},
            {"subscriptionId": 0, "event": _report(order)},
            {"subscriptionId": 0, "event": {"e": "eventStreamTerminated"}},
            {"subscriptionId": 0, "event": _report(order, X="FILLED", z="0.1", t=9002)},
        ])
        await user_stream.session(engine, socket, "key", SECRET)
        return socket.sent[1], await _mirror(engine, order.id)

    subscribe, mirror = env.run(scenario)
    params = subscribe["params"]
    signed = f"apiKey=key&timestamp={params['timestamp']}"
    assert subscribe["method"] == "userDataStream.subscribe.signature"
    assert params["signature"] == hmac.new(SECRET.encode(), signed.encode(), hashlib.sha256).hexdigest()
    assert mirror == ("partially_filled", Decimal("0.04"), [(9001, "maker")])


def test_user_stream_only_knows_sandbox_hosts_and_stays_off_in_paper_mode(monkeypatch):
    assert set(user_stream.SANDBOX_WS_URLS) == {*exchange.SANDBOX_URLS, exchange.LIVE_ENVIRONMENT}
    assert {urlsplit(url).hostname for url in user_stream.SANDBOX_WS_URLS.values()} == {
        "ws-api.testnet.binance.vision", "demo-ws-api.binance.com", "ws-api.binance.com",
    }
    monkeypatch.setenv("QT_EXCHANGE_MODE", "paper")

    def connect(_url):
        raise AssertionError("paper mode must not connect")

    asyncio.run(user_stream.run(None, connect=connect))


def test_a_buy_filled_while_the_balances_are_read_still_counts_as_exposure(env):
    async def scenario(engine, adapter):
        await live.update_risk(engine, Redis(), USER, settings(max_position_notional_usdt="15"))
        await live.reconcile(engine, adapter)
        first = await live.place_order(engine, adapter, USER, limit())
        balances = adapter.balances

        async def stale_balances():
            found = await balances()
            await user_stream.apply_event(engine, _report(first, X="FILLED", l="0.1", z="0.1", Z="9.9"))
            return found

        adapter.balances = stale_balances
        return await detail(live.place_order(engine, adapter, USER, limit()))

    assert env.run(scenario) == (409, "risk_position_limit")


def test_consensus_exchange_bot_ends_a_stop_when_no_sellable_lot_is_left(env):
    async def scenario(engine, adapter):
        await live.update_risk(engine, Redis(), USER, settings())
        env.fake.balances["BTC"] = ["0", "0"]
        bot_id, intent_id = await _exchange_bot("SELL", "0.2")(engine)
        async with engine.begin() as connection:
            await connection.execute(update(paper_bots).where(paper_bots.c.id == bot_id).values(
                strategy="consensus", params={},
                state={"entry_price": "100", "voters": ["rsi_reversion"], "stopping": True},
            ))
            await connection.execute(update(paper_bot_intents).where(
                paper_bot_intents.c.id == intent_id,
            ).values(detail="stop_loss"))
        assert await bots.execute_intents(engine, adapter=adapter) == 0
        intent, position, *_ = await _bot_state(engine, bot_id, intent_id)
        assert (intent["status"], intent["detail"], position) == ("rejected", "filter_lot_size", 0)
        async with engine.connect() as connection:
            assert await connection.scalar(select(paper_bots.c.state).where(paper_bots.c.id == bot_id)) == {
                "stopped": True,
            }

    env.run(scenario)
