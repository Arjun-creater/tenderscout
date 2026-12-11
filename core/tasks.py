"""How the API hands work to the worker, behind an interface tests can fake."""

import uuid
from typing import Protocol


class TaskQueue(Protocol):
    def enqueue_ingest(self, document_id: uuid.UUID) -> None: ...


class CeleryTaskQueue:
    def enqueue_ingest(self, document_id: uuid.UUID) -> None:
        # send_task by name: the API doesn't import worker code (or Tesseract).
        from apps.worker.celery_app import celery_app

        celery_app.send_task("ingest_document", args=[str(document_id)])


class FakeTaskQueue:
    def __init__(self) -> None:
        self.ingested: list[uuid.UUID] = []

    def enqueue_ingest(self, document_id: uuid.UUID) -> None:
        self.ingested.append(document_id)


def get_task_queue() -> TaskQueue:
    return CeleryTaskQueue()
