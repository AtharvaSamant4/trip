import hashlib
import io
import secrets
import time
import uuid
import warnings
import zipfile
from datetime import timedelta
from functools import lru_cache
from typing import Annotated

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import JSONResponse
from PIL import Image, UnidentifiedImageError
from pydantic import BaseModel, Field
from redis import Redis
from redis.exceptions import RedisError
from sqlalchemy import delete, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.formparsers import MultiPartParser

from app.config import get_settings
from app.db import AccessSession, Search, database_session, now
from app.services.recognition import (
    DEMO_MEDIA,
    PhotoRecognitionService,
    demo_original,
    recognition_service,
)

COOKIE = "trip_session"
CONSENT_VERSION = "selfie-search-v1"
MAX_REQUEST_BYTES = 14 * 1024 * 1024
Image.MAX_IMAGE_PIXELS = 20_000_000
# Keep accepted selfies in memory; BodyLimitMiddleware caps the entire multipart request.
MultiPartParser.spool_max_size = MAX_REQUEST_BYTES


class BodyLimitMiddleware:
    """Bound multipart bytes before Starlette can spool an upload to disk."""

    def __init__(self, app, max_bytes=MAX_REQUEST_BYTES):
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        if scope["method"] not in {"POST", "PUT", "PATCH"}:
            return await self.app(scope, receive, send)
        body = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            body.extend(message.get("body", b""))
            if len(body) > self.max_bytes:
                response = JSONResponse(
                    {"detail": "Upload exceeds the request size limit. Choose smaller photos."},
                    status_code=413,
                )
                return await response(scope, receive, send)
            if not message.get("more_body", False):
                break

        async def bounded_receive():
            nonlocal body
            if body is not None:
                message = {"type": "http.request", "body": bytes(body), "more_body": False}
                body = None
                return message
            return await receive()

        await self.app(scope, bounded_receive, send)


@lru_cache
def get_redis():
    return Redis.from_url(get_settings().redis_url, socket_timeout=2, socket_connect_timeout=2)


