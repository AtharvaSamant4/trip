import re
from urllib.parse import quote

from fastapi import HTTPException
from fastapi.responses import FileResponse, StreamingResponse

from app.config import get_settings
from app.db import AccessSession, get_db, now
from app.errors import ProductError
from app.services.drive import Drive
from app.services.storage import store


def validate_range(value: str | None, size: int | None):
    if value is None:
        return None
    match = re.fullmatch(r"bytes=(\d*)-(\d*)", value)
    valid = match and any(match.groups())
    if valid and size:
        first, last = match.groups()
        valid = (not first and int(last) > 0) or (
            bool(first) and int(first) < size and (not last or int(last) >= int(first))
        )
    if not valid:
        raise HTTPException(
            416,
            "Requested byte range is unavailable.",
            headers={"Content-Range": f"bytes */{size or '*'}"},
        )
    return value


def disposition(filename, attachment=False):
    clean = "".join(c for c in filename if ord(c) >= 32)[:220]
    return f"{'attachment' if attachment else 'inline'}; filename*=UTF-8''{quote(clean, safe='')}"


def original(media, request, session_id, download=False):
    drive = Drive()
    metadata = drive.stat(media.drive_file_id)
    if (
        metadata.get("trashed")
        or str(metadata.get("version") or metadata.get("modifiedTime")) != media.drive_version
    ):
        raise HTTPException(
            409, "The source changed. Ask the administrator to resynchronize Drive."
        )
    value = validate_range(request.headers.get("range"), media.byte_size)
    context = drive.response(media.drive_file_id, media=True, range_header=value)
    upstream = context.__enter__()
    headers = {
        "Accept-Ranges": "bytes",
        "Content-Disposition": disposition(media.filename, download),
    }
    for key in ("Content-Length", "Content-Range"):
        if upstream.headers.get(key):
            headers[key] = upstream.headers[key]

    def stream():
        since_check = 8 * 1024 * 1024
        try:
            for chunk in upstream.iter_content(1024 * 1024):
                if since_check >= 8 * 1024 * 1024:
                    with get_db() as db:
                        session = db.get(AccessSession, session_id)
                        if not session or session.expires_at.replace(tzinfo=now().tzinfo) <= now():
                            return
                    since_check = 0
                since_check += len(chunk)
                yield chunk
        finally:
            context.__exit__(None, None, None)

    if request.method == "HEAD":
        context.__exit__(None, None, None)
        return StreamingResponse(
            iter(()), status_code=upstream.status_code, media_type=media.mime_type, headers=headers
        )
    from starlette.background import BackgroundTask

    return StreamingResponse(
        stream(),
        status_code=upstream.status_code,
        media_type=media.mime_type,
        headers=headers,
        background=BackgroundTask(context.__exit__, None, None, None),
    )


def artifact_file(artifact, request, filename="download", download=False):
    if (
        not artifact
        or not artifact.ready
        or artifact.expires_at.replace(tzinfo=now().tzinfo) <= now()
    ):
        raise HTTPException(410, "The temporary file expired. Generate it again.")
    value = validate_range(request.headers.get("range"), artifact.byte_size)
    headers = {"Content-Disposition": disposition(filename, download), "Accept-Ranges": "bytes"}
    private = store()
    private.ensure_private()
    if get_settings().artifact_backend == "local":
        path = private._path(artifact.object_key)
        if not path.is_file():
            raise HTTPException(410, "The private artifact is unavailable. Generate it again.")
        return FileResponse(path, media_type=artifact.mime_type, headers=headers)
    client_context = private._client()
    client = client_context.__enter__()
    response_context = client.stream(
        "GET", private._url(artifact.object_key), headers={"Range": value} if value else {}
    )
    try:
        response = response_context.__enter__()
        if response.status_code not in (200, 206):
            raise ProductError(
                "artifact_unavailable", "The private artifact is temporarily unavailable.", True
            )
    except Exception:
        client_context.__exit__(None, None, None)
        raise
    for key in ("Content-Length", "Content-Range"):
        if response.headers.get(key):
            headers[key] = response.headers[key]

    def close():
        response_context.__exit__(None, None, None)
        client_context.__exit__(None, None, None)

    if request.method == "HEAD":
        close()
        return StreamingResponse(
            iter(()),
            status_code=response.status_code,
            media_type=artifact.mime_type,
            headers=headers,
        )

    def stream():
        try:
            yield from response.iter_bytes(1024 * 1024)
        finally:
            close()

    from starlette.background import BackgroundTask

    return StreamingResponse(
        stream(),
        status_code=response.status_code,
        media_type=artifact.mime_type,
        headers=headers,
        background=BackgroundTask(close),
    )
