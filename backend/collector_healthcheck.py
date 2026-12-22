"""Lightweight collector Docker healthcheck."""
import asyncio
import sys

from .worker_healthcheck import check_key

COLLECTOR_HEALTH_KEY = "qt:collector:binance:spot:alive"


if __name__ == "__main__":
    sys.exit(asyncio.run(check_key(COLLECTOR_HEALTH_KEY)))
