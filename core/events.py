"""Progress events for one analysis: worker publishes, the API streams (SSE).

Why a Redis *Stream* and not pub/sub: pub/sub forgets a message the moment
it is sent, so a browser that connects late (or reconnects after a network
blip) would miss steps. A stream keeps the events, each with an id; the SSE
endpoint replays everything after the `Last-Event-ID` the browser sends back
on reconnect, so the client never misses or duplicates an event.

Each analysis gets its own stream (`analysis:<id>:events`), capped at
MAX_EVENTS and expiring after `events_ttl_s`; Postgres stays the source of
truth for results, the stream is only for live progress.
"""

import asyncio
import json
import uuid
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Protocol

from redis.asyncio import Redis

MAX_EVENTS = 1000

# redis-py 8 defaults every socket read to a 5 s timeout, which kills a
# blocking XREAD that waits longer ("Timeout reading from redis"). So the
# bus's client gets an explicit, longer timeout, and blocking reads are capped
# safely below it.
SOCKET_TIMEOUT_S = 30
MAX_BLOCK_MS = (SOCKET_TIMEOUT_S - 5) * 1000

# Events after which the run is idle until a person acts (or finished).
TERMINAL_EVENTS = frozenset({"awaiting_decision", "completed", "failed"})


@dataclass(frozen=True)
class Event:
    id: str  # Redis stream id "<ms>-<seq>": ordered, and what Last-Event-ID echoes
    event: str
    data: dict[str, Any]


def _order(event_id: str) -> tuple[int, int]:
    ms, _, seq = event_id.partition("-")
    return int(ms), int(seq or 0)


class EventBus(Protocol):
    async def publish(self, analysis_id: uuid.UUID, event: str, data: dict[str, Any]) -> str: ...

    async def read(
        self, analysis_id: uuid.UUID, after: str | None, *, block_ms: int | None = None
    ) -> list[Event]:
        """Events with an id greater than `after` (all when None). With
        block_ms, wait up to that long for the first new one."""
        ...


class NullEventBus:
    """For callers that don't stream (the CLI, most tests)."""

    async def publish(self, analysis_id: uuid.UUID, event: str, data: dict[str, Any]) -> str:
        return "0-0"

    async def read(
        self, analysis_id: uuid.UUID, after: str | None, *, block_ms: int | None = None
    ) -> list[Event]:
        return []


class RedisEventBus:
    def __init__(self, redis: Redis, *, ttl_s: int) -> None:
        self._redis = redis
        self._ttl_s = ttl_s

    async def aclose(self) -> None:
        await self._redis.aclose()

    @staticmethod
    def key(analysis_id: uuid.UUID) -> str:
        return f"analysis:{analysis_id}:events"

    async def publish(self, analysis_id: uuid.UUID, event: str, data: dict[str, Any]) -> str:
        key = self.key(analysis_id)
        payload = {"event": event, "data": json.dumps(data, default=str, ensure_ascii=False)}
        async with self._redis.pipeline(transaction=True) as pipe:
            pipe.xadd(key, payload, maxlen=MAX_EVENTS, approximate=True)  # type: ignore[arg-type]
            pipe.expire(key, self._ttl_s)
            event_id, _ = await pipe.execute()
        return event_id.decode() if isinstance(event_id, bytes) else str(event_id)

    async def read(
        self, analysis_id: uuid.UUID, after: str | None, *, block_ms: int | None = None
    ) -> list[Event]:
        # RESP2 reply: [(stream, [(id, {field: value}), ...])]
        block = min(block_ms, MAX_BLOCK_MS) if block_ms else None
        reply: Any = await self._redis.xread(
            {self.key(analysis_id): after or "0-0"}, block=block, count=100
        )
        events = []
        for _stream, entries in reply or []:
            for raw_id, fields in entries:
                f = {_s(k): _s(v) for k, v in fields.items()}
                events.append(Event(_s(raw_id), f["event"], json.loads(f["data"])))
        return events


def _s(value: bytes | str) -> str:
    return value.decode() if isinstance(value, bytes) else value


class InMemoryEventBus:
    """Same semantics as RedisEventBus, for tests (one process, one loop)."""

    def __init__(self) -> None:
        self._events: dict[uuid.UUID, list[Event]] = defaultdict(list)
        self._seq = 0
        self._changed = asyncio.Condition()

    async def publish(self, analysis_id: uuid.UUID, event: str, data: dict[str, Any]) -> str:
        self._seq += 1
        e = Event(f"{self._seq}-0", event, json.loads(json.dumps(data, default=str)))
        async with self._changed:
            self._events[analysis_id].append(e)
            self._changed.notify_all()
        return e.id

    def _after(self, analysis_id: uuid.UUID, after: str | None) -> list[Event]:
        events = self._events.get(analysis_id, [])
        if after is None:
            return list(events)
        return [e for e in events if _order(e.id) > _order(after)]

    async def read(
        self, analysis_id: uuid.UUID, after: str | None, *, block_ms: int | None = None
    ) -> list[Event]:
        if (found := self._after(analysis_id, after)) or not block_ms:
            return found
        async with self._changed:
            try:
                await asyncio.wait_for(
                    self._changed.wait_for(lambda: bool(self._after(analysis_id, after))),
                    block_ms / 1000,
                )
            except TimeoutError:
                return []
        return self._after(analysis_id, after)

    def all(self, analysis_id: uuid.UUID) -> list[Event]:
        return list(self._events.get(analysis_id, []))


def redis_event_bus(redis_url: str, ttl_s: int) -> RedisEventBus:
    return RedisEventBus(Redis.from_url(redis_url, socket_timeout=SOCKET_TIMEOUT_S), ttl_s=ttl_s)


@lru_cache
def get_event_bus() -> RedisEventBus:
    """FastAPI dependency: one Redis client per API process (it pools)."""
    from core.config import get_settings

    settings = get_settings()
    return redis_event_bus(settings.redis_url, settings.events_ttl_s)
