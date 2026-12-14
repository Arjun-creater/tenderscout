"""Celery app: `celery -A apps.worker.celery_app worker` (and `beat` for schedules)."""

from celery import Celery
from celery.schedules import crontab
from celery.signals import worker_process_init

from core.config import get_settings
from core.tracing import setup_tracing

settings = get_settings()

celery_app = Celery(
    "tenderscout",
    broker=settings.redis_url,
    backend=settings.redis_url,
    include=[
        "apps.worker.tasks.ingest",
        "apps.worker.tasks.fetch",
        "apps.worker.tasks.analysis",
        "apps.worker.tasks.matching",
    ],
)
celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone="Asia/Kolkata",  # tender deadlines are IST; beat schedules too
    # acks_late + prefetch 1: a crashed worker's task gets redelivered instead of
    # lost, and long PDF-parsing tasks don't hoard the queue.
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    beat_schedule={
        # Just after midnight IST, so yesterday's closed bids leave the
        # Tenders page and matching first thing (ingestion/lifecycle.py).
        "close-expired-tenders": {
            "task": "close_expired_tenders",
            "schedule": crontab(hour=0, minute=5),
        },
        # GeM publishes through the day; one early-morning pass is enough for a
        # daily digest and keeps our load on the portal minimal.
        "fetch-gem-daily": {
            "task": "fetch_tenders",
            "schedule": crontab(hour=6, minute=30),
            "args": ["gem"],
        },
        # After the fetch, so the day's new tenders are matched the same morning.
        "match-all-daily": {
            "task": "match_all_companies",
            "schedule": crontab(hour=7, minute=30),
        },
        # Separate from matching: a failed send is retried without re-running
        # paid LLM calls (notifications/digest.py).
        "send-digests-daily": {
            "task": "send_digests",
            "schedule": crontab(hour=8, minute=0),
        },
    },
)


@celery_app.task(name="ping")
def ping() -> str:
    """Smoke-test task: `make ping` round-trips through Redis."""
    return "pong"


@worker_process_init.connect
def _init_tracing(**_: object) -> None:
    # In each forked pool process: the span exporter's thread can't cross a fork.
    setup_tracing("worker")
