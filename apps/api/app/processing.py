import math
import shutil
import tempfile
import uuid
import zipfile
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
from sqlalchemy import delete, or_, select, update

from app.config import get_settings
from app.db import (
    AccessSession,
    Appearance,
    Artifact,
    AuditEvent,
    DownloadJob,
    FaceDetection,
    Job,
    Media,
    Participant,
    ParticipantMedia,
    ParticipantReference,
    Search,
    SearchResult,
    Trip,
    get_db,
    now,
)
from app.errors import ProductError
from app.matches import media_for_search
from app.privacy import invalidate_media, invalidate_sessions, schedule_indexes
from app.services.drive import Drive
from app.services.faces import engine, identify, pipeline_version, unit
from app.services.images import decode_image, thumbnail
from app.services.media_types import media_mime
from app.services.storage import read_reference, store
from app.services.video import frames, intervals, needs_playback, probe, transcode

# Bump when discovery/classification semantics change. Old checkpoints may have
# skipped newly supported originals; completing them would mark those deleted.
SOURCE_SCAN_VERSION = 2


def temporary(ctx=None):
    root = get_settings().work_dir
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    prefix = f"trip-job-{ctx.id.hex}-{ctx.token[:16]}-" if ctx else "trip-job-"
    return tempfile.TemporaryDirectory(prefix=prefix, dir=root)


def publish_artifact(
    source,
    kind: str,
    mime: str,
    *,
    session_id=None,
    participant_id=None,
    media_id=None,
    minutes=None,
) -> uuid.UUID:
    settings = get_settings()
    expiry = now() + timedelta(minutes=minutes or settings.export_ttl_minutes)
    with get_db() as db:
        artifact = Artifact(
            id=uuid.uuid4(),
            object_key=uuid.uuid4().hex,
            kind=kind,
            mime_type=mime,
            session_id=session_id,
            participant_id=participant_id,
            media_id=media_id,
            expires_at=expiry,
        )
        db.add(artifact)
        db.commit()
        identity, key = artifact.id, artifact.object_key
    store().put(key, source)
    with get_db() as db:
        artifact = db.get(Artifact, identity)
        artifact.ready = True
        artifact.byte_size = len(source) if isinstance(source, bytes) else source.stat().st_size
        db.commit()
    return identity


def retire_references(db, payload):
    ids = [uuid.UUID(value) for value in payload.get("references", [])]
    if ids:
        db.execute(update(Artifact).where(Artifact.id.in_(ids)).values(expires_at=now()))


def fail_related(db, job: Job, terminal: bool):
    if not terminal or related_complete(db, job):
        return
    payload = job.payload
    if job.kind == "search":
        search = db.get(Search, uuid.UUID(payload["search_id"]))
        if search:
            search.status, search.error_code, search.error_message = (
                "failed",
                job.last_error_code,
                job.error_message,
            )
    elif job.kind == "enroll":
        participant = db.get(Participant, uuid.UUID(payload["participant_id"]))
        if (
            participant
            and participant.enrollment_job_id == job.id
            and participant.revoked_at is None
        ):
            participant.enrollment_status = "failed"
    elif job.kind in {"zip", "clip"}:
        export = db.get(DownloadJob, uuid.UUID(payload["export_id"]))
        if export:
            export.status = "failed"
    elif job.kind == "index":
        media = db.get(Media, uuid.UUID(payload["media_id"]))
        if media and media.drive_version == payload["version"]:
            media.status = "failed"
    retire_references(db, payload)


def related_complete(db, job: Job) -> bool:
    """A committed result survives a crash before the ledger acknowledgement."""
    payload = job.payload
    if job.kind == "search":
        row = db.get(Search, uuid.UUID(payload["search_id"]))
        return bool(row and row.status == "ready")
    if job.kind == "enroll":
        row = db.get(Participant, uuid.UUID(payload["participant_id"]))
        return bool(row and row.enrollment_job_id == job.id and row.enrollment_status == "ready")
    if job.kind in {"zip", "clip"}:
        row = db.get(DownloadJob, uuid.UUID(payload["export_id"]))
        return bool(row and row.status == "ready" and row.artifact_id)
    if job.kind == "index":
        row = db.get(Media, uuid.UUID(payload["media_id"]))
        return bool(
            row
            and row.status == "ready"
            and not row.deleted_at
            and row.indexed_version == payload["version"]
            and row.indexed_model == payload["pipeline"]
            and row.indexed_epoch == payload["epoch"]
        )
    return False


