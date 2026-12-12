"""Event bus semantics, for the in-memory fake and real Redis (skipped if down)."""

import asyncio
import uuid
from collections.abc import AsyncIterator

import pytest
from redis.asyncio import Redis

from core.config import get_settings
from core.events import EventBus, InMemoryEventBus, RedisEventBus, redis_event_bus


@pytest.fixture(params=["memory", "redis"])
async def bus(request: pytest.FixtureRequest) -> AsyncIterator[EventBus]:
    if request.param == "memory":
        yield InMemoryEventBus()
        return
    probe = Redis.from_url(get_settings().redis_url)
    try:
        async with asyncio.timeout(1):
            await probe.ping()
    except Exception:
        pytest.skip("Redis not reachable; run `make up`")
    finally:
        await probe.aclose()
    # The production factory, so its client settings are what's tested.
    bus = redis_event_bus(get_settings().redis_url, ttl_s=60)
    yield bus
    await bus.aclose()


async def test_read_after_cursor(bus: EventBus) -> None:
    aid = uuid.uuid4()
    first = await bus.publish(aid, "status", {"status": "running"})
    await bus.publish(aid, "node", {"node": "load_tender", "n": 1})

    everything = await bus.read(aid, None)
    assert [(e.event, e.data) for e in everything] == [
        ("status", {"status": "running"}),
        ("node", {"node": "load_tender", "n": 1}),
    ]
    assert [e.event for e in await bus.read(aid, first)] == ["node"]
    assert await bus.read(aid, everything[-1].id) == []
    assert await bus.read(uuid.uuid4(), None) == []  # other analyses are separate


async def test_blocking_read_wakes_on_publish(bus: EventBus) -> None:
    aid = uuid.uuid4()
    cursor = await bus.publish(aid, "status", {})
    reader = asyncio.create_task(bus.read(aid, cursor, block_ms=5000))
    await asyncio.sleep(0.05)
    await bus.publish(aid, "completed", {"status": "completed"})
    events = await asyncio.wait_for(reader, 2)
    assert [e.event for e in events] == ["completed"]


async def test_blocking_read_times_out_empty(bus: EventBus) -> None:
    assert await bus.read(uuid.uuid4(), None, block_ms=50) == []


async def test_blocking_longer_than_redis_default_timeout(bus: EventBus) -> None:
    """Regression: redis-py 8's default 5 s socket timeout broke the SSE
    endpoint's 10 s blocking read. A quiet wait must return empty, not raise."""
    if isinstance(bus, InMemoryEventBus):
        pytest.skip("Redis client behaviour only")
    assert isinstance(bus, RedisEventBus)
    assert await bus.read(uuid.uuid4(), None, block_ms=5500) == []
