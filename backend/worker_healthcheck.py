"""Lightweight worker container heartbeat and Docker healthcheck."""
import asyncio
import logging
import sys
from os import environ

import redis.asyncio as redis

logger = logging.getLogger(__name__)

DOCKER_HEALTH_KEY = "qt:worker:arq-health"
DOCKER_HEALTH_TTL_MS = 15_000
DOCKER_HEALTH_INTERVAL_SECONDS = 5.0


async def docker_health(redis_client, *, sleep=asyncio.sleep) -> None:
    """Keep the container health sentinel fresh independently of ARQ's polling loop."""
    while True:
        try:
            await redis_client.psetex(DOCKER_HEALTH_KEY, DOCKER_HEALTH_TTL_MS, "alive")
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.warning("Worker container heartbeat failed")
        await sleep(DOCKER_HEALTH_INTERVAL_SECONDS)


async def check_key(key: str) -> int:
    client = redis.from_url(
        environ["QT_REDIS_URL"], socket_connect_timeout=2, socket_timeout=2,
    )
    try:
        return 0 if await client.exists(key) else 1
    finally:
        await client.aclose()


async def check() -> int:
    return await check_key(DOCKER_HEALTH_KEY)


if __name__ == "__main__":
    sys.exit(asyncio.run(check()))
