import asyncio
import hashlib
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_DOWN
from os import environ
from uuid import uuid4

import httpx
from sqlalchemy import insert, select, text, update

from . import exchange, market, strategies, training_store as store
from .database import trading_controls
from .sizing import atr_share

logger = logging.getLogger(__name__)
ZERO = Decimal(0)
ONE = Decimal(1)
PLAYBOOK = ("sma_cross", "rsi_reversion", "breakout", "momentum", "ma_deviation")
TERMINAL = {"FILLED", "CANCELED", "REJECTED", "EXPIRED", "EXPIRED_IN_MATCH"}
UNKNOWN_WINDOW = timedelta(seconds=90)
NEWS_MAX_AGE = timedelta(hours=2)
HOUR = timedelta(hours=1)
BAND = Decimal(".003")
EXCLUDED_BASES = frozenset("""
    AEUR AUD BIDR BKRW BUSD CAD CHF DAI EURI EUR EURC EURT FDUSD GBP GUSD IDRT JPY
    PAX PYUSD RLUSD SUSD TUSD TRY U USDC USDD USDE USDG USDP USDS USDT USD1
    USDTB UST USTC VAI XUSD ZUSD BFUSD XAUT PAXG
    AAPLB AMDB AMZNB COINB CRCLB GLDB GOOGLB IBB MSTRB METAB MSFTB NVDAB
    QQQB SLVB SOXLB SPYB TSLAB VTIB
""".split())


@dataclass(frozen=True)
class Config:
    max_symbols: int = 40
    min_volume: Decimal = Decimal("100000")
    max_min_notional: Decimal = Decimal("25")
    risk_pct: Decimal = Decimal("1")
    max_positions: int = 8
    stop_atr: Decimal = Decimal("2")
    take_atr: Decimal = Decimal("3")
    max_hours: int = 48
    excluded_bases: frozenset[str] = EXCLUDED_BASES

    @classmethod
    def from_env(cls):
        def value(name, default, low, high):
            parsed = type(default)(environ.get("QT_TRAINING_" + name, str(default)))
            if not low <= parsed <= high:
                raise ValueError("invalid training setting: " + name)
            return parsed

        return cls(
            max_symbols=value("MAX_SYMBOLS", 40, 1, 200),
            min_volume=value("MIN_QUOTE_VOLUME", Decimal("100000"), 0, 10**12),
            max_min_notional=value("MAX_MIN_NOTIONAL", Decimal("25"), 1, 1000),
            risk_pct=value("RISK_PCT", Decimal("1"), Decimal(".01"), 5),
            max_positions=value("MAX_POSITIONS", 8, 1, 40),
            stop_atr=value("STOP_ATR", Decimal("2"), Decimal(".1"), 20),
            take_atr=value("TAKE_ATR", Decimal("3"), Decimal(".1"), 20),
            max_hours=value("MAX_HOURS", 48, 1, 720),
            excluded_bases=EXCLUDED_BASES | frozenset(
                asset.strip().upper() for asset in environ.get("QT_TRAINING_EXCLUDE_BASES", "").split(",")
                if asset.strip()
            ),
        )


def enabled():
    return environ.get("QT_TRAINING_ENABLED") == "1" and exchange.mode() == "testnet"


def current_sandbox():
    return exchange.sandbox() if exchange.mode() == "testnet" else None


def account_key(sandbox, uid, api_key):
    return hashlib.sha256(f"{sandbox}:{uid or api_key}".encode()).hexdigest()


def ticker_index(payload, now):
    return {
        row["symbol"]: (Decimal(row["lastPrice"]), Decimal(row["quoteVolume"]),
                        datetime.fromtimestamp(row["closeTime"] / 1000, timezone.utc))
        for row in payload
        if now.timestamp() * 1000 - 120000 <= row.get("closeTime", 0) <= now.timestamp() * 1000 + 10000
        and Decimal(row["lastPrice"]) > 0
    }


def universe(symbols, quotes, config):
    return sorted(
        (s for s, (base, f) in symbols.items() if base not in config.excluded_bases and s in quotes
         and quotes[s][1] >= config.min_volume and 0 < f.min_notional <= config.max_min_notional),
        key=lambda symbol: (-quotes[symbol][1], symbol),
    )[:config.max_symbols]


