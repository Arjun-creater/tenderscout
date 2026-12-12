"""FastAPI application entrypoint: `uvicorn apps.api.main:app`."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from apps.api.routes import analyses, health, matching, tenders
from core.config import get_settings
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
    app = FastAPI(title="TenderScout API", version="0.1.0", lifespan=lifespan)
    app.include_router(health.router)
    app.include_router(tenders.router)
    app.include_router(analyses.router)
    app.include_router(matching.router)
    return app


app = create_app()
