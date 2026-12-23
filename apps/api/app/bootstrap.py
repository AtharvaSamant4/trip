"""Idempotent one-trip initialization from server configuration, without review."""

import uuid

from sqlalchemy import select

from app.config import get_settings
from app.db import ConsentRecord, Job, Participant, Trip, get_db, now
from app.jobs import enqueue
from app.privacy import schedule_indexes
from app.services.faces import pipeline_version


def bootstrap():
    settings = get_settings()
    if settings.recognition_mode != "direct" or not settings.source_folder_id:
        return
    with get_db() as db:
        # Also serialize multiple API replicas on a fresh database.
        if db.bind.dialect.name == "postgresql":
            from sqlalchemy import text

            db.execute(text("SELECT pg_advisory_xact_lock(807262)"))
        trip = db.scalar(select(Trip).where(Trip.id.is_(True)).with_for_update())
        if not trip:
            trip = Trip(
                id=True, name=settings.trip_title, drive_folder_id=settings.source_folder_id
            )
            db.add(trip)
            db.flush()
        elif trip.drive_folder_id and trip.drive_folder_id != settings.source_folder_id:
            raise RuntimeError(
                "Configured source differs from the initialized trip; preserve the database and review source configuration."
            )
        if not trip.drive_folder_id:
            trip.drive_folder_id = settings.source_folder_id
        for slot in range(1, 9):
            if not db.scalar(select(Participant.id).where(Participant.slot == slot)):
                db.add(Participant(id=uuid.uuid4(), slot=slot, display_name=f"Participant {slot}"))
        # An explicit operator attestation records the group's permission once.
        # A restart must NEVER reverse a withdrawal.
        if (
            settings.trip_biometric_consent_confirmed
            and not trip.album_consented_at
            and not trip.album_revoked_at
        ):
            trip.album_consented_at = now()
            trip.album_consent_version = "album-direct-v1"
            db.add(ConsentRecord(action="granted", notice_version="album-direct-v1"))
        if trip.album_consented_at and not trip.album_revoked_at:
            schedule_indexes(db, pipeline_version(), missing_only=True)
        if not trip.sync_generation and not db.scalar(
            select(Job.id).where(Job.kind == "sync", Job.status.in_(["pending", "running"]))
        ):
            enqueue(db, "sync", f"initial-source:{trip.drive_folder_id}", {})
        db.commit()


def reconcile_index():
    """Pick up metadata discovered by an interrupted/older import as well."""
    settings = get_settings()
    if settings.recognition_mode != "direct":
        return
    with get_db() as db:
        trip = db.scalar(select(Trip).where(Trip.id.is_(True)).with_for_update())
        if trip and trip.album_consented_at and not trip.album_revoked_at:
            schedule_indexes(db, pipeline_version(), missing_only=True)
            db.commit()