def entry_signal(rows, symbol, learned, now):
    parsed, _ = market.parse_klines(rows, symbol, "1h", now_ms=int(now.timestamp() * 1000))
    closed = sorted((row for row in parsed if row["is_closed"]), key=lambda row: row["open_ts"])
    if len(closed) < 26 or closed[-1]["open_ts"] + HOUR != now.replace(minute=0, second=0, microsecond=0):
        return None
    if any(right["open_ts"] - left["open_ts"] != HOUR for left, right in zip(closed, closed[1:])):
        return None
    closes = [row["close"] for row in closed]
    atr = atr_share(closed)
    if atr is None or atr <= 0:
        return None
    votes = [name for name in PLAYBOOK if strategies.signal(name, {}, closes, False) == "BUY"]
    if not votes:
        return None
    symbol_weights, setup_weights = learned
    weighted = {name: Decimal(setup_weights.get(name, {}).get("weight", "1")) for name in votes}
    setup = max(weighted, key=weighted.__getitem__)
    score = sum(weighted.values()) * Decimal(symbol_weights.get(symbol, {}).get("weight", "1"))
    if score < Decimal(".8"):
        return None
    return setup, {
        "candle": closed[-1]["open_ts"].isoformat(), "close": str(closes[-1]),
        "votes": votes, "atr_share": str(atr), "score": str(score),
    }


def sentiment_filter(snapshot, symbol, now):
    if not snapshot or snapshot["observed_at"] < now - NEWS_MAX_AGE or not snapshot["sentiment"].get("available"):
        return Decimal(".5"), {"mode": "ta_only", "reason": "news_unavailable"}
    sentiment = snapshot["sentiment"]
    coin = sentiment["coins"].get(symbol)
    if sentiment["market"] <= -2 or coin is not None and coin <= -2:
        return ZERO, {}
    return ONE, {"mode": "ta_news", "observed_at": snapshot["observed_at"].isoformat(),
                 "market": sentiment["market"], "coin": coin, "sources": sentiment["sources"]}


def round_quantity(filters, qty):
    return (qty / filters.step_size).to_integral_value(ROUND_DOWN) * filters.step_size if filters.step_size else qty


def is_dust(filters, bid, remaining):
    qty = round_quantity(filters, remaining)
    return qty <= 0 or qty < filters.min_quantity or qty * bid < filters.min_notional


def order_terms(filters, reference, maximum, side):
    price = filters.round_price(reference * (ONE + BAND) if side == "BUY" else reference, up=False)
    if price <= 0:
        return None
    qty = min(maximum / price if side == "BUY" else maximum, filters.max_quantity or Decimal("Infinity"))
    qty = round_quantity(filters, qty)
    return None if qty <= 0 or filters.violation(qty, price, limit=True) else (qty, price)


def exit_trigger(details, price, now, config):
    if details.get("exit_pending"):
        return details["exit_pending"]
    if price <= Decimal(details["stop"]):
        return "atr_stop"
    if price >= Decimal(details["take"]):
        return "atr_take_profit"
    if now - datetime.fromisoformat(details["entry_time"]) >= timedelta(hours=config.max_hours):
        return "max_holding_time"
    return None


async def _fills(adapter, symbol, base, remote):
    rows = await adapter.my_trades(symbol, remote["orderId"])
    executed = Decimal(remote["executedQty"])
    if sum((Decimal(row["qty"]) for row in rows), ZERO) != executed:
        return None
    qty, quote, fee_quote = ZERO, ZERO, ZERO
    fees = {}
    for row in rows:
        amount, price, fee = Decimal(row["qty"]), Decimal(row["price"]), Decimal(row["commission"])
        asset = row["commissionAsset"]
        qty += amount
        quote += Decimal(row.get("quoteQty", amount * price))
        fees[asset] = fees.get(asset, ZERO) + fee
        # Base fees are already reflected in the acquired or remaining inventory.
        if fee > 0 and asset != base:
            rate = ONE if asset == "USDT" else None
            if rate is None:
                minute = int(row["time"]) // 60000 * 60000
                candles = await adapter.spot_klines(asset + "USDT", interval="1m", limit=1, start_ms=minute)
                if not candles or candles[0][0] != minute:
                    return None
                rate = Decimal(candles[0][1])
            fee_quote += fee * rate
    at = datetime.fromtimestamp(max(int(row["time"]) for row in rows) / 1000, timezone.utc)
    executions = [
        {"quantity": row["qty"], "price": row["price"], "filled_at": datetime.fromtimestamp(
            int(row["time"]) / 1000, timezone.utc,
        ).isoformat(timespec="milliseconds")}
        for row in rows
    ]
    return qty, quote, fee_quote, fees, at, executions


