"""How the API hands work to the worker, behind an interface tests can fake."""

import uuid
from typing import Any, Protocol


class TaskQueue(Protocol):
    def enqueue_ingest(self, document_id: uuid.UUID) -> None: ...

    def enqueue_analysis(self, analysis_id: uuid.UUID, human: dict[str, Any] | None = None) -> None:
        """Start a run (human=None) or resume a paused one with a person's input."""
        ...

    def enqueue_matching(self, company_id: uuid.UUID) -> None: ...

    def enqueue_forget_threads(self, thread_ids: list[str]) -> None:
        """Delete deleted analyses' LangGraph checkpoints (they hold the tender's text)."""
        ...


class CeleryTaskQueue:
    # send_task by name: the API doesn't import worker code (or Tesseract).
    def enqueue_ingest(self, document_id: uuid.UUID) -> None:
        from apps.worker.celery_app import celery_app

        celery_app.send_task("ingest_document", args=[str(document_id)])

    def enqueue_analysis(self, analysis_id: uuid.UUID, human: dict[str, Any] | None = None) -> None:
        from apps.worker.celery_app import celery_app

        celery_app.send_task("advance_analysis", args=[str(analysis_id), human])

    def enqueue_matching(self, company_id: uuid.UUID) -> None:
        from apps.worker.celery_app import celery_app

        celery_app.send_task("run_matching", args=[str(company_id)])

    def enqueue_forget_threads(self, thread_ids: list[str]) -> None:
        from apps.worker.celery_app import celery_app

        celery_app.send_task("forget_threads", args=[thread_ids])


class FakeTaskQueue:
    def __init__(self) -> None:
        self.ingested: list[uuid.UUID] = []
        self.analyses: list[tuple[uuid.UUID, dict[str, Any] | None]] = []
        self.matching: list[uuid.UUID] = []
        self.forgotten: list[str] = []

    def enqueue_ingest(self, document_id: uuid.UUID) -> None:
        self.ingested.append(document_id)

    def enqueue_analysis(self, analysis_id: uuid.UUID, human: dict[str, Any] | None = None) -> None:
        self.analyses.append((analysis_id, human))

    def enqueue_matching(self, company_id: uuid.UUID) -> None:
        self.matching.append(company_id)

    def enqueue_forget_threads(self, thread_ids: list[str]) -> None:
        self.forgotten.extend(thread_ids)


def get_task_queue() -> TaskQueue:
    return CeleryTaskQueue()
