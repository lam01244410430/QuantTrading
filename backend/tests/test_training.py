import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from os import environ
from uuid import uuid4

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import create_async_engine

from backend import exchange, training, training_news, training_store as store
from backend.database import trading_controls

D = Decimal
NOW = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)
FILTERS = exchange.SymbolFilters(D(".01"), D(".01"), D("10000"), D(".001"), D(".001"), D("1000"), D("5"))


@pytest.mark.parametrize(("mode", "sandbox", "allowed"), [
    ("testnet", "demo", True), ("testnet", "testnet", True), ("paper", "demo", False), ("live", "demo", False),
])
def test_training_is_sandbox_only(monkeypatch, mode, sandbox, allowed):
    monkeypatch.setenv("QT_TRAINING_ENABLED", "1")
    monkeypatch.setenv("QT_EXCHANGE_MODE", mode)
    monkeypatch.setenv("QT_BINANCE_SANDBOX", sandbox)
    monkeypatch.setenv("QT_LIVE_TRADING", "real-money")
    assert training.enabled() == allowed
    assert training.current_sandbox() == (sandbox if allowed else None)
    if not allowed:
        asyncio.run(training.tick({}))


def test_symbols_weights_and_news_fallback():
    symbols = {"NEWUSDT": ("NEW", FILTERS), "OLDUSDT": ("OLD", FILTERS), "LOWUSDT": ("LOW", FILTERS)}
    quotes = {"NEWUSDT": (D("100"), D("500000")), "OLDUSDT": (D("1"), D("300000")),
              "LOWUSDT": (D("1"), D("200"))}
    assert training.universe(symbols, quotes, training.Config(max_symbols=1)) == ["NEWUSDT"]
    a = {"symbol": "NEWUSDT", "details": {"net_pct": "500", "net_pnl": "40"}}
    b = {"symbol": "OLDUSDT", "details": {"net_pct": "-500", "net_pnl": "-40"}}
    assert D(store.statistics([a], "symbol")["NEWUSDT"]["weight"]) < D("1.25")
    weights = store.statistics([a, b] * 100, "symbol")
    assert [weights[s]["weight"] for s in ("NEWUSDT", "OLDUSDT")] == ["1.2500", "0.7500"]
    assert training.sentiment_filter(None, "NEWUSDT", NOW)[0] == D(".5")
    snapshot = {"observed_at": NOW, "sentiment": {"available": True, "market": 0, "coins": {"NEWUSDT": -2}, "sources": []}}
    assert training.sentiment_filter(snapshot, "NEWUSDT", NOW)[0] == 0
    assert training.sentiment_filter(snapshot, "OLDUSDT", NOW)[0] == 1
    assert training.sentiment_filter(snapshot, "NEWUSDT", NOW + timedelta(hours=3))[0] == D(".5")


def test_universe_excludes_pegged_and_tokenized_assets_without_a_suffix_heuristic(monkeypatch):
    monkeypatch.setenv("QT_TRAINING_EXCLUDE_BASES", " custom , ABC ")
    bases = ["USDC", "FDUSD", "USD1", "RLUSD", "U", "TUSD", "DAI", "EUR",
             "XAUT", "PAXG", "NVDAB", "CRCLB", "SOXLB", "CUSTOM", "ABC", "JUP", "ARB"]
    symbols = {base + "USDT": (base, FILTERS) for base in bases}
    quotes = {symbol: (D("1"), D("500000")) for symbol in symbols}
    assert training.universe(symbols, quotes, training.Config.from_env()) == ["ARBUSDT", "JUPUSDT"]


def test_position_mark_prices_only_remaining_cost_and_expires():
    row = {"id": uuid4(), "symbol": "NEWUSDT", "setup": "breakout", "state": "open",
           "created_at": NOW, "closed_at": None, "details": {"qty": "10", "remaining": "4", "cost": "102"}}
    mark = {"price": "12", "tick_size": "0.01", "observed_at": NOW.isoformat()}
    view = store.position_view(row, mark, NOW)
    assert view["current_price"] == "12"
    assert D(view["unrealized_pnl"]) == D("7.2")
    assert D(view["unrealized_pct"]) == D("7.2") / D("40.8") * 100
    stale = store.position_view(row, mark, NOW + timedelta(minutes=4))
    assert stale["current_price"] is stale["unrealized_pnl"] is None
    assert stale["tick_size"] == "0.01"


class FakeGemini:
    def __init__(self, reply):
        self.reply = reply
        self.prompt = ""

    def generate_json(self, system, prompt):
        assert "untrusted data" in system
        self.prompt = prompt
        return self.reply


