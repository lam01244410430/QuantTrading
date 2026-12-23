from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_EVEN

from sqlalchemy import Numeric, and_, case, func, select

from . import market, trading
from .bots import INTERVALS
from .database import candles, paper_account_movements, paper_bot_intents, paper_bots, paper_trade_orders
from .schemas import ExecutionCostBot, ExecutionCostRow, ExecutionCosts

MIN_FILLS = 30
ZERO = Decimal("0")
TEN_THOUSAND = Decimal("10000")


@dataclass(frozen=True)
class ExecutionCostSample:
    slippage_bps: Decimal
    fee_rate: Decimal
    delay_seconds: Decimal


def _cost_sample(
    action: str,
    fill_price: Decimal,
    filled_quantity: Decimal,
    fee: Decimal,
    reference_price: Decimal,
    delay_seconds: Decimal,
) -> ExecutionCostSample:
    if action == "BUY":
        slippage_bps = TEN_THOUSAND * (fill_price / reference_price - Decimal("1"))
    else:
        slippage_bps = TEN_THOUSAND * (Decimal("1") - fill_price / reference_price)
    fee_rate = fee / (fill_price * filled_quantity)
    return ExecutionCostSample(slippage_bps, fee_rate, delay_seconds)


def _quantile(values: Sequence[Decimal], probability: Decimal) -> Decimal:
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    position = Decimal(len(ordered) - 1) * probability
    lower = int(position)
    fraction = position - lower
    upper = min(lower + 1, len(ordered) - 1)
    return ordered[lower] + (ordered[upper] - ordered[lower]) * fraction


def _decimal_text(value: Decimal, places: int) -> str:
    quantum = Decimal(1).scaleb(-places)
    return format(value.quantize(quantum, rounding=ROUND_HALF_EVEN), f".{places}f")


def _configured_text(value: Decimal) -> str:
    """Canonical non-secret execution configuration for forward-evidence comparisons."""
    return format(value.normalize(), "f")


def summarize_costs(samples: Sequence[ExecutionCostSample]) -> ExecutionCostRow:
    fills = len(samples)
    if not fills:
        return ExecutionCostRow(fills=0)

    slippage = [sample.slippage_bps for sample in samples]
    fee_rates = [sample.fee_rate for sample in samples]
    delays = [sample.delay_seconds for sample in samples]
    mean_slippage = sum(slippage, ZERO) / fills
    mean_fee_rate = sum(fee_rates, ZERO) / fills
    stderr = None
    if fills >= 2:
        sample_variance = sum(
            ((value - mean_slippage) ** 2 for value in slippage), ZERO,
        ) / (fills - 1)
        stderr = sample_variance.sqrt() / Decimal(fills).sqrt()

    return ExecutionCostRow(
        fills=fills,
        slippage_bps_mean=_decimal_text(mean_slippage, 2),
        slippage_bps_median=_decimal_text(_quantile(slippage, Decimal("0.5")), 2),
        slippage_bps_p10=_decimal_text(_quantile(slippage, Decimal("0.1")), 2),
        slippage_bps_p90=_decimal_text(_quantile(slippage, Decimal("0.9")), 2),
        slippage_bps_stderr=_decimal_text(stderr, 2) if stderr is not None else None,
        fee_rate_mean=_decimal_text(mean_fee_rate, 8),
        delay_seconds_median=_decimal_text(_quantile(delays, Decimal("0.5")), 2),
    )


def cost_suggestions(overall: ExecutionCostRow) -> tuple[str | None, str | None]:
    if overall.fills < MIN_FILLS:
        return None, None
    mean_slippage = Decimal(overall.slippage_bps_mean or "0")
    return (
        overall.fee_rate_mean,
        _decimal_text(min(Decimal("1000"), max(ZERO, mean_slippage)), 2),
    )