def enroll(ctx, payload):
    identity = uuid.UUID(payload["participant_id"])
    ctx.participant_id = identity
    with get_db() as db:
        previous = db.get(Participant, identity)
        if (
            previous
            and previous.enrollment_status == "ready"
            and previous.enrollment_job_id == ctx.id
        ):
            return
    model = engine()
    vectors = []
    for index, value in enumerate(payload["references"]):
        ctx.check()
        with get_db() as db:
            artifact = db.get(Artifact, uuid.UUID(value))
            if not artifact or artifact.participant_id != identity:
                raise ProductError(
                    "reference_expired", "Enrollment references are no longer available."
                )
            data = read_reference(artifact)
        faces = model.detect(decode_image(data, reference=True), reference=True)
        vectors.append(faces[0].embedding)
        ctx.progress(index + 1, len(payload["references"]))
    threshold = get_settings().similarity_threshold
    if threshold is None:
        raise ProductError("threshold_unset", "Calibrate and set the similarity threshold.")
    if any(float(np.dot(unit(a), unit(b))) < threshold for a in vectors for b in vectors):
        raise ProductError(
            "inconsistent_references", "These references do not consistently match one person."
        )
    with get_db() as db:
        trip = ctx.fence(db)
        participant = db.get(Participant, identity)
        if (
            not participant
            or participant.revoked_at is not None
            or participant.enrollment_job_id != ctx.id
        ):
            raise ProductError(
                "consent_withdrawn", "Enrollment was replaced or consent was withdrawn."
            )
        db.execute(
            delete(ParticipantReference).where(ParticipantReference.participant_id == identity)
        )
        for vector in vectors:
            db.add(
                ParticipantReference(
                    participant_id=identity, embedding=vector, model_version=model.version
                )
            )
        participant.centroid = unit(np.mean(vectors, axis=0)).tolist()
        participant.model_version, participant.enrollment_status = model.version, "ready"
        participant.updated_at = now()
        trip.consent_epoch += 1
        trip.recognition_model = model.version
        trip.frame_interval_seconds = 1 / get_settings().video_fps
        invalidate_sessions(db)
        retire_references(db, payload)
        db.add(AuditEvent(action="enrollment_completed", subject_id=str(identity)))
        schedule_indexes(db, pipeline_version())
        db.commit()


