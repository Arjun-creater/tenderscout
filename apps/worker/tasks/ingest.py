import asyncio
import logging
import uuid
from dataclasses import asdict
from typing import Any

from celery import Task

from apps.worker.celery_app import celery_app
from apps.worker.runtime import task_sessions
from core.config import get_settings
from core.embeddings import get_embedder
from core.storage import get_object_store
from ingestion.parsing.ocr import TesseractOcr
from ingestion.pipeline import DocumentNotFoundError, ingest_document, mark_failed

log = logging.getLogger(__name__)

MAX_RETRIES = 4


async def _ingest(document_id: uuid.UUID) -> dict[str, Any]:
    async with task_sessions() as sessions:
        result = await ingest_document(
            sessions,
            document_id,
            store=get_object_store(),
            embedder=get_embedder(),
            ocr=TesseractOcr(get_settings().ocr_languages),
        )
    return asdict(result)


async def _fail(document_id: uuid.UUID, error: str) -> None:
    async with task_sessions() as sessions:
        await mark_failed(sessions, document_id, error)


@celery_app.task(name="ingest_document", bind=True, max_retries=MAX_RETRIES)
def ingest_document_task(self: Task, document_id: str) -> dict[str, Any]:  # type: ignore[type-arg]
    doc_id = uuid.UUID(document_id)
    try:
        return asyncio.run(_ingest(doc_id))
    except DocumentNotFoundError:
        log.error("document %s not found; dropping task", document_id)
        raise
    except Exception as exc:
        # Bad PDFs are already handled inside the pipeline (status=failed, no
        # exception). Anything reaching here is infrastructure: MinIO, the
        # embedder or Postgres being down, so retry with exponential backoff.
        if self.request.retries >= MAX_RETRIES:
            asyncio.run(_fail(doc_id, f"gave up after {MAX_RETRIES} retries: {exc!r}"))
            raise
        raise self.retry(exc=exc, countdown=10 * 2**self.request.retries) from exc