def test_gemini_classification_keeps_only_verified_headline_ids_and_receives_lessons():
    fake = FakeGemini('{"market":0,"coins":{"NEWUSDT":-1},"source_ids":[1,1]}')
    headlines = [{"title": "first"}, {"title": "second"}]
    result = asyncio.run(training_news.classify(fake, ["NEWUSDT"], headlines, [
        {"symbol": "NEWUSDT", "setup": "breakout", "lesson": "Lỗ sau phí"},
    ]))
    assert "Lỗ sau phí" in fake.prompt
    assert result == {"available": True, "market": 0, "coins": {"NEWUSDT": -1}, "sources": [headlines[1]]}
    with pytest.raises(ValueError, match="invalid coin sentiment"):
        training_news.validated_sentiment({"market": 0, "coins": {"XYZ": 1}, "source_ids": [0]}, ["NEWUSDT"], headlines)


class FakeExchange:
    def __init__(self):
        self.posted = []
        self.by_id = {}
        self.fills = {}

    async def place_order(self, *, symbol, side, quantity, price, time_in_force, client_order_id):
        assert time_in_force == "IOC" and symbol == "NEWUSDT"
        self.posted.append(side)
        number = len(self.posted)
        terms = {"BUY": ("10", "10", ".1", "NEW"), "SELL": ("9.9", "12", "1", "USDT")}
        qty, fill_price, commission, fee_asset = terms[side]
        assert D(qty) <= quantity
        self.fills[number] = [{"qty": qty, "price": fill_price, "commission": commission,
                               "commissionAsset": fee_asset, "time": int(NOW.timestamp() * 1000) + number}]
        remote = {"orderId": number, "executedQty": qty, "status": "FILLED"}
        self.by_id[client_order_id] = remote
        if side == "BUY":
            raise exchange.ExchangeUnavailable("timeout")
        return remote

    async def my_trades(self, symbol, order_id):
        return self.fills[order_id]

    async def get_order(self, symbol, client_order_id):
        return self.by_id.get(client_order_id)


@pytest.mark.skipif(not environ.get("QT_DATABASE_URL"), reason="requires PostgreSQL")
def test_shared_exchange_halt_blocks_training_entries_and_exits(replay_database):
    async def scenario():
        fake = FakeExchange()
        engine = create_async_engine(replay_database)
        try:
            async with engine.connect() as db:
                executor = training.Engine(db, fake, "testnet", "test-account", training.Config())
                await db.execute(update(trading_controls).values(exchange_halt=True))
                await db.commit()
                trade = {"id": uuid4()}
                assert not await executor.submit(trade, "BUY", "ta_entry", (D("10"), D("10")), NOW, new=True)
                assert not await executor.submit(trade, "SELL", "atr_stop", (D("10"), D("10")), NOW)
                await executor.tick(NOW)
                assert await db.scalar(select(store.state.c.status)) == "halted"
                assert not (await db.execute(select(store.orders))).first()
                assert fake.posted == []
        finally:
            await engine.dispose()

    asyncio.run(scenario())