class Engine:
    def __init__(self, db, adapter, sandbox, account, config):
        self.db, self.adapter, self.sandbox, self.account, self.config = db, adapter, sandbox, account, config

    async def halted(self):
        controls = (await self.db.execute(select(trading_controls).where(trading_controls.c.id == 1))).mappings().one()
        return controls["global_halt"] or controls["exchange_halt"] or controls["sandbox"] != self.sandbox

    async def close(self, trade, details, at, reason):
        cost = Decimal(details["cost"])
        pnl = Decimal(details.get("proceeds", "0")) - cost
        details.update(exit_time=at.isoformat(), exit_reason=reason, net_pnl=str(pnl),
                       net_pct=str(pnl / cost * 100), dust=details["remaining"],
                       lesson=f"{trade['symbol']}: đóng theo quy tắc {reason}; PnL ròng {pnl:.4f} USDT.")
        await self.db.execute(update(store.trades).where(store.trades.c.id == trade["id"]).values(
            state="closed", closed_at=at, details=details,
        ))

    async def settle(self, trade, order, now, remote=None):
        db, adapter = self.db, self.adapter
        symbol, side = trade["symbol"], order["side"]
        client_id = "qt-training-" + order["id"].hex[:24]
        if remote is None:
            remote = await adapter.get_order(symbol, client_id)
        if remote is None and now - order["created_at"] < UNKNOWN_WINDOW:
            return
        if remote is not None and remote["status"] not in TERMINAL:
            return
        amount = Decimal(remote["executedQty"]) if remote is not None else ZERO
        if amount <= 0:
            await db.execute(update(store.orders).where(store.orders.c.id == order["id"]).values(state="unfilled"))
            if side == "BUY":
                await db.execute(update(store.trades).where(store.trades.c.id == trade["id"]).values(state="unfilled"))
            await db.commit()
            return
        details = dict(trade["details"])
        base = details["base"]
        fills = await _fills(adapter, symbol, base, remote)
        if fills is None:
            return
        qty, quote, fee_quote, fees, at, executions = fills
        details["fees"] = {asset: str(Decimal(details["fees"].get(asset, "0")) + fee) for asset, fee in fees.items()} | {
            asset: fee for asset, fee in details["fees"].items() if asset not in fees
        }
        close_reason = None
        if side == "BUY":
            price = quote / qty
            atr = price * Decimal(details["signal"]["atr_share"])
            base_qty = qty - fees.get(base, ZERO)
            details.update(entry_time=at.isoformat(), entry_price=str(price), qty=str(base_qty),
                           remaining=str(base_qty), cost=str(quote + fee_quote),
                           stop=str(max(ZERO, price - atr * self.config.stop_atr)),
                           take=str(price + atr * self.config.take_atr))
        else:
            remaining = max(ZERO, Decimal(details["remaining"]) - qty - fees.get(base, ZERO))
            prior_sold = Decimal(details.get("sold", "0"))
            gross = Decimal(details.get("gross_proceeds", "0")) + quote
            proceeds = Decimal(details.get("proceeds", "0")) + quote - fee_quote
            details.update(remaining=str(remaining), sold=str(prior_sold + qty), gross_proceeds=str(gross),
                           exit_pending=order["reason"],
                           proceeds=str(proceeds), exit_price=str(gross / (prior_sold + qty)))
            if remaining == 0:
                close_reason = order["reason"]
        if close_reason:
            await self.close(trade, details, at, close_reason)
        else:
            await db.execute(update(store.trades).where(store.trades.c.id == trade["id"]).values(
                state="open", details=details,
            ))
        await db.execute(update(store.orders).where(store.orders.c.id == order["id"]).values(
            state="settled", details={**order.get("details", {}), "fills": executions,
                                      "filled_at": at.isoformat(timespec="milliseconds")},
        ))
        await db.commit()

    async def submit(self, trade, side, reason, terms, now, *, new=False):
        if await self.halted():
            return False
        quantity, price = terms
        order = dict(id=uuid4(), trade_id=trade["id"], side=side, reason=reason, state="pending", created_at=now,
                     details={"quantity": str(quantity), "price": str(price)})
        if new:
            trade = dict(trade, state="opening", sandbox=self.sandbox, account=self.account, created_at=now)
            await self.db.execute(insert(store.trades).values(**trade))
        await self.db.execute(insert(store.orders).values(**order))
        await self.db.commit()
        try:
            remote = await self.adapter.place_order(
                symbol=trade["symbol"], side=side, quantity=quantity, price=price,
                time_in_force="IOC", client_order_id="qt-training-" + order["id"].hex[:24],
            )
            await self.settle(trade, order, now, remote)
        except (exchange.ExchangeError, exchange.ExchangeUnavailable):
            # Unknown results are resolved by client ID before another order for this position.
            pass
        return True

    async def tick(self, now):
        db, adapter = self.db, self.adapter
        recent_filter = store.scope(self.sandbox, self.account)
        pending = (await db.execute(
            select(store.orders, store.trades.c.symbol, store.trades.c.details.label("trade_details"))
            .join(store.trades, store.orders.c.trade_id == store.trades.c.id)
            .where(*recent_filter, store.orders.c.state == "pending")
        )).mappings().all()
        for order in pending:
            trade = {"id": order["trade_id"], "symbol": order["symbol"], "details": order["trade_details"]}
            try:
                await self.settle(trade, order, now)
            except (exchange.ExchangeError, exchange.ExchangeUnavailable):
                logger.warning("Sandbox training order reconciliation unavailable for %s", trade["symbol"])
        active = (await db.execute(select(store.trades).where(
            *recent_filter, store.trades.c.state.in_(("opening", "open")),
        ))).mappings().all()
        pending_ids = set((await db.execute(select(store.orders.c.trade_id).join(
            store.trades, store.orders.c.trade_id == store.trades.c.id,
        ).where(*recent_filter, store.orders.c.state == "pending"))).scalars())
        if await self.halted():
            await store.record_state(db, self.sandbox, self.account, now, "halted", [])
            return
        symbols = await adapter.spot_usdt_symbols()
        prices = ticker_index(await adapter.spot_tickers(), now)
        bids = {
            row["symbol"]: Decimal(row["bidPrice"])
            for row in await adapter.spot_book_tickers()
            if row["symbol"] in symbols and Decimal(row["bidPrice"]) > 0
        } if active else {}
        candidates = universe(symbols, prices, self.config)
        balances = await adapter.balances()
        equity = sum(
            (amounts["free"] + amounts["locked"]) * (ONE if asset == "USDT" else prices.get(asset + "USDT", (ZERO,))[0])
            for asset, amounts in balances.items()
        )
        dust_closed = set()
        for trade in active:
            symbol, details = trade["symbol"], trade["details"]
            if trade["state"] != "open" or trade["id"] in pending_ids or symbol not in prices or symbol not in symbols:
                continue
            bid = bids.get(symbol)
            if bid is None:
                continue
            filters = symbols[symbol][1]
            remaining = Decimal(details["remaining"])
            if is_dust(filters, bid, remaining):
                await self.close(trade, dict(details), now, "dust")
                dust_closed.add(trade["id"])
                continue
            reason = exit_trigger(details, prices[symbol][0], now, self.config)
            if reason:
                available = balances.get(details["base"], {}).get("free", ZERO)
                terms = order_terms(filters, bid, min(available, remaining), "SELL")
                if terms:
                    await self.submit(trade, "SELL", reason, terms, now)

        previous = (await db.execute(select(store.state).where(store.state.c.sandbox == self.sandbox))).mappings().first()
        hour_start = now.replace(minute=0, second=0, microsecond=0)
        active = [trade for trade in active if trade["id"] not in dust_closed]
        slots = self.config.max_positions - len(active)
        if slots > 0 and (not previous or previous["account"] != self.account
                          or previous["status"] != "running" or previous["updated_at"] < hour_start):
            await self.entries(now, slots, active, candidates, symbols, prices, balances, equity)
        marks = {
            symbol: {"price": str(prices[symbol][0]), "tick_size": format(symbols[symbol][1].tick_size, "f"),
                     "observed_at": prices[symbol][2].isoformat()}
            for symbol in set(candidates) | {row["symbol"] for row in active}
            if symbol in symbols and symbol in prices
        }
        await store.record_state(db, self.sandbox, self.account, now, "running", candidates, marks=marks)

    async def entries(self, now, slots, active, candidates, symbols, prices, balances, equity):
        db = self.db
        free = balances.get("USDT", {}).get("free", ZERO)
        if free <= 0:
            return
        historical = (await db.execute(store.recent(self.sandbox, self.account))).mappings().all()
        learned = (store.statistics(historical, "symbol"), store.statistics(historical, "setup"))
        news = (await db.execute(select(store.news).where(store.news.c.sandbox == self.sandbox))).mappings().first()
        hour = now.replace(minute=0, second=0, microsecond=0)
        attempted = set((await db.execute(select(store.trades.c.symbol).where(
            *store.scope(self.sandbox, self.account), store.trades.c.created_at >= hour,
        ))).scalars()) | {row["symbol"] for row in active}
        semaphore = asyncio.Semaphore(5)

        async def analyze(symbol):
            async with semaphore:
                try:
                    rows = await self.adapter.spot_klines(symbol, interval="1h", limit=100)
                except (exchange.ExchangeError, exchange.ExchangeUnavailable):
                    return None
            ta = entry_signal(rows, symbol, learned, now)
            scale, news_snapshot = sentiment_filter(news, symbol, now)
            return (symbol, ta, scale, news_snapshot) if ta and scale > 0 else None

        pairs = [result for result in await asyncio.gather(*(
            analyze(symbol) for symbol in candidates if symbol not in attempted
        )) if result is not None]
        pairs.sort(key=lambda row: (-Decimal(row[1][1]["score"]), row[0]))
        for symbol, (setup, signal), scale, news_snapshot in pairs:
            if slots <= 0:
                break
            budget = min(equity * self.config.risk_pct / 100 * scale, free / Decimal("1.002"))
            base, filters = symbols[symbol]
            reference = prices[symbol][0]
            if abs(reference / Decimal(signal["close"]) - ONE) > Decimal(".05"):
                continue
            terms = order_terms(filters, reference, budget, "BUY")
            if terms is None:
                continue
            accepted = await self.submit(
                {"id": uuid4(), "symbol": symbol, "setup": setup,
                 "details": {"base": base, "fees": {},
                             "signal": signal, "news": news_snapshot}},
                "BUY", "ta_entry", terms, now, new=True,
            )
            if accepted:
                free -= terms[0] * terms[1] * Decimal("1.002")
                slots -= 1


