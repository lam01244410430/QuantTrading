from collections import defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from .database import training_news, training_orders, training_state, training_trades

news, orders, state, trades = training_news, training_orders, training_state, training_trades


def scope(sandbox, account):
    return (trades.c.sandbox == sandbox, trades.c.account == account)


def recent(sandbox, account):
    return select(trades).where(*scope(sandbox, account), trades.c.state == "closed").order_by(
        trades.c.closed_at.desc(), trades.c.id,
    ).limit(500)


async def record_state(db, sandbox, account, now, status, universe, *, marks=None):
    values = dict(account=account, updated_at=now, status=status, universe=universe, marks=marks or {})
    await db.execute(insert(state).values(sandbox=sandbox, **values).on_conflict_do_update(
        index_elements=[state.c.sandbox], set_=values,
    ))
    await db.commit()


def statistics(rows, field):
    grouped = defaultdict(list)
    for row in rows:
        grouped[row[field]].append(row["details"])
    result = {}
    for key, details in sorted(grouped.items()):
        returns = [Decimal(item["net_pct"]) for item in details]
        # Eight neutral observations shrink small samples toward the baseline.
        adjusted = sum((max(Decimal("-10"), min(Decimal("10"), value)) for value in returns), Decimal(0))
        weight = max(Decimal(".75"), min(Decimal("1.25"), 1 + adjusted / (len(returns) + 8) / 10))
        result[key] = {
            "trades": len(details), "wins": sum(value > 0 for value in returns),
            "net_pnl": str(sum(Decimal(item["net_pnl"]) for item in details)),
            "weight": str(round(weight, 4)),
        }
    return result


def trade_view(row):
    details = row["details"]
    return {
        "id": row["id"], "symbol": row["symbol"], "setup": row["setup"], "state": row["state"],
        "created_at": row["created_at"], "closed_at": row["closed_at"], "details": details,
    }


def current_mark_price(mark, now):
    observed = mark.get("observed_at")
    return mark["price"] if observed and now - datetime.fromisoformat(observed) <= timedelta(minutes=3) else None


def position_view(row, mark, now):
    view = dict(trade_view(row), tick_size=mark.get("tick_size"), mark_at=mark.get("observed_at"),
                current_price=current_mark_price(mark, now), unrealized_pnl=None, unrealized_pct=None)
    if view["current_price"] is not None and row["state"] == "open":
        details = row["details"]
        remaining = Decimal(details["remaining"])
        quantity = Decimal(details["qty"])
        basis = Decimal(details["cost"]) * remaining / quantity if quantity else Decimal(0)
        if basis > 0:
            pnl = remaining * Decimal(mark["price"]) - basis
            view.update(unrealized_pnl=str(pnl), unrealized_pct=str(pnl / basis * 100))
    return view


async def order_activity(db, sandbox, account, symbol=None):
    scoped = select(orders, trades.c.symbol).join(trades, orders.c.trade_id == trades.c.id).where(*scope(sandbox, account))
    if symbol:
        scoped = scoped.where(trades.c.symbol == symbol)
    pending = (await db.execute(scoped.where(orders.c.state == "pending")
                                .order_by(orders.c.created_at.desc(), orders.c.id))).mappings()
    def view(row):
        details = row["details"]
        filled = "0" if row["state"] == "unfilled" else None
        if details.get("fills"):
            filled = str(sum(Decimal(fill["quantity"]) for fill in details["fills"]))
        return {**{key: row[key] for key in ("id", "symbol", "side", "created_at", "state")},
                "quantity": details.get("quantity"), "price": details.get("price"), "filled_quantity": filled}

    pending_orders = [view(row) for row in pending]
    history = (await db.execute(scoped.where(orders.c.state != "pending")
                                 .order_by(orders.c.created_at.desc(), orders.c.id).limit(30))).mappings()
    filled_at = orders.c.details["filled_at"].astext
    filled = (await db.execute(scoped.where(orders.c.state == "settled", filled_at.is_not(None))
                               .order_by(filled_at.desc(), orders.c.id).limit(30))).mappings()
    fills = [dict(execution, order_id=row["id"], symbol=row["symbol"], side=row["side"])
             for row in filled for execution in row["details"]["fills"]]
    fills.sort(key=lambda fill: fill["filled_at"], reverse=True)
    return pending_orders, [view(row) for row in history], fills[:30]


async def overview(engine, sandbox, running, configured, *, symbol=None):
    response = dict(sandbox=sandbox, enabled=running, status="disabled", updated_at=None, universe=[],
                    symbol_mark_price=None, positions=[], total_unrealized_pnl=None,
                    pending_orders=[], order_history=[], recent_fills=[],
                    by_symbol={}, by_setup={}, news=None)
    if not sandbox:
        return response
    async with engine.connect() as db:
        row = (await db.execute(select(state).where(state.c.sandbox == sandbox))).mappings().first()
        response["status"] = "waiting" if running and configured else "keys_missing" if running else "disabled"
        if row:
            response.update(updated_at=row["updated_at"], universe=row["universe"])
            if running and configured:
                response["status"] = row["status"]
            active = (await db.execute(select(trades).where(
                *scope(sandbox, row["account"]), trades.c.state.in_(("open", "opening")),
            ).order_by(trades.c.created_at.desc()))).mappings().all()
            closed = (await db.execute(recent(sandbox, row["account"]))).mappings().all()
            now = datetime.now(timezone.utc)
            positions = [position_view(item, row["marks"].get(item["symbol"], {}), now) for item in active]
            pnls = [Decimal(position["unrealized_pnl"]) for position in positions
                    if position["unrealized_pnl"] is not None]
            pending, history, fills = await order_activity(db, sandbox, row["account"], symbol)
            response.update(symbol_mark_price=current_mark_price(row["marks"].get(symbol, {}), now) if symbol else None,
                            positions=positions, total_unrealized_pnl=str(sum(pnls)) if pnls else None,
                            pending_orders=pending, order_history=history, recent_fills=fills,
                            by_symbol=statistics(closed, "symbol"), by_setup=statistics(closed, "setup"))
        latest = (await db.execute(select(news.c.observed_at, news.c.sentiment).where(
            news.c.sandbox == sandbox,
        ))).mappings().first()
        if latest:
            response["news"] = dict(latest)
    return response


async def lessons(engine, sandbox, limit, offset):
    if not sandbox:
        return []
    async with engine.connect() as db:
        account = await db.scalar(select(state.c.account).where(state.c.sandbox == sandbox))
        if not account:
            return []
        rows = (await db.execute(recent(sandbox, account).limit(limit).offset(offset))).mappings().all()
        return [trade_view(item) for item in rows]