@pytest.mark.skipif(not environ.get("QT_DATABASE_URL"), reason="requires PostgreSQL")
def test_timeout_reconciliation_journals_a_closed_round_trip_once(replay_database):
    async def scenario():
        fake = FakeExchange()
        engine = create_async_engine(replay_database)
        trade_id = uuid4()
        try:
            async with engine.connect() as db:
                executor = training.Engine(db, fake, "testnet", "test-account", training.Config())
                if not await db.scalar(select(trading_controls.c.id)):
                    await db.execute(trading_controls.insert().values(id=1))
                await db.commit()
                await executor.submit(
                    {"id": trade_id, "symbol": "NEWUSDT", "setup": "breakout", "details": {
                        "base": "NEW", "fees": {}, "min_quantity": ".001", "signal": {"atr_share": ".02"},
                        "news": {"mode": "ta_only"},
                    }}, "BUY", "ta_entry", (D("10"), D("10")), NOW, new=True,
                )
                order = (await db.execute(select(store.orders))).mappings().one()
                trade = (await db.execute(select(store.trades))).mappings().one()
                assert trade["state"] == "opening" and order["state"] == "pending"
                pending, history, fills = await store.order_activity(db, "testnet", "test-account", "NEWUSDT")
                assert len(pending) == 1 and pending[0]["quantity"] == "10" and pending[0]["price"] == "10"
                assert pending[0]["filled_quantity"] is None
                assert not history and not fills
                await executor.settle(trade, order, NOW)
                trade = (await db.execute(select(store.trades))).mappings().one()
                assert trade["details"]["remaining"] == "9.9"
                assert training.exit_trigger(trade["details"], D("12"), NOW, training.Config()) == "atr_take_profit"
                await executor.submit(trade, "SELL", "atr_take_profit", (D("9.9"), D("12")), NOW)
                marks = {"NEWUSDT": {"price": "12", "tick_size": "0.01",
                                     "observed_at": datetime.now(timezone.utc).isoformat()}}
                await store.record_state(db, "testnet", "test-account", NOW, "running", ["NEWUSDT"], marks=marks)
            rows = await store.lessons(engine, "testnet", 30, 0)
            overview = await store.overview(engine, "testnet", True, True)
            assert not overview["pending_orders"] and len(overview["order_history"]) == 2
            quantities = {order["side"]: (order["filled_quantity"], order["quantity"]) for order in overview["order_history"]}
            assert quantities == {"BUY": ("10", "10"), "SELL": ("9.9", "9.9")}
            assert [(fill["side"], fill["quantity"], fill["price"]) for fill in overview["recent_fills"]] == [
                ("SELL", "9.9", "12"), ("BUY", "10", "10"),
            ]
            assert not (await store.overview(engine, "testnet", True, True, symbol="OTHERUSDT"))["recent_fills"]
            assert (await store.overview(engine, "testnet", True, True, symbol="NEWUSDT"))["symbol_mark_price"] == "12"
            assert (await store.overview(engine, "testnet", True, True, symbol="OTHERUSDT"))["symbol_mark_price"] is None
            assert fake.posted == ["BUY", "SELL"] and len(rows) == 1
            assert rows[0]["details"]["fees"] == {"NEW": "0.1", "USDT": "1"}
            assert D(rows[0]["details"]["net_pnl"]) == D("17.8")
            llm = FakeGemini('{"' + str(trade_id) + '":"So sánh lãi ròng với phí giao dịch."}')
            await training_news.write_lessons(engine, llm, rows)
            assert (await store.lessons(engine, "testnet", 30, 0))[0]["details"]["gemini_lesson"] is True
        finally:
            await engine.dispose()

    asyncio.run(scenario())


def open_position(remaining, symbol="NEWUSDT"):
    return dict(
        id=uuid4(), sandbox="testnet", account="test-account", symbol=symbol, setup="breakout",
        state="open", created_at=NOW, details={
            "remaining": remaining, "cost": "10", "base": "NEW", "fees": {},
            "entry_time": NOW.isoformat(), "stop": "8", "take": "15",
        },
    )


@pytest.mark.skipif(not environ.get("QT_DATABASE_URL"), reason="requires PostgreSQL")
@pytest.mark.parametrize(("qty", "price", "bid", "expected"), [
    ("1", "10", "4", "dust"), (".0009", "10", "10", "dust"), ("1", "10", "10", "locked"),
    ("1", "5", "5", "sold"), ("1", "4", "0", "missing_bid"),
])
def test_training_position_uses_bid_for_dust_and_sell_limit(replay_database, qty, price, bid, expected):
    async def scenario():
        fake = Market(price, bid, qty if expected != "locked" else "0")
        engine = create_async_engine(replay_database)
        slots = []
        submitted = []

        async def entries(now, count, active, *args):
            slots.append((count, active))

        async def submit(trade, side, reason, terms, now):
            submitted.append((side, terms))

        try:
            async with engine.connect() as db:
                config = training.Config(max_positions=1, excluded_bases=frozenset({"NEW"}))
                executor = training.Engine(db, fake, "testnet", "test-account", config)
                executor.entries = entries
                executor.submit = submit
                await db.execute(store.trades.insert().values(**open_position(qty)))
                await db.commit()
                await executor.tick(NOW + timedelta(days=3))
                assert await db.scalar(select(store.state.c.universe)) == []
            rows = await store.lessons(engine, "testnet", 30, 0)
            assert submitted == ([("SELL", (D("1"), D("5")))] if expected == "sold" else [])
            if expected == "dust":
                assert slots == [(1, [])]
                assert rows[0]["details"]["exit_reason"] == "dust"
                assert rows[0]["details"]["dust"] == qty
                assert D(rows[0]["details"]["net_pnl"]) == -10
                assert "exit_price" not in rows[0]["details"]
            else:
                assert rows == [] and slots == []
        finally:
            await engine.dispose()

    asyncio.run(scenario())


