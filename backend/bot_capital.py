"""Per-bot paper capital: each bot's equity from its own fills and hedges, on its own capital (ADR 042).

Read-only accounting over the shared paper account. A bot's cash is its capital
minus what its spot fills spent plus what they returned, plus its hedge
movements; holdings and an open hedge are marked at the latest 1m close. A bot
that spends past its capital shows negative cash and `capital_exceeded`: the
shared account carried it, and the report says so instead of netting it away.
"""
from collections import defaultdict
from decimal import Decimal, localcontext

from sqlalchemy import func, select

from quanttrading.engine import ACCOUNTING

from . import trading
from .bots import _hedge_position_id
from .database import paper_account_movements, paper_bots, paper_trade_orders
from .schemas import PaperBotCapital, PaperBotCapitalReport

ZERO = Decimal("0")
HEDGE_KINDS = ("hedge_open", "hedge_funding", "hedge_close")


def _text(value: Decimal) -> str:
    return trading._text(trading._quantize(value))


def _open_hedge(state) -> dict | None:
    hedge = state.get("hedge") if isinstance(state, dict) else None
    if isinstance(hedge, dict) and hedge.get("status") == "open" and Decimal(str(hedge.get("qty", "0"))) > 0:
        return hedge
    return None


async def capital_report(engine, username: str) -> PaperBotCapitalReport:
    async with engine.begin() as connection:
        bots = (await connection.execute(
            select(paper_bots).where(paper_bots.c.username == username, paper_bots.c.venue == "paper")
            .order_by(paper_bots.c.created_at, paper_bots.c.id)
        )).mappings().all()
        ids = [bot["id"] for bot in bots]
        orders = (await connection.execute(
            select(
                paper_trade_orders.c.bot_id, paper_trade_orders.c.symbol, paper_trade_orders.c.side,
                func.sum(paper_trade_orders.c.filled_quantity).label("quantity"),
                func.sum(paper_trade_orders.c.filled_quantity * paper_trade_orders.c.fill_price).label("notional"),
                func.coalesce(func.sum(paper_trade_orders.c.fee), 0).label("fee"),
                func.count().label("fills"),
            )
            .where(
                paper_trade_orders.c.username == username,
                paper_trade_orders.c.bot_id.in_(ids),
                paper_trade_orders.c.filled_quantity > 0,
                paper_trade_orders.c.fill_price.is_not(None),
            )
            .group_by(paper_trade_orders.c.bot_id, paper_trade_orders.c.symbol, paper_trade_orders.c.side)
        )).mappings().all()
        movements = (await connection.execute(
            select(
                paper_account_movements.c.bot_id,
                func.sum(paper_account_movements.c.free_delta + paper_account_movements.c.locked_delta).label("net"),
                func.coalesce(func.sum(paper_account_movements.c.fee_usdt), 0).label("fee"),
            )
            .where(
                paper_account_movements.c.username == username,
                paper_account_movements.c.bot_id.in_(ids),
                paper_account_movements.c.kind.in_(HEDGE_KINDS),
            )
            .group_by(paper_account_movements.c.bot_id)
        )).mappings().all()
        journaled = {
            key for (key,) in (await connection.execute(
                select(paper_account_movements.c.event_key).where(
                    paper_account_movements.c.username == username,
                    paper_account_movements.c.kind == "hedge_open",
                    paper_account_movements.c.bot_id.in_(ids),
                )
            )).all()
        }
        symbols = {row["symbol"] for row in orders}
        symbols |= {hedge["symbol"] for bot in bots if (hedge := _open_hedge(bot["state"]))}
        marks = {}
        for symbol in sorted(symbols):
            row = await trading._latest_candle(connection, symbol)
            if row is not None:
                marks[symbol] = Decimal(row.close)
        # Read only: an account never seeded is still at its starting balance.
        balances = await trading._read_balances(connection, username)
        account_equity = await trading._equity_usdt(connection, balances) if balances else trading.STARTING_USDT

    spot = defaultdict(lambda: {"cash": ZERO, "fees": ZERO, "fills": 0, "holdings": defaultdict(lambda: ZERO)})
    for row in orders:
        entry = spot[row["bot_id"]]
        notional, fee = Decimal(row["notional"]), Decimal(row["fee"])
        quantity = Decimal(row["quantity"])
        sign = -1 if row["side"] == "BUY" else 1
        entry["cash"] += sign * notional - fee
        entry["fees"] += fee
        entry["fills"] += row["fills"]
        entry["holdings"][row["symbol"]] -= sign * quantity
    hedged = {row["bot_id"]: row for row in movements}

    reports: list[PaperBotCapital] = []
    with localcontext(ACCOUNTING):
        for bot in bots:
            capital = Decimal(bot["capital_usdt"] or bot["order_notional_usdt"])
            entry = spot[bot["id"]]
            hedge_row = hedged.get(bot["id"])
            hedge_net = Decimal(hedge_row["net"]) if hedge_row else ZERO
            fees = entry["fees"] + (Decimal(hedge_row["fee"]) if hedge_row else ZERO)
            cash = capital + entry["cash"] + hedge_net
            holdings_value, unmarked = ZERO, []
            for symbol, quantity in sorted(entry["holdings"].items()):
                if quantity == 0:
                    continue
                if symbol in marks:
                    holdings_value += quantity * marks[symbol]
                else:
                    unmarked.append(symbol)
            hedge_unrealized, journal_gap = ZERO, False
            hedge = _open_hedge(bot["state"])
            if hedge is not None:
                position_id = _hedge_position_id(bot["id"], hedge["opened_ts"])
                journal_gap = f"hedge_open:{position_id}" not in journaled
                if hedge["symbol"] in marks:
                    hedge_unrealized = Decimal(hedge["qty"]) * (Decimal(hedge["entry_price"]) - marks[hedge["symbol"]])
                else:
                    unmarked.append(hedge["symbol"])
            equity = cash + holdings_value + hedge_unrealized
            pnl = equity - capital
            reports.append(PaperBotCapital(
                bot_id=bot["id"],
                name=bot["name"],
                status=bot["status"],
                capital_usdt=_text(capital),
                cash_usdt=_text(cash),
                holdings_usdt=_text(holdings_value),
                hedge_unrealized_usdt=_text(hedge_unrealized),
                equity_usdt=_text(equity),
                pnl_usdt=_text(pnl),
                return_pct=_text(pnl / capital * 100),
                fees_usdt=_text(fees),
                fills=entry["fills"],
                capital_exceeded=cash < 0,
                hedge_journal_gap=journal_gap,
                unmarked_symbols=sorted(set(unmarked)),
            ))
        bots_pnl = sum((Decimal(report.pnl_usdt) for report in reports), ZERO)
        # Account equity carries an open hedge at its locked margin only, so compare it with bot
        # P&L before hedge marks; otherwise every open hedge shows up as unattributed.
        bots_realized = bots_pnl - sum((Decimal(report.hedge_unrealized_usdt) for report in reports), ZERO)
        account_pnl = account_equity - trading.STARTING_USDT
    return PaperBotCapitalReport(
        bots=reports,
        allocated_capital_usdt=_text(sum((Decimal(report.capital_usdt) for report in reports), ZERO)),
        account_equity_usdt=_text(account_equity),
        account_pnl_usdt=_text(account_pnl),
        bots_pnl_usdt=_text(bots_pnl),
        unattributed_pnl_usdt=_text(account_pnl - bots_realized),
    )
