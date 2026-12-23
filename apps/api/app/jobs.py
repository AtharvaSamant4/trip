import logging
import secrets
import threading
import time
import uuid
from datetime import timedelta

from sqlalchemy import and_, delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError

from app.config import get_settings
from app.db import Artifact, FaceDetection, Job, Media, Trip, get_db, now
from app.errors import LeaseLost, ProductError

log = logging.getLogger("trip.jobs")


def enqueue(
    db, kind: str, key: str, payload: dict, *, media_id=None, source="0", pipeline="0"
) -> Job:
    existing = db.scalar(select(Job).where(Job.dedup_key == key))
    if existing:
        return existing
    try:
        with db.begin_nested():
            row = Job(
                id=uuid.uuid4(),
                kind=kind,
                dedup_key=key,
                payload=payload,
                media_id=media_id,
                source_version=source,
                pipeline_version=pipeline,
            )
            db.add(row)
            db.flush()
        return row
    except IntegrityError:
        return db.scalar(select(Job).where(Job.dedup_key == key))


def dispatch():
    from app.worker import execute_job

    cutoff = now() - timedelta(seconds=30)
    with get_db() as db:
        db.scalar(select(Trip).where(Trip.id.is_(True)).with_for_update())
        # Crash leftovers cannot become results. Retain only batches with a live owning lease.
        live_batches = [
            uuid.UUID(value[:32])
            for value in db.scalars(
                select(Job.lease_token).where(
                    Job.status == "running", Job.lease_until > now(), Job.lease_token.is_not(None)
                )
            )
        ]
        db.execute(
            delete(FaceDetection).where(
                FaceDetection.batch_id.is_not(None), FaceDetection.batch_id.not_in(live_batches)
            )
        )
        # Recover crashed workers and redis restarts from the durable ledger.
        db.execute(
            update(Job)
            .where(Job.status == "running", Job.lease_until < now())
            .values(status="pending", lease_token=None, dispatched_at=None, available_at=now())
        )
        exhausted = list(
            db.scalars(
                select(Job).where(
                    Job.status == "pending", Job.attempts >= get_settings().max_job_attempts
                )
            )
        )
        for job in exhausted:
            job.status, job.last_error_code = "failed", "retry_exhausted"
            job.error_message = (
                "Processing stopped after repeated failures. The administrator can retry."
            )
        from app.processing import fail_related, related_complete

        for job in exhausted:
            if related_complete(db, job):
                job.status = "succeeded"
                job.last_error_code, job.error_message = None, None
            else:
                fail_related(db, job, terminal=True)
        ids = []
        # Select the oldest bounded window BEFORE checking redispatch age.
        # Otherwise a large import floods Redis with repeated copies and an
        # indexing backlog can starve newer searches in the global limit.
        for queue, kinds, budget in (
            ("interactive", ("search", "enroll"), 16),
            ("exports", ("zip", "clip"), 4),
            ("discovery", ("sync",), 1),
            ("media", ("index",), 3 * get_settings().media_worker_concurrency),
        ):
            # Interleave the oldest jobs of each media kind. Ordering all photos
            # first starved thousands of videos during a large initial import.
            ranked = (
                select(
                    Job.id,
                    func.row_number()
                    .over(
                        partition_by=func.coalesce(Media.kind, "photo"),
                        order_by=(Job.created_at, Job.id),
                    )
                    .label("position"),
                )
                .outerjoin(Media, Job.media_id == Media.id)
                .where(
                    Job.status == "pending",
                    Job.kind.in_(kinds),
                    Job.available_at <= now(),
                    Job.attempts < get_settings().max_job_attempts,
                )
                .subquery()
            )
            rows = list(
                db.scalars(
                    select(Job)
                    .join(ranked, Job.id == ranked.c.id)
                    .order_by(ranked.c.position, Job.created_at, Job.id)
                    .with_for_update(skip_locked=True, of=Job)
                    .limit(budget)
                )
            )
            for job in rows:
                dispatched = (
                    job.dispatched_at.replace(tzinfo=now().tzinfo) if job.dispatched_at else None
                )
                if dispatched and dispatched >= cutoff:
                    continue
                job.dispatched_at = now()
                ids.append((str(job.id), queue))
        db.commit()
    for job_id, queue in ids:
        try:
            execute_job.apply_async(args=[job_id], queue=queue)
        except Exception:
            # The committed dispatch timestamp expires; reconciliation republishes safely.
            log.warning("broker_publish_failed job=%s", job_id)
            break


