import asyncio

import pytest

from backend import worker_healthcheck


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
            await worker_healthcheck.docker_health(redis, sleep=stop)

    asyncio.run(run())
    assert redis.writes == [(
        worker_healthcheck.DOCKER_HEALTH_KEY,
        worker_healthcheck.DOCKER_HEALTH_TTL_MS,
        "alive",
    )]


@pytest.mark.parametrize(("exists", "expected"), [(1, 0), (0, 1)])
def test_lightweight_healthcheck_reads_sentinel(monkeypatch, exists, expected):
    class FakeClient:
        closed = False

        async def exists(self, _key):
            return exists

        async def aclose(self):
            self.closed = True

    client = FakeClient()
    seen = {}

    def from_url(url, **kwargs):
        seen["url"] = url
        seen["kwargs"] = kwargs
        return client

    monkeypatch.setenv("QT_REDIS_URL", "redis://:password@redis:6379/0")
    monkeypatch.setattr(worker_healthcheck.redis, "from_url", from_url)

    assert asyncio.run(worker_healthcheck.check()) == expected
    assert seen == {
        "url": "redis://:password@redis:6379/0",
        "kwargs": {"socket_connect_timeout": 2, "socket_timeout": 2},
    }
    assert client.closed
