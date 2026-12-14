"""FastAPI application entrypoint: `uvicorn apps.api.main:app`."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from apps.api.routes import analyses, auth, companies, health, matching, tenders
from core.config import get_settings, production_problems
from core.events import get_event_bus
from db.session import get_engine


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    yield
    # Close pooled DB and Redis connections cleanly on shutdown.
    await get_engine().dispose()
    if get_event_bus.cache_info().currsize:
        await get_event_bus().aclose()


def create_app() -> FastAPI:
    # App factory: tests build a fresh app and override dependencies on it.
    logging.basicConfig(level=get_settings().log_level)
    settings = get_settings()
    if problems := production_problems(settings):
        # Fail the deploy loudly rather than run live with dev secrets.
        raise RuntimeError("Not ready for production:\n- " + "\n- ".join(problems))
    production = settings.app_env == "production"
    if production and not settings.smtp_host:
        logging.getLogger(__name__).warning(
            "SMTP_HOST is unset: running without email (no password resets, no email digest)"
        )
    app = FastAPI(
        title="TenderScout API",
        version="0.1.0",
        lifespan=lifespan,
        # On a live site the interactive docs would map every route for anyone
        # (they are reachable through the web app's /api rewrite).
        docs_url=None if production else "/docs",
        redoc_url=None if production else "/redoc",
        openapi_url=None if production else "/openapi.json",
    )
    # The web app (Next.js) calls the API from the browser, including the SSE
    # stream, so its origin must be allowed. Only that origin: no wildcard.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[o.strip() for o in settings.web_origins.split(",") if o.strip()],
        allow_methods=["GET", "POST", "PATCH", "DELETE"],
        allow_headers=["Content-Type", "Last-Event-ID", "Authorization"],
    )
    app.include_router(health.router)
    app.include_router(auth.router)
    app.include_router(tenders.router)
    app.include_router(analyses.router)
    app.include_router(matching.router)
    app.include_router(companies.router)
    return app


app = create_app()
