import asyncio

import pytest

from backend import worker


class FakeRedis:
    def __init__(self):
        self.writes = []

    async def psetex(self, key, ttl_ms, value):
        self.writes.append((key, ttl_ms, value))


def test_docker_health_writes_custom_sentinel_before_sleeping():
    redis = FakeRedis()

    async def stop(_seconds):
        raise asyncio.CancelledError

    async def run():
        with pytest.raises(asyncio.CancelledError):
            await worker.docker_health(redis, sleep=stop)

    asyncio.run(run())
    assert redis.writes == [(worker.DOCKER_HEALTH_KEY, worker.DOCKER_HEALTH_TTL_MS, "alive")]
