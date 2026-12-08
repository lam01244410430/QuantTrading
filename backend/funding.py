from sqlalchemy import select

from .database import funding_rates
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
    first_ms = prints[0][0] if prints else None
    step_ms = INTERVAL_SECONDS[interval] * 1000
    attached = []
    cursor = 0
    previous_close_ms = None
    for bar in rows:
        close_ms = int(bar["open_ts"].timestamp() * 1000) + step_ms - 1
        bucket = []
        while cursor < len(prints) and prints[cursor][0] <= close_ms:
            timestamp, rate = prints[cursor]
            if previous_close_ms is not None and timestamp > previous_close_ms:
                bucket.append((timestamp, rate))
            cursor += 1
        attached.append({
            **bar,
            "close_ms": close_ms,
            "funding": bucket,
            "funding_first_ms": first_ms,
        })
        previous_close_ms = close_ms
    return attached
