from sqlalchemy import select

from .database import funding_rates
from .research_data import attach_funding_rows
from .schemas import INTERVAL_SECONDS


async def attach_funding(connection, symbol, interval, rows) -> list[dict]:
    """Attach each bar's newly available funding prints without looking ahead."""
    result = await connection.execute(
        select(funding_rates.c.funding_time, funding_rates.c.rate)
        .where(funding_rates.c.symbol == symbol)
        .order_by(funding_rates.c.funding_time)
    )
    prints = [
        (int(row.funding_time.timestamp() * 1000), row.rate)
        for row in result
    ]
    attached = attach_funding_rows(rows, prints, step_ms=INTERVAL_SECONDS[interval] * 1000)
    for original, bar in zip(rows, attached, strict=True):
        if "open_ms" not in original:
            bar.pop("open_ms", None)
    return attached