def claim(job_id: uuid.UUID):
    settings = get_settings()
    token = secrets.token_hex(24)
    with get_db() as db:
        candidate = db.get(Job, job_id)
        if candidate and candidate.kind == "index" and settings.media_worker_concurrency > 1:
            # Interleaving broker messages alone cannot reserve capacity: two
            # long videos can still occupy every slot after short photos finish.
            # Serialize admission with other claims and preserve photo capacity
            # while runnable photo work remains. Once photos finish, videos can
            # use the entire pool. Deferral does not consume a job attempt.
            db.scalar(select(Trip).where(Trip.id.is_(True)).with_for_update())
            media = db.get(Media, candidate.media_id) if candidate.media_id else None
            if media and media.kind == "video":
                photos_waiting = db.scalar(
                    select(Job.id)
                    .join(Media, Job.media_id == Media.id)
                    .where(
                        Job.kind == "index",
                        Media.kind == "photo",
                        Job.status == "pending",
                        Job.available_at <= now(),
                        Job.attempts < settings.max_job_attempts,
                    )
                    .limit(1)
                )
                running_videos = db.scalar(
                    select(func.count())
                    .select_from(Job)
                    .join(Media, Job.media_id == Media.id)
                    .where(
                        Job.kind == "index",
                        Media.kind == "video",
                        Job.status == "running",
                        Job.lease_until > now(),
                    )
                )
                if photos_waiting and running_videos >= max(
                    1, settings.media_worker_concurrency // 2
                ):
                    return None
        if candidate and candidate.kind == "sync":
            db.scalar(select(Trip).where(Trip.id.is_(True)).with_for_update())
            # Complete/retry an earlier checkpoint before another scan can overwrite its marks.
            first = db.scalar(
                select(Job.id)
                .where(Job.kind == "sync", Job.status.in_(["pending", "running"]))
                .order_by(Job.created_at, Job.id)
                .limit(1)
            )
            if first != job_id:
                return None
        result = db.execute(
            update(Job)
            .where(
                Job.id == job_id,
                Job.attempts < settings.max_job_attempts,
                or_(
                    and_(Job.status == "pending", Job.available_at <= now()),
                    and_(Job.status == "running", Job.lease_until < now()),
                ),
            )
            .values(
                status="running",
                lease_token=token,
                lease_until=now() + timedelta(seconds=settings.lease_seconds),
                attempts=Job.attempts + 1,
                updated_at=now(),
            )
            .returning(Job.id)
            .execution_options(synchronize_session=False)
        ).scalar()
        db.commit()
    return token if result else None


def notify(job_id, queue):
    """Low-latency best effort; the durable reconciler recovers broker failures."""
    try:
        from app.worker import execute_job

        execute_job.apply_async(args=[str(job_id)], queue=queue, retry=False)
    except Exception:
        log.warning("immediate_dispatch_deferred job=%s", job_id)


