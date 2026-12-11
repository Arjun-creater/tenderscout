"""/health with fake dependency checks: no Docker needed."""

import asyncio
from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient

from apps.api.health import HealthCheck, get_health_checks, run_checks
from apps.api.main import create_app


async def _ok() -> None:
    return None


async def _boom() -> None:
    raise ConnectionRefusedError("postgres://secret-host")


async def _hang() -> None:
    await asyncio.sleep(10)


def _client_with(checks: dict[str, HealthCheck]) -> AsyncClient:
    app = create_app()
    app.dependency_overrides[get_health_checks] = lambda: checks
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


@pytest.fixture
async def healthy_client() -> AsyncIterator[AsyncClient]:
    async with _client_with({"db": _ok, "redis": _ok, "minio": _ok}) as c:
        yield c


async def test_health_ok(healthy_client: AsyncClient) -> None:
    r = await healthy_client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok", "checks": {"db": "ok", "redis": "ok", "minio": "ok"}}


async def test_health_degraded_returns_503_without_leaking_details() -> None:
    async with _client_with({"db": _boom, "redis": _ok}) as c:
        r = await c.get("/health")
    assert r.status_code == 503
    body = r.json()
    assert body["status"] == "degraded"
    assert body["checks"] == {"db": "error: ConnectionRefusedError", "redis": "ok"}
    assert "secret-host" not in r.text


async def test_slow_check_times_out_and_does_not_block_others() -> None:
    results = await run_checks({"slow": _hang, "fast": _ok}, timeout_s=0.05)
    assert results == {"slow": "error: TimeoutError", "fast": "ok"}