async def tick(ctx):
    if not enabled():
        return
    config, sandbox = Config.from_env(), exchange.sandbox()
    keys = exchange.credentials()
    if not keys:
        return
    now = datetime.now(timezone.utc)
    async with httpx.AsyncClient(timeout=10, follow_redirects=False) as http, ctx["engine"].connect() as db:
        # The training executor never resolves a per-user or mainnet adapter.
        adapter = exchange.BinanceSpotAdapter(http, *keys, exchange.SANDBOX_URLS[sandbox])
        locked = await db.scalar(text("SELECT pg_try_advisory_lock(48105211)"))
        await db.commit()
        if not locked:
            return
        account = account_key(sandbox, None, keys[0])
        try:
            account = account_key(sandbox, await adapter.account_id(), keys[0])
            previous = (await db.execute(select(store.trades.c.account).where(
                store.trades.c.sandbox == sandbox, store.trades.c.account != account,
                store.trades.c.state.in_(("opening", "open")),
            ).limit(1))).scalar()
            if previous:
                await store.record_state(db, sandbox, previous, now, "account_changed", [])
                return
            await Engine(db, adapter, sandbox, account, config).tick(now)
        except (exchange.ExchangeError, exchange.ExchangeUnavailable):
            await db.rollback()
            previous = (await db.execute(select(store.state).where(
                store.state.c.sandbox == sandbox,
            ))).mappings().first()
            await store.record_state(db, sandbox, previous["account"] if previous else account,
                                     now, "exchange_unavailable", previous["universe"] if previous else [])
            logger.warning("Sandbox training exchange unavailable (%s)", sandbox)
        finally:
            await db.rollback()
            await db.execute(text("SELECT pg_advisory_unlock(48105211)"))
            await db.commit()
