"""FastAPI application entrypoint: `uvicorn apps.api.main:app`."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from apps.api.routes import health, tenders
from core.config import get_settings
from db.session import get_engine


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    yield
    # Close pooled DB connections cleanly on shutdown.
    await get_engine().dispose()


def create_app() -> FastAPI:
    # App factory: tests build a fresh app and override dependencies on it.
    logging.basicConfig(level=get_settings().log_level)
    app = FastAPI(title="TenderScout API", version="0.1.0", lifespan=lifespan)
    app.include_router(health.router)
    app.include_router(tenders.router)
    return app


app = create_app()
