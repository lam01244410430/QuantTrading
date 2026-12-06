from collections import defaultdict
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


async def record_state(db, sandbox, account, now, status, universe):
    values = dict(account=account, updated_at=now, status=status, universe=universe)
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


async def overview(engine, sandbox, running, configured):
    response = dict(sandbox=sandbox, enabled=running, status="disabled", updated_at=None, universe=[],
                    positions=[], by_symbol={}, by_setup={}, news=None)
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
            response.update(positions=[trade_view(item) for item in active],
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
