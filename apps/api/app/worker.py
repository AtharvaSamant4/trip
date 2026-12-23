from celery import Celery
from sqlalchemy import delete, select, update

from app.config import get_settings
from app.db import AccessSession, Artifact, Job, Trip, get_db, now

settings = get_settings()
celery_app = Celery("trip_memories", broker=settings.redis_url)
celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    task_ignore_result=True,
    timezone="UTC",
    broker_connection_retry_on_startup=True,
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    broker_connection_timeout=2,
    broker_transport_options={
        "visibility_timeout": 21600,
        "socket_connect_timeout": 2,
        "socket_timeout": 2,
    },
    task_time_limit=18000,
    beat_schedule={
        "expire-sessions": {"task": "sessions.cleanup", "schedule": 60.0},
        "reconcile-jobs": {"task": "jobs.reconcile", "schedule": 10.0},
        **(
            {
                "drive-resync": {
                    "task": "drive.schedule",
                    "schedule": settings.drive_sync_interval_seconds,
                }
            }
            if settings.drive_sync_interval_seconds
            else {}
        ),
    },
)


@celery_app.task(name="sessions.cleanup")
def cleanup_sessions():
    with get_db() as db:
        db.scalar(select(Trip).where(Trip.id.is_(True)).with_for_update())
        expired = select(AccessSession.id).where(AccessSession.expires_at <= now())
        db.execute(
            update(Artifact).where(Artifact.session_id.in_(expired)).values(expires_at=now())
        )
        db.execute(delete(AccessSession).where(AccessSession.expires_at <= now()))
        db.commit()


@celery_app.task(name="jobs.execute", ignore_result=True)
def execute_job(job_id):
    from app.jobs import run

    run(job_id)


@celery_app.task(name="jobs.reconcile", ignore_result=True)
def reconcile():
    from app.jobs import cleanup_artifacts, dispatch

    dispatch()
    cleanup_artifacts()
    from app.maintenance import cleanup_local_work

    cleanup_local_work()


@celery_app.task(name="drive.schedule", ignore_result=True)
def schedule_sync():
    import time

    from app.jobs import enqueue

    with get_db() as db:
        trip = db.get(Trip, True)
        if (
            trip
            and trip.drive_folder_id
            and not db.scalar(
                select(Job.id).where(Job.kind == "sync", Job.status.in_(["pending", "running"]))
            )
        ):
            enqueue(
                db,
                "sync",
                f"sync:{trip.drive_folder_id}:{int(time.time()) // max(1, settings.drive_sync_interval_seconds)}",
                {},
            )
            db.commit()