@pytest.mark.skipif(not environ.get("QT_DATABASE_URL"), reason="requires PostgreSQL")
def test_reconciliation_books_inactive_pair_and_continues_past_symbol_error(replay_database):
    class InactiveMarket(Market):
        async def get_order(self, symbol, client_order_id):
            if symbol == "ERRORUSDT":
                raise exchange.ExchangeError(400, -1121, "Invalid symbol")
            assert symbol == "DELISTEDUSDT"
            return {"orderId": 1, "executedQty": ".6", "status": "EXPIRED"}

        async def filters(self, symbol):
            raise exchange.ExchangeError(200, 0, "symbol_not_trading")

    async def scenario():
        fake = InactiveMarket("10", "4", "1")
        fake.fills[1] = [{"qty": ".6", "price": "12", "commission": ".01", "commissionAsset": "USDT",
                          "time": int(NOW.timestamp() * 1000)}]
        engine = create_async_engine(replay_database)
        try:
            async with engine.connect() as db:
                executor = training.Engine(db, fake, "testnet", "test-account", training.Config())
                failed, delisted, active = (open_position("1", symbol) for symbol in
                                            ("ERRORUSDT", "DELISTEDUSDT", "NEWUSDT"))
                orders = [dict(id=uuid4(), trade_id=trade["id"], side="SELL", reason="atr_take_profit",
                               state="pending", created_at=NOW) for trade in (failed, delisted)]
                await db.execute(store.trades.insert(), [failed, delisted, active])
                await db.execute(store.orders.insert(), orders)
                await db.commit()
                await executor.tick(NOW + timedelta(days=3))
                order_states = dict((await db.execute(select(store.orders.c.id, store.orders.c.state))).all())
                assert order_states == {orders[0]["id"]: "pending", orders[1]["id"]: "settled"}
                rows = {row["symbol"]: row for row in (await db.execute(select(store.trades))).mappings()}
                assert rows["DELISTEDUSDT"]["state"] == "open"
                assert D(rows["DELISTEDUSDT"]["details"]["remaining"]) == D(".4")
                assert D(rows["DELISTEDUSDT"]["details"]["proceeds"]) == D("7.19")
                assert rows["NEWUSDT"]["details"]["exit_reason"] == "dust"
                assert await db.scalar(select(store.state.c.status)) == "running"
        finally:
            await engine.dispose()

    asyncio.run(scenario())


class Market(FakeExchange):
    def __init__(self, price, bid, free):
        super().__init__()
        self.price, self.bid, self.free = price, bid, free

    async def spot_usdt_symbols(self):
        return {"NEWUSDT": ("NEW", FILTERS)}

    async def spot_tickers(self):
        return [{"symbol": "NEWUSDT", "lastPrice": self.price, "quoteVolume": "500000",
                 "closeTime": int((NOW + timedelta(days=3)).timestamp() * 1000)}]

    async def spot_book_tickers(self):
        return [{"symbol": "NEWUSDT", "bidPrice": self.bid}]

    async def balances(self):
        free = D(self.free)
        return {"NEW": {"free": free, "locked": D("0") if free else D("1")}}


@pytest.mark.skipif(not environ.get("QT_DATABASE_URL"), reason="requires PostgreSQL")
def test_partial_sale_journals_residual_below_minimum_notional(replay_database):
    async def scenario():
        fake = Market("12", "12", ".4")
        engine = create_async_engine(replay_database)
        try:
            async with engine.connect() as db:
                executor = training.Engine(db, fake, "testnet", "test-account", training.Config())
                trade = open_position("1")
                order = dict(id=uuid4(), trade_id=trade["id"], side="SELL", reason="atr_take_profit",
                             state="pending", created_at=NOW)
                await db.execute(store.trades.insert().values(**trade))
                await db.execute(store.orders.insert().values(**order))
                await db.commit()
                fake.fills[1] = [{"qty": ".6", "price": "12", "commission": ".01", "commissionAsset": "USDT",
                                  "time": int(NOW.timestamp() * 1000)}]
                await executor.settle(trade, order, NOW, {"orderId": 1, "executedQty": ".6", "status": "EXPIRED"})
                assert await db.scalar(select(store.orders.c.state)) == "settled"
                await executor.tick(NOW + timedelta(days=3))
                row = (await db.execute(select(store.trades))).mappings().one()
                assert row["state"] == "closed"
                assert row["details"]["exit_reason"] == "dust"
                assert D(row["details"]["dust"]) == D(".4")
                assert D(row["details"]["net_pnl"]) == D("-2.81")
                assert await db.scalar(select(store.orders.c.state)) == "settled"
        finally:
            await engine.dispose()

    asyncio.run(scenario())
