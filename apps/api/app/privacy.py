import uuid

from sqlalchemy import delete, select, update

from app.db import (
    AccessSession,
    Appearance,
    Artifact,
    AuditEvent,
    ConsentRecord,
    FaceDetection,
    Job,
    Media,
    Participant,
    ParticipantMedia,
    ParticipantReference,
    SearchResult,
    Trip,
    now,
)
from app.errors import ProductError


def invalidate_sessions(db):
    db.execute(update(Artifact).where(Artifact.session_id.is_not(None)).values(expires_at=now()))
    db.execute(delete(AccessSession))
    db.execute(
        update(Job)
        .where(Job.kind.in_(["search", "zip", "clip"]), Job.status.in_(["pending", "running"]))
        .values(
            status="failed",
            lease_token=None,
            lease_until=None,
            last_error_code="session_invalidated",
            error_message="The private session was invalidated. Submit a fresh search.",
        )
    )


def invalidate_media(db, media_id):
    for table in (FaceDetection, Appearance, ParticipantMedia, SearchResult):
        db.execute(delete(table).where(table.media_id == media_id))
    db.execute(update(Artifact).where(Artifact.media_id == media_id).values(expires_at=now()))


def schedule_indexes(db, version: str, kinds=("photo", "video"), force=False, missing_only=False):
    from app.jobs import enqueue

    trip = db.get(Trip, True)
    if not trip:
        raise ProductError("trip_setup", "Initialize the trip before indexing.")
    db.execute(
        update(Job)
        .where(
            Job.kind == "index",
            Job.status.in_(["pending", "running"]),
            Job.pipeline_version != f"{version}:e{trip.consent_epoch}",
        )
        .values(
            status="failed",
            lease_token=None,
            lease_until=None,
            last_error_code="superseded_index",
            error_message="A newer pipeline or consent epoch superseded this job.",
        )
    )
    count = 0
    candidates = select(Media).where(Media.deleted_at.is_(None), Media.kind.in_(kinds))
    if missing_only:
        candidates = candidates.where(
            ~select(Job.id)
            .where(
                Job.kind == "index",
                Job.media_id == Media.id,
                Job.source_version == Media.drive_version,
                Job.pipeline_version == f"{version}:e{trip.consent_epoch}",
            )
            .exists()
        )
    for media in db.scalars(candidates.order_by(Media.kind, Media.created_at)):
        if (
            not force
            and media.indexed_version == media.drive_version
            and media.indexed_model == version
            and media.indexed_epoch == trip.consent_epoch
        ):
            continue
        pipeline = f"{version}:e{trip.consent_epoch}"
        key = f"index:{media.id}:{media.drive_version}:{pipeline}"
        job = enqueue(
            db,
            "index",
            key,
            {
                "media_id": str(media.id),
                "epoch": trip.consent_epoch,
                "version": media.drive_version,
                "pipeline": version,
            },
            media_id=media.id,
            source=media.drive_version,
            pipeline=pipeline,
        )
        if job.status == "failed" and not force:
            continue
        if force and job.status in {"failed", "succeeded"}:
            job.status, job.attempts = "pending", 0
            job.available_at, job.dispatched_at = now(), None
        if job.status == "pending":
            media.status = "pending"
        count += 1
    return count


def withdraw_album(db):
    """Withdraw group processing permission; unnamed features cannot be isolated by slot."""
    trip = db.scalar(select(Trip).where(Trip.id.is_(True)).with_for_update())
    if not trip:
        raise ProductError("trip_setup", "The trip is not initialized.")
    trip.consent_epoch += 1
    trip.album_revoked_at = now()
    invalidate_sessions(db)
    for table in (FaceDetection, ParticipantReference, Appearance, ParticipantMedia):
        db.execute(delete(table))
    db.execute(
        update(Participant).values(
            centroid=None,
            model_version=None,
            enrollment_job_id=None,
            enrollment_status="withdrawn",
            revoked_at=now(),
        )
    )
    db.execute(update(Artifact).where(Artifact.kind == "reference").values(expires_at=now()))
    db.execute(
        update(Job)
        .where(Job.kind.in_(["index", "enroll"]), Job.status.in_(["pending", "running"]))
        .values(
            status="failed",
            lease_token=None,
            lease_until=None,
            last_error_code="consent_withdrawn",
            error_message="Album processing consent was withdrawn.",
        )
    )
    db.add(
        ConsentRecord(
            action="withdrawn", notice_version=trip.album_consent_version or "album-direct-v1"
        )
    )
    db.add(AuditEvent(action="album_consent_withdrawn"))
    db.commit()


def withdraw(db, slot: int, remove: bool = False):
    from app.config import get_settings
    from app.services.faces import pipeline_version

    if get_settings().recognition_mode == "direct":
        return withdraw_album(db)

    trip = db.scalar(select(Trip).where(Trip.id.is_(True)).with_for_update())
    participant = db.scalar(select(Participant).where(Participant.slot == slot).with_for_update())
    if not participant:
        raise ProductError("participant_missing", "That participant slot has not been initialized.")
    for table in (ParticipantReference, FaceDetection, Appearance, ParticipantMedia):
        db.execute(delete(table).where(table.participant_id == participant.id))
    db.execute(
        update(Artifact).where(Artifact.participant_id == participant.id).values(expires_at=now())
    )
    participant.centroid, participant.model_version, participant.enrollment_job_id = (
        None,
        None,
        None,
    )
    participant.revoked_at, participant.updated_at = now(), now()
    participant.enrollment_status = "withdrawn"
    db.add(
        ConsentRecord(
            participant_id=participant.id,
            action="deleted" if remove else "withdrawn",
            notice_version=participant.consent_version,
        )
    )
    db.add(
        AuditEvent(
            action="participant_deleted" if remove else "consent_withdrawn",
            subject_id=str(participant.id),
        )
    )
    trip.consent_epoch += 1
    invalidate_sessions(db)
    if remove:
        # Keep the numbered slot with a fresh identity, containing no previous person's data.
        old_id = participant.id
        db.flush()
        db.delete(participant)
        db.flush()
        db.add(Participant(id=uuid.uuid4(), slot=slot, display_name=f"Participant {slot}"))
        db.execute(
            update(Job)
            .where(Job.kind == "enroll")
            .where(Job.payload["participant_id"].as_string() == str(old_id))
            .values(
                status="failed",
                lease_token=None,
                lease_until=None,
                last_error_code="consent_withdrawn",
                error_message="Consent was withdrawn.",
            )
        )
    # Reindex remaining consented participants under the new epoch; no stale result can be served.
    try:
        schedule_indexes(db, pipeline_version())
    except ProductError as error:
        if error.code not in {"model_setup", "threshold_unset"}:
            raise
        db.add(AuditEvent(action="reindex_requires_model_configuration"))
    db.commit()
