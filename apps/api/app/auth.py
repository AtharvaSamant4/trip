import hashlib
import secrets
import threading
import time
from datetime import timedelta
from typing import Annotated

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import Depends, HTTPException, Request, Response
from redis import Redis
from redis.exceptions import RedisError
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import AccessSession, Artifact, Search, Trip, database_session, now
from app.main import COOKIE, get_redis

Db = Annotated[Session, Depends(database_session, scope="function")]
Queue = Annotated[Redis, Depends(get_redis)]
_password_slots = threading.BoundedSemaphore(2)


def visitor(request: Request, db: Db) -> AccessSession:
    value = hashlib.sha256(request.cookies.get(COOKIE, "").encode()).hexdigest()
    row = db.scalar(
        select(AccessSession).where(
            AccessSession.token_hash == value, AccessSession.expires_at > now()
        )
    )
    if not row:
        raise HTTPException(401, "Your session expired. Start a new search.")
    return row


Visitor = Annotated[AccessSession, Depends(visitor)]


def owned_search(search_id, db, session_id):
    row = db.scalar(select(Search).where(Search.id == search_id, Search.session_id == session_id))
    if not row:
        raise HTTPException(404, "Search not found.")
    return row


def limit(redis, request, category, count=20, seconds=300):
    peer = request.client.host if request.client else "unknown"
    key = f"{category}:{hashlib.sha256(peer.encode()).hexdigest()}:{int(time.time()) // seconds}"
    try:
        with redis.pipeline() as pipeline:
            pipeline.incr(key)
            pipeline.expire(key, seconds + 10)
            attempts, _ = pipeline.execute()
    except RedisError:
        raise HTTPException(503, "Access protection is temporarily unavailable.") from None
    if attempts > count:
        raise HTTPException(429, "Too many attempts. Please wait a few minutes.")


def unlock(code, request, response: Response, db, redis):
    limit(redis, request, "access")
    if not _password_slots.acquire(blocking=False):
        raise HTTPException(429, "The access gate is busy. Please try again in a moment.")
    try:
        PasswordHasher().verify(get_settings().trip_access_code_hash, code)
    except (VerificationError, InvalidHashError):
        raise HTTPException(401, "That trip access code does not match.") from None
    finally:
        _password_slots.release()
    old_hash = hashlib.sha256(request.cookies.get(COOKIE, "").encode()).hexdigest()
    previous = db.scalar(select(AccessSession).where(AccessSession.token_hash == old_hash))
    if previous:
        forget(db, previous)
    return start_session(response, db)


def start_session(response, db):
    token = secrets.token_urlsafe(32)
    settings = get_settings()
    expires = now() + timedelta(minutes=settings.session_ttl_minutes)
    db.add(AccessSession(token_hash=hashlib.sha256(token.encode()).hexdigest(), expires_at=expires))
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
    return {"expires_at": expires, "mode": "real"}


def forget(db, row):
    db.scalar(select(Trip).where(Trip.id.is_(True)).with_for_update())
    db.execute(update(Artifact).where(Artifact.session_id == row.id).values(expires_at=now()))
    db.delete(row)
    db.commit()