def sync_drive(ctx, payload):
    from app.jobs import enqueue

    drive = Drive()
    with get_db() as db:
        trip = db.get(Trip, True)
        if not trip or not trip.drive_folder_id:
            raise ProductError("drive_folder", "Configure the source Drive folder first.")
        root = trip.drive_folder_id
        checkpoint = payload.get("scan")
        if checkpoint and checkpoint.get("root") != root:
            raise ProductError(
                "source_changed", "The Drive source changed. Start a new synchronization."
            )
        if not checkpoint or checkpoint.get("schema") != SOURCE_SCAN_VERSION:
            checkpoint = {
                "schema": SOURCE_SCAN_VERSION,
                "generation": uuid.uuid4().hex,
                "folders": [{"id": root, "token": None}],
                "visited": [root],
                "count": 0,
                "root": root,
            }
    if checkpoint["root"] != root:
        raise ProductError(
            "source_changed", "The Drive source changed. Start a new synchronization."
        )
    try:
        version = pipeline_version()
    except ProductError as error:
        if error.code != "threshold_unset":
            raise
        version = None  # Metadata discovery never requires biometric enrollment.
    while checkpoint["folders"]:
        ctx.check()
        folder = checkpoint["folders"][0]
        page = drive.page(folder["id"], folder["token"])
        with get_db() as db:
            trip = ctx.fence(db)
            if trip.drive_folder_id != root:
                raise ProductError(
                    "source_changed", "The Drive source changed during synchronization."
                )
            for data in page.get("files", []):
                mime = media_mime(data["name"], data["mimeType"])
                if mime == "application/vnd.google-apps.folder":
                    if data["id"] not in checkpoint["visited"]:
                        checkpoint["visited"].append(data["id"])
                        checkpoint["folders"].append({"id": data["id"], "token": None})
                    continue
                if not mime.startswith(("image/", "video/")):
                    continue
                media = db.scalar(select(Media).where(Media.drive_file_id == data["id"]))
                source_version = str(data.get("version") or data["modifiedTime"])
                if not media:
                    media = Media(
                        id=uuid.uuid4(),
                        drive_file_id=data["id"],
                        filename=data["name"],
                        mime_type=mime,
                        kind="video" if mime.startswith("video/") else "photo",
                        drive_version=source_version,
                    )
                    db.add(media)
                    db.flush()
                restored = media.deleted_at is not None
                if media.drive_version != source_version or restored:
                    invalidate_media(db, media.id)
                    media.status, media.indexed_version, media.indexed_epoch = "pending", None, None
                media.drive_version, media.filename, media.mime_type = (
                    source_version,
                    data["name"],
                    mime,
                )
                media.kind = "video" if mime.startswith("video/") else "photo"
                media.byte_size = int(data["size"]) if data.get("size") else None
                media.modified_at = datetime.fromisoformat(
                    data["modifiedTime"].replace("Z", "+00:00")
                )
                media.checksum, media.seen_generation, media.deleted_at = (
                    data.get("md5Checksum"),
                    checkpoint["generation"],
                    None,
                )
                media.updated_at = now()
                checkpoint["count"] += 1
                if (
                    version is not None
                    and (
                        get_settings().recognition_mode != "direct"
                        or (trip.album_consented_at and not trip.album_revoked_at)
                    )
                    and (
                        media.indexed_version != source_version
                        or media.indexed_model != version
                        or media.indexed_epoch != trip.consent_epoch
                    )
                ):
                    pipeline = f"{version}:e{trip.consent_epoch}"
                    indexing = enqueue(
                        db,
                        "index",
                        f"index:{media.id}:{source_version}:{pipeline}",
                        {
                            "media_id": str(media.id),
                            "epoch": trip.consent_epoch,
                            "version": source_version,
                            "pipeline": version,
                        },
                        media_id=media.id,
                        source=source_version,
                        pipeline=pipeline,
                    )
                    if indexing.status == "succeeded" or (restored and indexing.status == "failed"):
                        # A removed then restored source needs fresh matches and artifacts,
                        # even when Drive preserves its original version identifier.
                        indexing.status, indexing.attempts = "pending", 0
                        indexing.available_at, indexing.dispatched_at = now(), None
                        indexing.last_error_code, indexing.error_message = None, None
            if page.get("nextPageToken"):
                checkpoint["folders"][0]["token"] = page["nextPageToken"]
            else:
                checkpoint["folders"].pop(0)
            job = db.get(Job, ctx.id)
            job.payload = {**payload, "scan": checkpoint}
            job.progress = checkpoint["count"]
            db.commit()  # Checkpoint and imported page commit atomically.
    with get_db() as db:
        trip = ctx.fence(db)
        if trip.drive_folder_id != root:
            raise ProductError(
                "source_changed", "The Drive source changed before scan publication."
            )
        for media in db.scalars(
            select(Media).where(
                or_(
                    Media.seen_generation.is_(None),
                    Media.seen_generation != checkpoint["generation"],
                ),
                Media.deleted_at.is_(None),
            )
        ):
            media.deleted_at, media.status = now(), "failed"
            invalidate_media(db, media.id)
        trip.sync_generation = checkpoint["generation"]
        job = db.get(Job, ctx.id)
        job.total = job.progress
        db.add(AuditEvent(action="drive_sync_completed", subject_id=str(ctx.id)))
        db.commit()


def active_references(db, model_version):
    refs = defaultdict(list)
    for reference in db.scalars(
        select(ParticipantReference)
        .join(Participant)
        .where(
            Participant.revoked_at.is_(None),
            Participant.consented_at.is_not(None),
            Participant.enrollment_status == "ready",
            ParticipantReference.model_version == model_version,
            Participant.model_version == model_version,
        )
    ):
        refs[reference.participant_id].append(reference.embedding)
    return dict(refs)


