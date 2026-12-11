from typing import Literal

from fastapi import APIRouter, Depends, Response, status
from pydantic import BaseModel

from apps.api.health import HealthCheck, get_health_checks, run_checks
from core.config import get_settings

router = APIRouter(tags=["ops"])


class HealthResponse(BaseModel):
    status: Literal["ok", "degraded"]
    checks: dict[str, str]


@router.get("/health", response_model=HealthResponse)
async def health(
    response: Response,
    checks: dict[str, HealthCheck] = Depends(get_health_checks),
) -> HealthResponse:
    """Readiness check: 200 if every dependency answers, 503 otherwise.

    503 (not 200 with a flag) so Docker / load balancers can act on it directly.
    """
    results = await run_checks(checks, get_settings().health_check_timeout_s)
    ok = all(v == "ok" for v in results.values())
    if not ok:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return HealthResponse(status="ok" if ok else "degraded", checks=results)
