import uuid
from datetime import timedelta
from typing import Annotated

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from redis.exceptions import RedisError
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool

from app.auth import Db, Queue, Visitor, forget, limit, owned_search, unlock
from app.config import get_settings
from app.db import (
    AccessSession,
    Appearance,
    Artifact,
    DownloadJob,
    Job,
    Media,
    Participant,
    Search,
    SearchResult,
    Trip,
    now,
)
from app.delivery import artifact_file, original
from app.errors import ProductError
from app.jobs import enqueue
from app.main import COOKIE, BodyLimitMiddleware
from app.services.faces import CALIBRATION_REQUIRED, manifest, pipeline_version
from app.services.images import decode_image
from app.services.storage import stage, store


def job_json(job):
    if not job:
        return {"status": "pending", "completed": 0, "total": 0}
    return {
        "status": job.status,
        "completed": job.progress,
        "total": job.total,
        "attempt": job.attempts,
        "error_code": job.last_error_code,
        "message": job.error_message,
    }


def create_product_app():
    settings = get_settings()
    app = FastAPI(
        title="Trip Memories",
        version="1.0.0",
        docs_url=None if settings.app_env == "production" else "/docs",
        redoc_url=None,
        openapi_url=None if settings.app_env == "production" else "/openapi.json",
    )
    app.add_middleware(BodyLimitMiddleware, max_bytes=4 * 1024 * 1024)

    @app.middleware("http")
    async def private_requests(request: Request, call_next):
        if (
            request.method in {"POST", "DELETE", "PUT", "PATCH"}
            and request.headers.get("origin") not in settings.origins
        ):
            return JSONResponse({"detail": "Untrusted request origin."}, status_code=403)
        response = await call_next(request)
        response.headers.update(
            {
                "Cache-Control": "private, no-store",
                "X-Content-Type-Options": "nosniff",
                "Referrer-Policy": "no-referrer",
                "X-Frame-Options": "DENY",
            }
        )
        return response

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.origins,
        allow_credentials=True,
        allow_methods=["GET", "HEAD", "POST", "DELETE"],
        allow_headers=["Content-Type", "Range"],
        expose_headers=["Content-Length", "Content-Range", "Content-Disposition"],
    )

    @app.exception_handler(ProductError)
    async def product_error(_, error):
        return JSONResponse(
            {"detail": error.message, "code": error.code},
            status_code=503 if error.retryable else 422,
        )

    @app.exception_handler(SQLAlchemyError)
    async def database_error(_, error):
        import logging

        logging.getLogger("trip.api").error("database_request_failed type=%s", type(error).__name__)
        return JSONResponse(
            {"detail": "The database is temporarily unavailable. Please retry."}, status_code=503
        )

    @app.get("/health/live")
    def live():
        return {"status": "ok", "recognition": "real"}

    @app.get("/health/ready")
    def ready(db: Db, redis: Queue):
        try:
            db.execute(select(Trip.id).limit(1))
            db.execute(select(Job.id).limit(1))
            redis.ping()
            manifest(settings.model_manifest)
            store().ensure_private()
        except (SQLAlchemyError, RedisError, ProductError):
            raise HTTPException(
                503, "Database, queue, or model configuration is not ready."
            ) from None
        return {"status": "ready", "recognition": "real"}

    @app.get("/api/v1/info")
    def info(db: Db):
        trip = db.get(Trip, True)
        return {
            "title": trip.name if trip else "Trip Memories",
            "privacy_contact": settings.privacy_contact,
            "mode": "real",
            "reference_limit": 3,
            "max_reference_bytes": 4 * 1024 * 1024,
        }

    class Access(BaseModel):
        code: str = Field(min_length=1, max_length=256)

    @app.post("/api/v1/access", status_code=201)
    def access(body: Access, request: Request, response: Response, db: Db, redis: Queue):
        return unlock(body.code, request, response, db, redis)

    @app.get("/api/v1/session")
    def session(visitor: Visitor, db: Db):
        indexing = db.scalar(
            select(func.count())
            .select_from(Job)
            .where(Job.kind == "index", Job.status.in_(["pending", "running"]))
        )
        return {
            "expires_at": visitor.expires_at,
            "mode": "real",
            "album_indexing": indexing,
            "search_setup_message": (
                CALIBRATION_REQUIRED if settings.similarity_threshold is None else None
            ),
        }

    @app.delete("/api/v1/session", status_code=204)
    def delete_session(visitor: Visitor, db: Db, response: Response):
        forget(db, visitor)
        response.delete_cookie(
            COOKIE, path="/api", secure=settings.cookie_secure, httponly=True, samesite="strict"
        )

    @app.post("/api/v1/searches", status_code=202)
    async def new_search(
        visitor: Visitor,
        db: Db,
        request: Request,
        redis: Queue,
        references: Annotated[list[UploadFile], File()],
        consent: Annotated[bool, Form()],
    ):
        try:
            limit(redis, request, "search", count=24)
            if not consent:
                raise HTTPException(422, "Consent is required for a private biometric search.")
            if not 1 <= len(references) <= 3:
                raise HTTPException(422, "Choose one to three reference photos.")
            if (
                db.scalar(
                    select(func.count())
                    .select_from(Search)
                    .where(Search.session_id == visitor.id, Search.status == "pending")
                )
                >= settings.max_active_searches
            ):
                raise HTTPException(
                    429, "Wait for your current searches to finish before starting another."
                )
            trip = db.get(Trip, True)
            if not trip:
                raise HTTPException(503, "The administrator has not initialized this trip.")
            version = pipeline_version()
            active = db.scalar(
                select(func.count())
                .select_from(Participant)
                .where(
                    Participant.enrollment_status == "ready",
                    Participant.revoked_at.is_(None),
                    Participant.consented_at.is_not(None),
                )
            )
            indexed = db.scalar(
                select(func.count())
                .select_from(Media)
                .where(
                    Media.deleted_at.is_(None),
                    Media.status == "ready",
                    Media.indexed_epoch == trip.consent_epoch,
                    Media.indexed_version == Media.drive_version,
                    Media.indexed_model == version,
                )
            )
            if not active or not indexed:
                raise HTTPException(
                    409,
                    "The album is still being prepared. Ask the administrator to complete enrollment and indexing before searching.",
                )
            epoch = trip.consent_epoch
            data = []
            for upload in references:
                content = await upload.read(4 * 1024 * 1024 + 1)
                await run_in_threadpool(decode_image, content, reference=True)
                data.append(content)
            artifacts = [
                await run_in_threadpool(stage, db, content, session_id=visitor.id)
                for content in data
            ]
            # Staging commits independently so crashes remain cleanup-tracked.
            # Recheck admission atomically after those commits and before queuing.
            current = db.scalar(
                select(Trip)
                .where(Trip.id.is_(True))
                .with_for_update()
                .execution_options(populate_existing=True)
            )
            try:
                if not db.scalar(
                    select(AccessSession.id).where(
                        AccessSession.id == visitor.id, AccessSession.expires_at > now()
                    )
                ):
                    raise HTTPException(401, "Your session expired. Enter the trip code again.")
                if not current or current.consent_epoch != epoch:
                    raise HTTPException(409, "Enrollment changed. Please submit a fresh search.")
                if (
                    db.scalar(
                        select(func.count())
                        .select_from(Search)
                        .where(Search.session_id == visitor.id, Search.status == "pending")
                    )
                    >= settings.max_active_searches
                ):
                    raise HTTPException(
                        429, "Wait for your current searches to finish before starting another."
                    )
            except HTTPException:
                from app.processing import retire_references

                retire_references(db, {"references": [str(row.id) for row in artifacts]})
                db.commit()
                raise
            search = Search(
                id=uuid.uuid4(),
                session_id=visitor.id,
                consent_version="biometric-search-v2",
                reference_count=len(references),
                epoch=epoch,
            )
            db.add(search)
            db.flush()
            enqueue(
                db,
                "search",
                f"search:{search.id}",
                {"search_id": str(search.id), "references": [str(row.id) for row in artifacts]},
            )
            db.commit()
            return {"id": search.id, "status": "pending", "mode": "real"}
        finally:
            for upload in references:
                await upload.close()

    @app.get("/api/v1/searches")
    def history(visitor: Visitor, db: Db):
        return {
            "items": [
                {"id": row.id, "created_at": row.created_at, "status": row.status}
                for row in db.scalars(
                    select(Search)
                    .where(Search.session_id == visitor.id)
                    .order_by(Search.created_at.desc())
                    .limit(100)
                )
            ]
        }

    def available_media(db, search):
        return (
            select(Media)
            .join(SearchResult)
            .where(
                SearchResult.search_id == search.id,
                Media.deleted_at.is_(None),
                Media.status == "ready",
                Media.indexed_epoch == search.epoch,
                Media.indexed_version == Media.drive_version,
            )
        )

    @app.get("/api/v1/searches/{search_id}")
    def results(
        search_id: uuid.UUID,
        visitor: Visitor,
        db: Db,
        offset: int = Query(default=0, ge=0),
        limit_count: int = Query(default=100, ge=1, le=200),
    ):
        search = owned_search(search_id, db, visitor.id)
        job = db.scalar(select(Job).where(Job.dedup_key == f"search:{search.id}"))
        rows = list(
            db.scalars(
                available_media(db, search)
                .order_by(Media.filename, Media.id)
                .offset(offset)
                .limit(limit_count)
            )
        )
        counts = dict(
            db.execute(
                select(Media.kind, func.count())
                .join(SearchResult)
                .where(
                    SearchResult.search_id == search.id,
                    Media.deleted_at.is_(None),
                    Media.status == "ready",
                    Media.indexed_epoch == search.epoch,
                    Media.indexed_version == Media.drive_version,
                )
                .group_by(Media.kind)
            ).all()
        )
        participant = db.get(Participant, search.participant_id) if search.participant_id else None
        times = {}
        if rows and search.participant_id:
            for media_id, value in db.execute(
                select(Appearance.media_id, Appearance.start_ms)
                .where(
                    Appearance.media_id.in_([row.id for row in rows]),
                    Appearance.participant_id == search.participant_id,
                )
                .order_by(Appearance.start_ms)
            ):
                times.setdefault(media_id, []).append(value)
        return {
            "id": search.id,
            "mode": "real",
            "status": search.status,
            "progress": job_json(job),
            "error_code": search.error_code,
            "message": search.error_message,
            "participant": participant.display_name if participant else None,
            "total": sum(counts.values()),
            "photos": counts.get("photo", 0),
            "videos": counts.get("video", 0),
            "next_offset": offset + len(rows)
            if offset + len(rows) < sum(counts.values())
            else None,
            "items": [
                {
                    "id": media.id,
                    "kind": media.kind,
                    "filename": media.filename,
                    "title": media.filename,
                    "mime_type": media.mime_type,
                    "byte_size": media.byte_size,
                    "duration_seconds": media.duration_seconds,
                    "width": media.width,
                    "height": media.height,
                    "timestamps": times.get(media.id, []),
                    "preview_url": f"/api/v1/searches/{search.id}/media/{media.id}/preview",
                    "original_url": f"/api/v1/searches/{search.id}/media/{media.id}",
                    "playback_url": f"/api/v1/searches/{search.id}/media/{media.id}/playback",
                    "download_url": f"/api/v1/searches/{search.id}/media/{media.id}?download=true",
                }
                for media in rows
            ],
        }

    def authorized_media(search_id, media_id, visitor, db):
        search = owned_search(search_id, db, visitor.id)
        media = db.scalar(available_media(db, search).where(Media.id == media_id))
        if not media or search.status != "ready":
            raise HTTPException(404, "Media not found in this search.")
        return media

    @app.api_route("/api/v1/searches/{search_id}/media/{media_id}", methods=["GET", "HEAD"])
    def media(
        search_id: uuid.UUID,
        media_id: uuid.UUID,
        request: Request,
        visitor: Visitor,
        db: Db,
        download: bool = False,
    ):
        row = authorized_media(search_id, media_id, visitor, db)
        return original(row, request, visitor.id, download)

    @app.api_route("/api/v1/searches/{search_id}/media/{media_id}/preview", methods=["GET", "HEAD"])
    def preview(
        search_id: uuid.UUID, media_id: uuid.UUID, request: Request, visitor: Visitor, db: Db
    ):
        row = authorized_media(search_id, media_id, visitor, db)
        if row.thumbnail_id:
            return artifact_file(
                db.get(Artifact, row.thumbnail_id), request, "preview.jpg", session_id=visitor.id
            )
        if row.kind == "photo":
            return original(row, request, visitor.id)
        raise HTTPException(404, "A preview is not available yet.")

    @app.api_route(
        "/api/v1/searches/{search_id}/media/{media_id}/playback", methods=["GET", "HEAD"]
    )
    def playback(
        search_id: uuid.UUID, media_id: uuid.UUID, request: Request, visitor: Visitor, db: Db
    ):
        row = authorized_media(search_id, media_id, visitor, db)
        if row.kind != "video":
            raise HTTPException(404, "Video not found.")
        return (
            artifact_file(
                db.get(Artifact, row.playback_id), request, "video.mp4", session_id=visitor.id
            )
            if row.playback_id
            else original(row, request, visitor.id)
        )

    class ExportRequest(BaseModel):
        media_ids: list[uuid.UUID] | None = Field(default=None, min_length=1, max_length=10000)
        kind: str = "zip"
        start_ms: int | None = Field(default=None, ge=0)

    @app.post("/api/v1/searches/{search_id}/downloads", status_code=202)
    def export(
        search_id: uuid.UUID,
        body: ExportRequest,
        visitor: Visitor,
        db: Db,
        request: Request,
        redis: Queue,
    ):
        limit(redis, request, "export", count=24)
        search = owned_search(search_id, db, visitor.id)
        if search.status != "ready":
            raise HTTPException(409, "Wait for the search to finish.")
        rows = list(db.scalars(available_media(db, search)))
        if body.media_ids:
            ids = set(body.media_ids)
            rows = [row for row in rows if row.id in ids]
            if len(rows) != len(ids):
                raise HTTPException(404, "Some selected files are outside this search.")
        if not rows:
            raise HTTPException(422, "There are no matching originals to export.")
        if body.kind not in ("zip", "clip"):
            raise HTTPException(422, "Choose ZIP or clip export.")
        start = end = None
        if body.kind == "clip":
            if len(rows) != 1 or rows[0].kind != "video" or body.start_ms is None:
                raise HTTPException(422, "Choose one video and a matching appearance for a clip.")
            appearance = db.scalar(
                select(Appearance).where(
                    Appearance.media_id == rows[0].id,
                    Appearance.participant_id == search.participant_id,
                    Appearance.start_ms == body.start_ms,
                )
            )
            if not appearance:
                raise HTTPException(404, "Matching appearance not found.")
            start = max(0, appearance.start_ms - round(settings.clip_padding_seconds * 1000))
            end = min(
                round((rows[0].duration_seconds or 0) * 1000),
                appearance.end_ms + round(settings.clip_padding_seconds * 1000),
                start + settings.max_clip_seconds * 1000,
            )
        row = DownloadJob(
            id=uuid.uuid4(),
            search_id=search.id,
            kind=body.kind,
            media_ids=[str(item.id) for item in rows],
            clip_start_ms=start,
            clip_end_ms=end,
            expires_at=now() + timedelta(minutes=settings.export_ttl_minutes),
        )
        db.add(row)
        db.flush()
        job = enqueue(db, body.kind, f"export:{row.id}", {"export_id": str(row.id)})
        row.job_id = job.id
        db.commit()
        return {"id": row.id, "status": "pending"}

    @app.get("/api/v1/searches/{search_id}/downloads/{export_id}")
    def export_status(search_id: uuid.UUID, export_id: uuid.UUID, visitor: Visitor, db: Db):
        owned_search(search_id, db, visitor.id)
        row = db.scalar(
            select(DownloadJob).where(
                DownloadJob.id == export_id, DownloadJob.search_id == search_id
            )
        )
        if not row:
            raise HTTPException(404, "Export not found.")
        expired = row.expires_at.replace(tzinfo=now().tzinfo) <= now()
        return {
            "id": row.id,
            "status": "expired" if expired else row.status,
            "progress": job_json(db.get(Job, row.job_id)),
            "kind": row.kind,
            "download_url": f"/api/v1/searches/{search_id}/downloads/{row.id}/file"
            if row.status == "ready" and not expired
            else None,
        }

    @app.api_route(
        "/api/v1/searches/{search_id}/downloads/{export_id}/file", methods=["GET", "HEAD"]
    )
    def export_file(
        search_id: uuid.UUID, export_id: uuid.UUID, request: Request, visitor: Visitor, db: Db
    ):
        owned_search(search_id, db, visitor.id)
        row = db.scalar(
            select(DownloadJob).where(
                DownloadJob.id == export_id, DownloadJob.search_id == search_id
            )
        )
        if not row or row.status != "ready":
            raise HTTPException(404, "Export is not ready.")
        if row.expires_at.replace(tzinfo=now().tzinfo) <= now():
            raise HTTPException(410, "The export expired. Generate it again.")
        return artifact_file(
            db.get(Artifact, row.artifact_id),
            request,
            "trip-memories.zip" if row.kind == "zip" else "trip-memory-clip.mp4",
            True,
            session_id=visitor.id,
        )

    return app