def index_media(ctx, payload):
    settings = get_settings()
    model = engine()
    if pipeline_version() != payload["pipeline"]:
        raise ProductError(
            "pipeline_changed", "The pipeline changed. Rebuild the index with the current settings."
        )
    identity = uuid.UUID(payload["media_id"])
    ctx.expected_epoch = payload["epoch"]
    ctx.source = (identity, payload["version"])
    batch_id = uuid.UUID(ctx.token[:32])
    with get_db() as db:
        ctx.fence(db, payload["epoch"])
        media = db.get(Media, identity)
        if not media or media.deleted_at or media.drive_version != payload["version"]:
            raise ProductError(
                "source_changed", "The source changed before indexing. Resynchronize Drive."
            )
        drive_id, kind, source_mime = media.drive_file_id, media.kind, media.mime_type
        if (
            media.indexed_version == payload["version"]
            and media.indexed_model == payload["pipeline"]
            and media.indexed_epoch == payload["epoch"]
            and media.status == "ready"
        ):
            return
        refs = active_references(db, model.version)
        if settings.recognition_mode == "direct":
            trip = db.get(Trip, True)
            if not trip.album_consented_at or trip.album_revoked_at:
                raise ProductError("consent_required", "Album face processing is not enabled.")
        elif not refs:
            raise ProductError(
                "no_enrollment", "Enroll consenting participants with this model before indexing."
            )
        media.status = "processing"
        db.commit()
    drive = Drive()
    observations, best, pending = defaultdict(list), {}, []

    def flush():
        if not pending:
            return
        with get_db() as db:
            ctx.fence(db, payload["epoch"])
            # The epoch lock serializes this write with every consent withdrawal.
            db.add_all(pending)
            db.commit()
        pending.clear()

    with temporary(ctx) as directory:
        path = Path(directory) / "source"
        drive.download(drive_id, path, ctx.check)
        metadata = drive.stat(drive_id)
        if (
            metadata.get("trashed")
            or str(metadata.get("version") or metadata["modifiedTime"]) != payload["version"]
        ):
            raise ProductError(
                "source_changed", "The original changed during download. Resynchronize Drive."
            )
        info, thumb_data, playback_id = {}, None, None
        if kind == "photo":
            if path.stat().st_size > 64 * 1024 * 1024:
                raise ProductError(
                    "photo_too_large", "Photographs must be at most 64 MiB for bounded decoding."
                )
            image = decode_image(path.read_bytes())
            info = {"width": image.shape[1], "height": image.shape[0], "duration": None}
            samples = [(0, None, image)]
            total = 1
        else:
            info = probe(path)
            total = math.ceil(info["duration"] * settings.video_fps)
            samples = frames(path, info, ctx.check)
        ctx.progress(0, total)
        processed = 0
        for index, timestamp, image in samples:
            processed = index + 1
            ctx.check()
            if thumb_data is None:
                # Keep this small JPEG until processing finishes. A long video must
                # not outlive the temporary artifact's cleanup deadline.
                thumb_data = thumbnail(image)
            for face in model.detect(image):
                participant = None
                if settings.recognition_mode == "enrolled":
                    match = identify(
                        face.embedding,
                        refs,
                        settings.similarity_threshold,
                        settings.identity_margin,
                    )
                    if not match:
                        continue
                    participant, score = match
                    best[participant] = max(best.get(participant, -1), score)
                    if timestamp is not None:
                        observations[participant].append(timestamp)
                pending.append(
                    FaceDetection(
                        media_id=identity,
                        participant_id=participant,
                        embedding=face.embedding,
                        model_version=model.version,
                        timestamp_ms=timestamp,
                        frame_index=index if timestamp is not None else None,
                        box=face.box,
                        detection_score=face.score,
                        batch_id=batch_id,
                    )
                )
                if len(pending) >= 100:
                    flush()
            if index % 10 == 0:
                ctx.progress(index + 1, total)
        flush()
        # FFprobe reports MOV and MP4 using the same format-family string. Drive's
        # MIME metadata distinguishes QuickTime originals that need an MP4 copy.
        if kind == "video" and needs_playback(info, source_mime):
            playable = Path(directory) / "playback.mp4"
            transcode(path, playable)
            playback_id = publish_artifact(
                playable,
                "playback",
                "video/mp4",
                media_id=identity,
                minutes=settings.staging_ttl_minutes,
            )
        thumb_id = (
            publish_artifact(
                thumb_data,
                "thumbnail",
                "image/jpeg",
                media_id=identity,
                minutes=settings.staging_ttl_minutes,
            )
            if thumb_data is not None
            else None
        )
        with get_db() as db:
            ctx.fence(db, payload["epoch"])
            media = db.get(Media, identity)
            if not media or media.deleted_at or media.drive_version != payload["version"]:
                raise ProductError("source_changed", "The source was replaced during indexing.")
            for table in (Appearance, ParticipantMedia, SearchResult):
                db.execute(delete(table).where(table.media_id == identity))
            db.execute(
                delete(FaceDetection).where(
                    FaceDetection.media_id == identity,
                    (FaceDetection.batch_id.is_(None)) | (FaceDetection.batch_id != batch_id),
                )
            )
            db.execute(
                update(FaceDetection)
                .where(FaceDetection.batch_id == batch_id)
                .values(batch_id=None)
            )
            for participant, score in best.items():
                db.add(
                    ParticipantMedia(
                        participant_id=participant,
                        media_id=identity,
                        similarity=score,
                        pipeline_version=payload["pipeline"],
                    )
                )
                for start, end in intervals(
                    observations[participant], round((info.get("duration") or 0) * 1000)
                ):
                    db.add(
                        Appearance(
                            media_id=identity,
                            participant_id=participant,
                            start_ms=start,
                            end_ms=end,
                            similarity=score,
                        )
                    )
            old_ids = [value for value in (media.thumbnail_id, media.playback_id) if value]
            if old_ids:
                db.execute(
                    update(Artifact).where(Artifact.id.in_(old_ids)).values(expires_at=now())
                )
            media.width, media.height, media.duration_seconds = (
                info["width"],
                info["height"],
                info.get("duration"),
            )
            media.thumbnail_id, media.playback_id = thumb_id, playback_id
            for artifact_id in (thumb_id, playback_id):
                if artifact_id:
                    db.get(Artifact, artifact_id).expires_at = now() + timedelta(days=3650)
            media.indexed_version, media.indexed_model, media.indexed_epoch = (
                payload["version"],
                payload["pipeline"],
                payload["epoch"],
            )
            media.status, media.updated_at = "ready", now()
            db.commit()
        ctx.progress(processed, processed)


