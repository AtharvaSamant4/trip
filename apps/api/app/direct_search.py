"""Compare a transient visitor selfie with the consented, unnamed album index."""

import uuid
from collections import defaultdict

import numpy as np
from sqlalchemy import delete, func, select

from app.db import Artifact, FaceDetection, Job, Media, Search, SearchResult, Trip, get_db
from app.errors import ProductError
from app.services.faces import engine, pipeline_version, search_threshold, unit
from app.services.images import decode_image
from app.services.storage import read_reference
from app.services.video import intervals


def search_album(ctx, payload):
    from app.processing import retire_references

    identity = uuid.UUID(payload["search_id"])
    model = engine()
    threshold, pipeline = search_threshold(), pipeline_version()
    with get_db() as db:
        search = db.get(Search, identity)
        if not search:
            raise ProductError("session_expired", "Your search expired. Upload a new selfie.")
        if search.status == "ready":
            return
        epoch = search.epoch
        ctx.expected_epoch, ctx.session_id = epoch, search.session_id
        ctx.fence(db, epoch)
        if len(payload["references"]) != 1:
            raise ProductError("one_selfie", "Choose one clear selfie with only your face.")
        artifact = db.get(Artifact, uuid.UUID(payload["references"][0]))
        if not artifact or artifact.session_id != search.session_id:
            raise ProductError("reference_expired", "Your selfie expired. Upload it again.")
        face = model.detect(decode_image(read_reference(artifact), reference=True), reference=True)[
            0
        ]
        vector = unit(face.embedding).tolist()
    ctx.progress(1, 2)
    # Exact cosine scan avoids approximate-index omissions. Only matching media
    # IDs/scores/timestamps cross the database boundary on PostgreSQL.
    best, times, durations, versions = {}, defaultdict(list), {}, {}
    with get_db() as db:
        ready_count = db.scalar(
            select(func.count())
            .select_from(Media)
            .where(
                Media.deleted_at.is_(None),
                Media.status == "ready",
                Media.indexed_epoch == epoch,
                Media.indexed_model == pipeline,
                Media.indexed_version == Media.drive_version,
            )
        )
        total_count = db.scalar(
            select(func.count()).select_from(Media).where(Media.deleted_at.is_(None))
        )
        syncing = db.scalar(
            select(Job.id)
            .where(Job.kind == "sync", Job.status.in_(["pending", "running"]))
            .limit(1)
        )
        complete = bool(
            ready_count == total_count and db.get(Trip, True).sync_generation and not syncing
        )
        filters = (
            FaceDetection.batch_id.is_(None),
            FaceDetection.participant_id.is_(None),
            FaceDetection.model_version == model.version,
            Media.deleted_at.is_(None),
            Media.status == "ready",
            Media.indexed_epoch == epoch,
            Media.indexed_model == pipeline,
            Media.indexed_version == Media.drive_version,
        )
        if db.bind.dialect.name == "postgresql":
            distance = FaceDetection.embedding.cosine_distance(vector)
            query = (
                select(
                    FaceDetection.media_id,
                    1 - distance,
                    FaceDetection.timestamp_ms,
                    Media.duration_seconds,
                    Media.drive_version,
                )
                .join(Media)
                .where(*filters, distance <= 1 - threshold)
            )
            matches = db.execute(query.execution_options(yield_per=1000))
        else:
            # SQLite exists only for deterministic unit tests.
            rows = db.execute(
                select(
                    FaceDetection.media_id,
                    FaceDetection.embedding,
                    FaceDetection.timestamp_ms,
                    Media.duration_seconds,
                    Media.drive_version,
                )
                .join(Media)
                .where(*filters)
            )
            matches = (
                (mid, float(np.dot(unit(embedding), vector)), stamp, duration, source_version)
                for mid, embedding, stamp, duration, source_version in rows
            )
        for index, (media_id, score, stamp, duration, source_version) in enumerate(matches):
            if index % 1000 == 0:
                ctx.check()
            if score < threshold:
                continue
            best[media_id] = min(1.0, max(score, best.get(media_id, -1)))
            versions[media_id] = source_version
            if stamp is not None:
                times[media_id].append(stamp)
                durations[media_id] = duration
    with get_db() as db:
        ctx.fence(db, epoch)
        search = db.get(Search, identity)
        if not search:
            raise ProductError("session_expired", "Your search expired.")
        db.execute(delete(SearchResult).where(SearchResult.search_id == identity))
        current = dict(
            db.execute(
                select(Media.id, Media.drive_version).where(
                    Media.id.in_(best),
                    Media.deleted_at.is_(None),
                    Media.status == "ready",
                    Media.indexed_epoch == epoch,
                    Media.indexed_model == pipeline,
                    Media.indexed_version == Media.drive_version,
                )
            ).all()
        )
        for media_id, score in best.items():
            if current.get(media_id) != versions[media_id]:
                continue
            stamps = [
                start
                for start, _ in intervals(
                    times[media_id], round((durations.get(media_id) or 0) * 1000)
                )
            ]
            db.add(
                SearchResult(
                    search_id=identity,
                    media_id=media_id,
                    similarity=score,
                    matching_timestamps_ms=stamps,
                )
            )
        search.status = "ready"
        db.get(Job, ctx.id).payload = {
            **payload,
            "album_complete": complete,
            "indexed_media_count": ready_count,
        }
        retire_references(db, payload)
        db.commit()
    ctx.progress(2, 2)
