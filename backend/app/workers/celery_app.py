"""Celery worker and beat schedule. Start with:

    celery -A app.workers.celery_app worker --loglevel=info
    celery -A app.workers.celery_app beat --loglevel=info

The schedule comes from `app.workers.jobs.JOBS`; tasks are thin wrappers around `run_job`.
"""

from __future__ import annotations

from celery import Celery
from celery.schedules import crontab

from app.core.config import get_settings
from app.workers.jobs import JOBS, run_job

settings = get_settings()

celery_app = Celery("above", broker=settings.redis_url, backend=None)
celery_app.conf.update(
    timezone="UTC",
    enable_utc=True,
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    task_always_eager=settings.celery_eager,
    task_ignore_result=True,
    # one instance of a job at a time is enough; overlapping runs are harmless (jobs are idempotent) but wasteful
    task_time_limit=600,
    broker_connection_retry_on_startup=True,
)


@celery_app.task(name="above.run_job")
def run_job_task(name: str) -> str:
    return str(run_job(name))


def _schedule(job) -> object:
    if job.every_minutes:
        return float(job.every_minutes * 60)
    hour, minute = job.daily_at
    return crontab(hour=hour, minute=minute)


celery_app.conf.beat_schedule = {
    name: {"task": "above.run_job", "schedule": _schedule(job), "args": (name,),
           "options": {"expires": (job.every_minutes or 60) * 60}}
    for name, job in JOBS.items()
}

app = celery_app  # `celery -A app.workers.celery_app` looks for `app` or `celery`