def search_faces(ctx, payload):
    if get_settings().recognition_mode == "direct":
        from app.direct_search import search_album

        return search_album(ctx, payload)
    with get_db() as db:
        previous = db.get(Search, uuid.UUID(payload["search_id"]))
        if previous and previous.status == "ready":
            return
    model = engine()
    settings = get_settings()
    candidates = []
    with get_db() as db:
        search = db.get(Search, uuid.UUID(payload["search_id"]))
        if not search:
            raise ProductError("session_expired", "The search session expired.")
        epoch = search.epoch
        ctx.expected_epoch, ctx.session_id = epoch, search.session_id
        references = active_references(db, model.version)
    for index, value in enumerate(payload["references"]):
        with get_db() as db:
            artifact = db.get(Artifact, uuid.UUID(value))
            if not artifact:
                raise ProductError(
                    "reference_expired", "The reference expired. Please submit again."
                )
            faces = model.detect(
                decode_image(read_reference(artifact), reference=True), reference=True
            )
        result = identify(
            faces[0].embedding, references, settings.similarity_threshold, settings.identity_margin
        )
        if result:
            candidates.append(result[0])
        ctx.progress(index + 1, len(payload["references"]))
    if len(set(candidates)) > 1:
        raise ProductError(
            "inconsistent_references", "The uploaded references matched different participants."
        )
    participant = candidates[0] if candidates else None
    with get_db() as db:
        ctx.fence(db, epoch)
        search = db.get(Search, uuid.UUID(payload["search_id"]))
        if not search or not db.scalar(
            select(AccessSession).where(
                AccessSession.id == search.session_id, AccessSession.expires_at > now()
            )
        ):
            raise ProductError("session_expired", "The search session expired.")
        search.participant_id, search.status = participant, "ready"
        if participant:
            for match in db.scalars(
                select(ParticipantMedia)
                .join(Media)
                .where(
                    ParticipantMedia.participant_id == participant,
                    Media.deleted_at.is_(None),
                    Media.status == "ready",
                    Media.indexed_epoch == epoch,
                    Media.indexed_version == Media.drive_version,
                    Media.indexed_model == pipeline_version(),
                )
            ):
                times = list(
                    db.scalars(
                        select(Appearance.start_ms)
                        .where(
                            Appearance.media_id == match.media_id,
                            Appearance.participant_id == participant,
                        )
                        .order_by(Appearance.start_ms)
                    )
                )
                db.add(
                    SearchResult(
                        search_id=search.id,
                        media_id=match.media_id,
                        similarity=match.similarity,
                        matching_timestamps_ms=times,
                    )
                )
        retire_references(db, payload)
        db.commit()


def safe_filename(name: str, identity: uuid.UUID) -> str:
    clean = "".join(
        c for c in name.replace("\\", "/").split("/")[-1] if ord(c) >= 32 and c not in ':<>"|?*'
    )
    clean = clean.encode("utf-8")[:180].decode("utf-8", errors="ignore")
    return f"{identity.hex}-{clean or 'original'}"