class Context:
    def __init__(self, job_id: uuid.UUID, token: str):
        self.id, self.token = job_id, token
        self.stopped, self.lost = threading.Event(), threading.Event()
        self.thread = threading.Thread(target=self._heartbeat, daemon=True)
        self.expected_epoch = None
        self.session_id = None
        self.participant_id = None
        self.source = None
        self._last_check = 0.0

    def _heartbeat(self):
        while not self.stopped.wait(max(5, get_settings().lease_seconds // 3)):
            try:
                with get_db() as db:
                    count = db.execute(
                        update(Job)
                        .where(
                            Job.id == self.id,
                            Job.lease_token == self.token,
                            Job.status == "running",
                            Job.lease_until > now(),
                        )
                        .values(lease_until=now() + timedelta(seconds=get_settings().lease_seconds))
                    ).rowcount
                    db.commit()
                if not count:
                    self.lost.set()
                    return
            except Exception:
                self.lost.set()
                log.warning("lease_heartbeat_failed job=%s", self.id)
                return

    def check(self):
        if self.lost.is_set():
            raise LeaseLost()
        if time.monotonic() - self._last_check < 2:
            return
        from app.db import AccessSession, Media, Participant

        with get_db() as db:
            if self.expected_epoch is not None:
                trip = db.get(Trip, True)
                if not trip or trip.consent_epoch != self.expected_epoch:
                    raise ProductError(
                        "consent_changed", "Consent changed during processing. Please search again."
                    )
            if self.session_id:
                session = db.scalar(
                    select(AccessSession).where(
                        AccessSession.id == self.session_id, AccessSession.expires_at > now()
                    )
                )
                if not session:
                    raise ProductError(
                        "session_expired", "The private session expired during processing."
                    )
            if self.participant_id:
                participant = db.get(Participant, self.participant_id)
                if (
                    not participant
                    or participant.revoked_at is not None
                    or participant.enrollment_job_id != self.id
                ):
                    raise ProductError(
                        "consent_withdrawn", "Enrollment consent was withdrawn or replaced."
                    )
            if self.source:
                media = db.get(Media, self.source[0])
                if not media or media.deleted_at or media.drive_version != self.source[1]:
                    raise ProductError("source_changed", "The source changed during processing.")
        self._last_check = time.monotonic()

    def fence(self, db, epoch: int | None = None):
        self.check()
        trip = db.scalar(
            select(Trip)
            .where(Trip.id.is_(True))
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        row = db.scalar(
            select(Job)
            .where(
                Job.id == self.id,
                Job.lease_token == self.token,
                Job.status == "running",
                Job.lease_until > now(),
            )
            .with_for_update()
        )
        if not row:
            raise LeaseLost()
        if (
            get_settings().recognition_mode == "direct"
            and row.kind in {"index", "search"}
            and (not trip or not trip.album_consented_at or trip.album_revoked_at)
        ):
            raise ProductError("consent_withdrawn", "Album face processing consent was withdrawn.")
        epoch = self.expected_epoch if epoch is None else epoch
        if epoch is not None and (not trip or trip.consent_epoch != epoch):
            raise ProductError(
                "consent_changed", "Consent or enrollment changed; indexing will be rebuilt."
            )
        # check() is throttled and runs before the lock. Publication must validate
        # the current state again while holding the same lock as deletion/sync.
        from app.db import AccessSession, Media

        if self.session_id and not db.scalar(
            select(AccessSession.id).where(
                AccessSession.id == self.session_id, AccessSession.expires_at > now()
            )
        ):
            raise ProductError("session_expired", "The private session expired during processing.")
        if self.source:
            media = db.scalar(
                select(Media)
                .where(Media.id == self.source[0])
                .execution_options(populate_existing=True)
            )
            if not media or media.deleted_at or media.drive_version != self.source[1]:
                raise ProductError("source_changed", "The source changed during processing.")
        return trip

    def progress(self, current: int, total: int):
        self.check()
        with get_db() as db:
            count = db.execute(
                update(Job)
                .where(
                    Job.id == self.id,
                    Job.lease_token == self.token,
                    Job.status == "running",
                    Job.lease_until > now(),
                )
                .values(progress=current, total=total, updated_at=now())
            ).rowcount
            db.commit()
            if not count:
                raise LeaseLost()


def run(job_id: str):
    from app.processing import HANDLERS, fail_related, related_complete

    identity = uuid.UUID(job_id)
    token = claim(identity)
    if not token:
        return
    ctx = Context(identity, token)
    ctx.thread.start()
    try:
        with get_db() as db:
            job = db.get(Job, identity)
            kind, payload = job.kind, job.payload.copy()
        if kind not in HANDLERS:
            raise ProductError("unknown_job", "The job type is unsupported by this worker version.")
        HANDLERS[kind](ctx, payload)
        with get_db() as db:
            ctx.fence(db)
            db.execute(
                update(Job)
                .where(Job.id == identity)
                .values(
                    status="succeeded",
                    lease_token=None,
                    lease_until=None,
                    last_error_code=None,
                    error_message=None,
                    updated_at=now(),
                )
            )
            db.commit()
    except LeaseLost:
        log.info("lease_lost job=%s", job_id)
    except Exception as error:
        public = (
            error
            if isinstance(error, ProductError)
            else ProductError(
                "processing_error",
                "Processing failed. The administrator can inspect and retry this job.",
            )
        )
        with get_db() as db:
            db.scalar(select(Trip).where(Trip.id.is_(True)).with_for_update())
            job = db.scalar(
                select(Job).where(Job.id == identity, Job.lease_token == token).with_for_update()
            )
            if job:
                completed = related_complete(db, job)
                retry = (
                    not completed
                    and public.retryable
                    and job.attempts < get_settings().max_job_attempts
                )
                job.status = "succeeded" if completed else "pending" if retry else "failed"
                job.available_at = now() + timedelta(seconds=min(900, 5 * 2**job.attempts))
                job.dispatched_at, job.lease_token, job.lease_until = None, None, None
                job.last_error_code, job.error_message = (
                    (None, None) if completed else (public.code, public.message)
                )
                fail_related(db, job, terminal=not retry)
                db.commit()
        log.warning("job_failed job=%s code=%s type=%s", job_id, public.code, type(error).__name__)
    finally:
        ctx.stopped.set()
        ctx.thread.join(timeout=5)
        from app.db import FaceDetection

        with get_db() as db:
            # Successful index rows switch batch_id to NULL. Never delete a replacement worker's batch.
            db.execute(delete(FaceDetection).where(FaceDetection.batch_id == uuid.UUID(token[:32])))
            db.commit()


def cleanup_artifacts():
    from app.services.storage import store

    with get_db() as db:
        rows = list(db.scalars(select(Artifact).where(Artifact.expires_at <= now()).limit(200)))
        for row in rows:
            try:
                store().delete(row.object_key)
                db.delete(row)
                db.commit()
            except Exception:
                db.rollback()
                log.warning("artifact_cleanup_retry artifact=%s", row.id)
                break  # One upstream outage must not block reconciliation for an entire backlog.
