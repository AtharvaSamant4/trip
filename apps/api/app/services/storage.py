import io
import os
import re
import uuid
from contextlib import contextmanager
from datetime import timedelta
from functools import lru_cache
from pathlib import Path

import httpx
from cryptography.fernet import Fernet, InvalidToken

from app.config import get_settings
from app.db import Artifact, now
from app.errors import ProductError

KEY = re.compile(r"^[a-f0-9]{32}$")


class PrivateStore:
    def __init__(self):
        self.settings = get_settings()
        if self.settings.artifact_backend == "local":
            self.settings.artifact_dir.mkdir(parents=True, exist_ok=True, mode=0o700)

    def _path(self, key: str) -> Path:
        if not KEY.fullmatch(key):
            raise ProductError("invalid_object", "Invalid private artifact identifier.")
        return self.settings.artifact_dir / key

    @contextmanager
    def _client(self):
        try:
            with httpx.Client(
                base_url=self.settings.supabase_url.rstrip("/"),
                timeout=120,
                headers={
                    "Authorization": f"Bearer {self.settings.supabase_service_key}",
                    "apikey": self.settings.supabase_service_key,
                },
            ) as client:
                yield client
        except httpx.HTTPError:
            raise ProductError(
                "artifact_network", "Private artifact storage is unavailable.", True
            ) from None

    def _url(self, key):
        self._path(key)  # Validate even for remote storage.
        return f"/storage/v1/object/{self.settings.supabase_bucket}/{key}"

    def ensure_private(self):
        if self.settings.artifact_backend == "local":
            return
        try:
            with self._client() as client:
                response = client.get(
                    f"/storage/v1/bucket/{self.settings.supabase_bucket}", timeout=10
                )
                if response.status_code != 200 or response.json().get("public") is not False:
                    raise ProductError(
                        "bucket_private",
                        "Configure an existing PRIVATE artifact bucket before processing.",
                    )
        except httpx.HTTPError:
            raise ProductError(
                "artifact_network", "Private artifact storage is unavailable.", True
            ) from None

    def put(self, key: str, source: Path | bytes):
        self.ensure_private()
        if self.settings.artifact_backend == "local":
            target = self._path(key)
            temporary = target.with_suffix(".partial")
            try:
                with temporary.open("wb") as output:
                    os.chmod(temporary, 0o600)
                    if isinstance(source, bytes):
                        output.write(source)
                    else:
                        with source.open("rb") as input_file:
                            while chunk := input_file.read(1024 * 1024):
                                output.write(chunk)
                    output.flush()
                    os.fsync(output.fileno())
                temporary.replace(target)
            finally:
                temporary.unlink(missing_ok=True)
            return
        try:
            with self._client() as client:
                if isinstance(source, bytes):
                    response = client.post(
                        self._url(key),
                        content=source,
                        headers={"Content-Type": "application/octet-stream", "x-upsert": "false"},
                    )
                else:
                    with source.open("rb") as data:
                        response = client.post(
                            self._url(key),
                            content=iter(lambda: data.read(1024 * 1024), b""),
                            headers={
                                "Content-Type": "application/octet-stream",
                                "Content-Length": str(source.stat().st_size),
                                "x-upsert": "false",
                            },
                        )
                if response.status_code not in (200, 201):
                    raise ProductError(
                        "artifact_upload",
                        "Private artifact upload failed. Check bucket limits.",
                        True,
                    )
        except httpx.HTTPError:
            raise ProductError(
                "artifact_network", "Private artifact storage is unavailable.", True
            ) from None

    def get(self, key: str, limit: int = 8 * 1024 * 1024) -> bytes:
        self.ensure_private()
        if self.settings.artifact_backend == "local":
            try:
                with self._path(key).open("rb") as source:
                    data = source.read(limit + 1)
            except FileNotFoundError:
                raise ProductError(
                    "artifact_expired", "This temporary upload has expired. Please submit it again."
                ) from None
        else:
            with self._client() as client:
                with client.stream("GET", self._url(key)) as response:
                    if response.status_code != 200:
                        raise ProductError(
                            "artifact_expired",
                            "This temporary upload is unavailable. Please submit it again.",
                        )
                    output = io.BytesIO()
                    for chunk in response.iter_bytes(1024 * 1024):
                        output.write(chunk)
                        if output.tell() > limit:
                            break
                    data = output.getvalue()
        if len(data) > limit:
            raise ProductError(
                "artifact_too_large", "The temporary upload exceeds the allowed size."
            )
        return data

    def delete(self, key: str):
        if self.settings.artifact_backend == "local":
            self._path(key).unlink(missing_ok=True)
            self._path(key).with_suffix(".partial").unlink(missing_ok=True)
        else:
            with self._client() as client:
                self._path(key)
                response = client.request(
                    "DELETE",
                    f"/storage/v1/object/{self.settings.supabase_bucket}",
                    json={"prefixes": [key]},
                )
                if response.status_code not in (200, 204, 404):
                    raise ProductError(
                        "artifact_delete", "Private artifact deletion will be retried.", True
                    )


@lru_cache
def store() -> PrivateStore:
    return PrivateStore()


def stage(db, data: bytes, *, session_id=None, participant_id=None) -> Artifact:
    settings = get_settings()
    artifact = Artifact(
        id=uuid.uuid4(),
        object_key=uuid.uuid4().hex,
        kind="reference",
        session_id=session_id,
        participant_id=participant_id,
        encrypted=True,
        expires_at=now() + timedelta(minutes=settings.staging_ttl_minutes),
    )
    db.add(artifact)
    db.commit()  # Register cleanup ownership before uploading; a crash cannot orphan an untracked object.
    try:
        payload = Fernet(settings.artifact_encryption_key.encode()).encrypt(data)
        store().put(artifact.object_key, payload)
        artifact.ready, artifact.byte_size = True, len(payload)
        db.commit()
        return artifact
    except Exception:
        artifact.expires_at = now()
        db.commit()
        raise


def read_reference(artifact: Artifact) -> bytes:
    if not artifact.ready or artifact.expires_at.replace(tzinfo=now().tzinfo) <= now():
        raise ProductError(
            "reference_expired", "Reference photos expired before processing. Please submit again."
        )
    try:
        return Fernet(get_settings().artifact_encryption_key.encode()).decrypt(
            store().get(artifact.object_key)
        )
    except InvalidToken:
        raise ProductError(
            "reference_key", "The reference could not be opened. Check the encryption key."
        ) from None
