"""Dependency checks used by GET /health.

Each check is an async callable that raises on failure. They are collected in a
dict and injected via FastAPI's dependency system, so tests can swap in fakes
without Docker (see tests/test_health.py).
"""

import asyncio
from collections.abc import Awaitable, Callable

import boto3
from redis.asyncio import Redis
from sqlalchemy import text

from core.config import get_settings
from db.session import get_engine

HealthCheck = Callable[[], Awaitable[None]]


async def check_db() -> None:
    async with get_engine().connect() as conn:
        await conn.execute(text("SELECT 1"))


async def check_redis() -> None:
    client = Redis.from_url(get_settings().redis_url)
    try:
        await client.ping()
    finally:
        await client.aclose()


async def check_minio() -> None:
    s = get_settings()

    def _head_bucket() -> None:
        # boto3 is sync; run it in a thread so we don't block the event loop.
        s3 = boto3.client(
            "s3",
            endpoint_url=s.s3_endpoint_url,
            aws_access_key_id=s.s3_access_key,
            aws_secret_access_key=s.s3_secret_key,
        )
        s3.head_bucket(Bucket=s.s3_bucket)

    await asyncio.to_thread(_head_bucket)


def get_health_checks() -> dict[str, HealthCheck]:
    return {"db": check_db, "redis": check_redis, "minio": check_minio}


async def run_checks(checks: dict[str, HealthCheck], timeout_s: float) -> dict[str, str]:
    """Run all checks concurrently; each gets its own timeout.

    Returns {"db": "ok", "redis": "error: TimeoutError", ...}. Error details are
    just the exception type, so /health never leaks hostnames or credentials.
    """

    async def _one(check: HealthCheck) -> str:
        try:
            await asyncio.wait_for(check(), timeout=timeout_s)
        except Exception as exc:
            return f"error: {type(exc).__name__}"
        return "ok"

    names = list(checks)
    results = await asyncio.gather(*(_one(checks[n]) for n in names))
    return dict(zip(names, results, strict=True))