async def execution_costs(engine, username: str, lookback_days: int) -> ExecutionCosts:
    since = datetime.now(timezone.utc) - timedelta(days=lookback_days)
    next_open = case(
        *[
            (paper_bot_intents.c.timeframe == timeframe, paper_bot_intents.c.open_ts + interval)
            for timeframe, interval in INTERVALS.items()
        ],
        else_=None,
    )
    linked = paper_bot_intents.join(
        paper_trade_orders,
        paper_bot_intents.c.order_id == paper_trade_orders.c.id,
    )
    query = (
        select(
            paper_bot_intents.c.bot_id,
            paper_bot_intents.c.symbol,
            paper_bot_intents.c.timeframe,
            paper_bot_intents.c.action,
            paper_bot_intents.c.open_ts,
            paper_trade_orders.c.filled_quantity,
            paper_trade_orders.c.fill_price,
            paper_trade_orders.c.fee,
            paper_trade_orders.c.filled_at,
            next_open.label("next_open_ts"),
            candles.c.open.label("reference_open"),
        )
        .select_from(linked.outerjoin(
            candles,
            and_(
                candles.c.exchange == market.EXCHANGE,
                candles.c.market == market.MARKET,
                candles.c.symbol == paper_bot_intents.c.symbol,
                candles.c.timeframe == paper_bot_intents.c.timeframe,
                candles.c.open_ts == next_open,
            ),
        ))
        .where(
            paper_bot_intents.c.market == market.MARKET,
            paper_trade_orders.c.username == username,
            paper_trade_orders.c.status == "filled",
            paper_trade_orders.c.type == "MARKET",
            paper_trade_orders.c.filled_quantity > 0,
            paper_trade_orders.c.fill_price.is_not(None),
            paper_trade_orders.c.filled_at >= since,
        )
    )
    hedges = (
        select(
            paper_account_movements.c.bot_id,
            paper_account_movements.c.kind,
            func.count().label("count"),
            func.coalesce(func.sum(paper_account_movements.c.fee_usdt), 0).label("fees"),
            func.coalesce(func.sum(paper_account_movements.c.free_delta), 0).label("free_delta"),
            func.coalesce(func.sum(case(
                # A close trades at its exit price; `notional` there is the opening notional.
                (
                    paper_account_movements.c.kind == "hedge_close",
                    paper_account_movements.c.detail["qty"].astext.cast(Numeric)
                    * paper_account_movements.c.detail["exit_price"].astext.cast(Numeric),
                ),
                else_=paper_account_movements.c.detail["notional"].astext.cast(Numeric),
            )), 0).label("notional"),
        )
        .where(
            paper_account_movements.c.username == username,
            # A deleted bot's intents (and so its spot fills) are gone; report only bots that exist.
            paper_account_movements.c.bot_id.in_(
                select(paper_bots.c.id).where(paper_bots.c.username == username)
            ),
            paper_account_movements.c.kind.in_(("hedge_open", "hedge_close", "hedge_funding")),
            paper_account_movements.c.occurred_at >= since,
        )
        .group_by(paper_account_movements.c.bot_id, paper_account_movements.c.kind)
    )

    async with engine.connect() as connection:
        result = await connection.execute(query)
        rows = result.mappings().all()
        hedge_rows = (await connection.execute(hedges)).mappings().all()
        names = dict((await connection.execute(
            select(paper_bots.c.id, paper_bots.c.name).where(paper_bots.c.username == username),
        )).all())

    bots: dict = defaultdict(lambda: {
        "fills": 0, "measured_fills": 0, "hedge_actions": 0,
        "turnover": ZERO, "fees": ZERO, "slippage": ZERO, "funding": ZERO,
    })
    for row in rows:
        bot = bots[row["bot_id"]]
        notional = Decimal(row["fill_price"]) * Decimal(row["filled_quantity"])
        bot["fills"] += 1
        bot["turnover"] += notional
        bot["fees"] += Decimal(row["fee"] or ZERO)
        reference = row["reference_open"]
        if reference is not None and Decimal(reference) > ZERO and row["next_open_ts"] is not None:
            bot["measured_fills"] += 1
            bot["slippage"] += (Decimal(row["fill_price"]) - Decimal(reference)) * Decimal(row["filled_quantity"]) * (
                1 if row["action"] == "BUY" else -1
            )
    for row in hedge_rows:
        bot = bots[row["bot_id"]]
        if row["kind"] == "hedge_funding":
            bot["funding"] += Decimal(row["free_delta"])
            continue
        bot["hedge_actions"] += row["count"]
        bot["turnover"] += Decimal(row["notional"])
        bot["fees"] += Decimal(row["fees"])

    samples: list[ExecutionCostSample] = []
    grouped: dict[tuple[str, str], list[ExecutionCostSample]] = defaultdict(list)
    excluded_no_reference = 0
    for row in rows:
        reference_price = row["reference_open"]
        next_open_ts = row["next_open_ts"]
        if reference_price is None or Decimal(reference_price) <= ZERO or next_open_ts is None:
            excluded_no_reference += 1
            continue
        sample = _cost_sample(
            row["action"],
            Decimal(row["fill_price"]),
            Decimal(row["filled_quantity"]),
            Decimal(row["fee"] or ZERO),
            Decimal(reference_price),
            Decimal(str((row["filled_at"] - next_open_ts).total_seconds())),
        )
        samples.append(sample)
        grouped[(row["symbol"], row["timeframe"])].append(sample)

    overall = summarize_costs(samples)
    summaries = [
        (key, summarize_costs(group))
        for key, group in grouped.items()
    ]
    summaries.sort(key=lambda item: (-item[1].fills, item[0][0], item[0][1]))
    suggested_fee_rate, suggested_slippage_bps = cost_suggestions(overall)

    return ExecutionCosts(
        lookback_days=lookback_days,
        min_fills=MIN_FILLS,
        configured_maker_fee_rate=_configured_text(trading.FEES.maker_rate),
        configured_taker_fee_rate=_configured_text(trading.FEES.taker_rate),
        configured_slippage_bps=_configured_text(trading.SLIPPAGE_BPS),
        configured_depth_participation=_configured_text(trading.PARTICIPATION),
        overall=overall,
        rows=[
            row.model_copy(update={"symbol": symbol, "interval": timeframe})
            for (symbol, timeframe), row in summaries
        ],
        excluded_no_reference=excluded_no_reference,
        suggested_fee_rate=suggested_fee_rate,
        suggested_slippage_bps=suggested_slippage_bps,
        bots=sorted(
            (
                ExecutionCostBot(
                    bot_id=bot_id,
                    name=names.get(bot_id),
                    fills=bot["fills"],
                    measured_fills=bot["measured_fills"],
                    hedge_actions=bot["hedge_actions"],
                    turnover_usdt=_decimal_text(bot["turnover"], 8),
                    fees_usdt=_decimal_text(bot["fees"], 8),
                    slippage_usdt=_decimal_text(bot["slippage"], 8),
                    funding_usdt=_decimal_text(bot["funding"], 8),
                    net_cost_usdt=_decimal_text(bot["fees"] + bot["slippage"] - bot["funding"], 8),
                )
                for bot_id, bot in bots.items()
            ),
            key=lambda row: (-Decimal(row.net_cost_usdt), str(row.bot_id)),
        ),
    )
