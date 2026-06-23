from celery import Celery
from celery.signals import worker_process_init

from app.config import settings
from app.database import init_db

celery_app = Celery(
    "transaction_pipeline",
    broker=settings.CELERY_BROKER_URL,
    backend=settings.CELERY_RESULT_BACKEND,
)

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    # A single bad row/job shouldn't be retried forever by Celery itself --
    # our own retry policy (LLM_MAX_RETRIES) governs the LLM calls inside
    # the task; the task itself runs once per job.
    task_acks_late=True,
    worker_prefetch_multiplier=1,
)

import app.tasks  # noqa: E402,F401  registers the process_job task


@worker_process_init.connect
def _init_worker_db(**kwargs):
    init_db()