def export_media(ctx, payload):
    settings = get_settings()
    identity = uuid.UUID(payload["export_id"])
    with get_db() as db:
        export = db.get(DownloadJob, identity)
        if export and export.status == "ready" and export.artifact_id:
            return
        search = db.get(Search, export.search_id) if export else None
        if not search:
            raise ProductError("session_expired", "The export session expired.")
        session = db.get(AccessSession, search.session_id)
        if not session or session.expires_at.replace(tzinfo=now().tzinfo) <= now():
            raise ProductError("session_expired", "The export session expired.")
        epoch, session_id, participant = search.epoch, search.session_id, search.participant_id
        ctx.expected_epoch, ctx.session_id = epoch, session_id
        ids = [uuid.UUID(value) for value in export.media_ids]
        sources = list(db.scalars(media_for_search(search).where(Media.id.in_(ids))))
        if len(sources) != len(ids):
            raise ProductError(
                "media_changed", "Some selected originals are no longer in this search."
            )
        if sum(row.byte_size or 0 for row in sources) > settings.max_export_bytes:
            raise ProductError(
                "export_too_large", "Select fewer files; this export exceeds the configured limit."
            )
        kind, clip_start, clip_end = export.kind, export.clip_start_ms, export.clip_end_ms
        export.status = "running"
        db.commit()
    drive = Drive()
    with temporary(ctx) as directory:
        path = Path(directory) / ("export.zip" if kind == "zip" else "clip.mp4")
        if kind == "zip":
            written = 0
            with zipfile.ZipFile(path, "w", zipfile.ZIP_STORED, allowZip64=True) as archive:
                for index, media in enumerate(sources):
                    with get_db() as db:
                        ctx.fence(db, epoch)
                        if not db.get(AccessSession, session_id):
                            raise ProductError("session_expired", "The export session expired.")
                    metadata = drive.stat(media.drive_file_id)
                    if (
                        metadata.get("trashed")
                        or str(metadata.get("version") or metadata.get("modifiedTime"))
                        != media.drive_version
                    ):
                        raise ProductError(
                            "source_changed",
                            "A selected original changed. Resynchronize Drive and search again.",
                        )
                    with drive.response(media.drive_file_id, media=True) as response:
                        with archive.open(
                            safe_filename(media.filename, media.id), "w", force_zip64=True
                        ) as output:
                            for chunk in response.iter_content(1024 * 1024):
                                ctx.check()
                                written += len(chunk)
                                if (
                                    written > settings.max_export_bytes
                                    or shutil.disk_usage(directory).free < 32 * 1024 * 1024
                                ):
                                    raise ProductError(
                                        "export_too_large",
                                        "The export reached a configured storage limit. Select fewer files.",
                                    )
                                output.write(chunk)
                    ctx.progress(index + 1, len(sources))
            mime = "application/zip"
        else:
            media = sources[0]
            if media.kind != "video":
                raise ProductError("not_video", "Clips are available only for videos.")
            original = Path(directory) / "original"
            drive.download(media.drive_file_id, original, ctx.check)
            transcode(original, path, clip_start / 1000, clip_end / 1000)
            mime = "video/mp4"
            ctx.progress(1, 1)
        for media in sources:
            metadata = drive.stat(media.drive_file_id)
            if (
                metadata.get("trashed")
                or str(metadata.get("version") or metadata.get("modifiedTime"))
                != media.drive_version
            ):
                raise ProductError(
                    "source_changed",
                    "A selected original changed during export. Search again after synchronization.",
                )
        artifact_id = publish_artifact(
            path, kind, mime, session_id=session_id, participant_id=participant
        )
        with get_db() as db:
            ctx.fence(db, epoch)
            export = db.get(DownloadJob, identity)
            if not export or not db.get(AccessSession, session_id):
                db.execute(
                    update(Artifact).where(Artifact.id == artifact_id).values(expires_at=now())
                )
                db.commit()
                raise ProductError("session_expired", "The export session expired.")
            export.artifact_id, export.status = artifact_id, "ready"
            db.get(Artifact, artifact_id).expires_at = export.expires_at
            db.commit()


HANDLERS = {
    "sync": sync_drive,
    "enroll": enroll,
    "index": index_media,
    "search": search_faces,
    "zip": export_media,
    "clip": export_media,
}