def create_demo_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="Trip Memories",
        version="0.1.0",
        description="Architecture milestone. Recognition and media are synthetic fixtures.",
        docs_url="/docs" if settings.app_env != "production" else None,
        redoc_url=None,
        openapi_url="/openapi.json" if settings.app_env != "production" else None,
    )
    app.add_middleware(BodyLimitMiddleware)

    @app.middleware("http")
    async def privacy_headers_and_origin(request: Request, call_next):
        if request.method in {"POST", "DELETE", "PUT", "PATCH"}:
            if request.headers.get("origin") not in settings.origins:
                return JSONResponse({"detail": "Untrusted request origin"}, status_code=403)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    Db = Annotated[Session, Depends(database_session)]
    Queue = Annotated[Redis, Depends(get_redis)]

    def current_session(request: Request, db: Db) -> AccessSession:
        token = request.cookies.get(COOKIE, "")
        hashed = hashlib.sha256(token.encode()).hexdigest()
        session = db.scalar(
            select(AccessSession).where(
                AccessSession.token_hash == hashed, AccessSession.expires_at > now()
            )
        )
        if session is None:
            raise HTTPException(401, "Enter your trip access code to continue")
        return session

    Visitor = Annotated[AccessSession, Depends(current_session)]

    def owned_search(search_id: uuid.UUID, visitor: Visitor, db: Db) -> Search:
        search = db.scalar(
            select(Search).where(Search.id == search_id, Search.session_id == visitor.id)
        )
        if search is None:
            raise HTTPException(404, "Search not found")
        return search

    OwnedSearch = Annotated[Search, Depends(owned_search)]

    @app.get("/health/live")
    def live():
        return {"status": "ok", "recognition": "mock"}

    @app.get("/health/ready")
    def ready(db: Db, redis: Queue):
        try:
            db.execute(text("SELECT 1"))
            # Also check migrations, not just connectivity.
            db.execute(select(AccessSession.id).limit(1))
            db.execute(select(Search.id).limit(1))
            redis.ping()
        except (SQLAlchemyError, RedisError):
            raise HTTPException(503, "Database or queue is not ready") from None
        return {"status": "ready", "recognition": "mock"}

    class AccessRequest(BaseModel):
        code: str = Field(min_length=1, max_length=256)

    @app.post("/api/v1/access", status_code=201)
    def access(payload: AccessRequest, request: Request, response: Response, db: Db, redis: Queue):
        # Only trust the actual peer. Never trust a caller-supplied X-Forwarded-For.
        # The Next proxy shares a peer bucket; acceptable for eight friends (see deployment).
        peer = request.client.host if request.client else "unknown"
        key = f"access:{hashlib.sha256(peer.encode()).hexdigest()}:{int(time.time()) // 300}"
        try:
            with redis.pipeline() as pipeline:
                pipeline.incr(key)
                pipeline.expire(key, 310)
                attempts, _ = pipeline.execute()
        except RedisError:
            raise HTTPException(503, "Access protection is temporarily unavailable") from None
        if attempts > 20:
            raise HTTPException(429, "Too many attempts. Try again in five minutes.")
        if not secrets.compare_digest(payload.code.encode(), settings.trip_access_code.encode()):
            raise HTTPException(401, "That access code does not match")
        # Rotating access clears the current session's searches.
        old_token = request.cookies.get(COOKIE, "")
        db.execute(
            delete(AccessSession).where(
                AccessSession.token_hash == hashlib.sha256(old_token.encode()).hexdigest()
            )
        )
        token = secrets.token_urlsafe(32)
        expires = now() + timedelta(minutes=settings.session_ttl_minutes)
        db.add(
            AccessSession(token_hash=hashlib.sha256(token.encode()).hexdigest(), expires_at=expires)
        )
        db.commit()
        response.set_cookie(
            COOKIE,
            token,
            max_age=settings.session_ttl_minutes * 60,
            httponly=True,
            secure=settings.cookie_secure,
            samesite="strict",
            path="/api",
        )
        return {"expires_at": expires, "mode": "mock"}

    @app.get("/api/v1/session")
    def session_status(visitor: Visitor):
        return {"expires_at": visitor.expires_at, "mode": "mock"}

    @app.delete("/api/v1/session", status_code=204)
    def forget(visitor: Visitor, db: Db, response: Response):
        db.delete(visitor)
        db.commit()
        response.delete_cookie(
            COOKIE, path="/api", secure=settings.cookie_secure, httponly=True, samesite="strict"
        )

    @app.post("/api/v1/searches", status_code=201)
    async def create_search(
        visitor: Visitor,
        db: Db,
        references: Annotated[list[UploadFile], File()],
        consent: Annotated[bool, Form()],
        service: Annotated[PhotoRecognitionService, Depends(recognition_service)],
    ):
        try:
            if not consent:
                raise HTTPException(422, "Consent is required before a selfie search")
            if not 1 <= len(references) <= 3:
                raise HTTPException(422, "Upload between one and three reference photos")
            images = []
            for upload in references:
                data = await upload.read(4 * 1024 * 1024 + 1)
                if len(data) > 4 * 1024 * 1024:
                    raise HTTPException(413, "Each reference must be 4 MiB or smaller")
                try:
                    with warnings.catch_warnings():
                        warnings.simplefilter("error", Image.DecompressionBombWarning)
                        with Image.open(io.BytesIO(data)) as image:
                            if image.format not in {"JPEG", "PNG", "WEBP"}:
                                raise ValueError("Unsupported format")
                            image.verify()
                except (
                    UnidentifiedImageError,
                    OSError,
                    ValueError,
                    Image.DecompressionBombError,
                    Image.DecompressionBombWarning,
                ):
                    raise HTTPException(
                        422, "Use a valid JPEG, PNG, or WebP photo under 20 MP"
                    ) from None
                images.append(data)
            # Milestone 1 is synchronous and deterministic. No images/vectors are persisted.
            matches = service.find_matches(images)
            search = Search(
                session_id=visitor.id, consent_version=CONSENT_VERSION, reference_count=len(images)
            )
            db.add(search)
            db.commit()
            return {
                "id": search.id,
                "mode": "mock",
                "count": len(matches),
                "notice": "Synthetic demo results; no face recognition was performed.",
            }
        finally:
            for upload in references:
                await upload.close()

    @app.get("/api/v1/searches/{search_id}")
    def results(search_id: uuid.UUID, search: OwnedSearch):
        return {
            "id": search.id,
            "mode": "mock",
            "items": [
                {
                    "id": media.id,
                    "title": media.title,
                    "caption": media.caption,
                    "filename": media.filename,
                    "kind": media.kind,
                    "timestamps": [],
                    "preview_url": f"/api/v1/searches/{search_id}/media/{media.id}",
                    "download_url": f"/api/v1/searches/{search_id}/media/{media.id}?download=true",
                }
                for media in DEMO_MEDIA
            ],
        }

    @app.get("/api/v1/searches/{search_id}/media/{media_id}")
    def media(media_id: str, search: OwnedSearch, download: bool = False):
        item = next((m for m in DEMO_MEDIA if m.id == media_id), None)
        if item is None:
            raise HTTPException(404, "Media not found")
        headers = {"Content-Security-Policy": "default-src 'none'; sandbox"}
        if download:
            headers["Content-Disposition"] = f'attachment; filename="{item.filename}"'
        return Response(demo_original(media_id), media_type="image/svg+xml", headers=headers)

    class DownloadRequest(BaseModel):
        media_ids: list[str] = Field(min_length=1, max_length=3)

    @app.post("/api/v1/searches/{search_id}/downloads")
    def download_zip(payload: DownloadRequest, search: OwnedSearch):
        by_id = {m.id: m for m in DEMO_MEDIA}
        ids = list(dict.fromkeys(payload.media_ids))
        if any(media_id not in by_id for media_id in ids):
            raise HTTPException(404, "Media not found in this search")
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            for media_id in ids:
                archive.writestr(by_id[media_id].filename, demo_original(media_id))
        return Response(
            buffer.getvalue(),
            media_type="application/zip",
            headers={"Content-Disposition": 'attachment; filename="trip-memories-demo.zip"'},
        )

    return app


def create_app() -> FastAPI:
    if get_settings().demo_mode:
        return create_demo_app()
    from app.api import create_product_app

    return create_product_app()
