"""Opt-in access to originals the operator has already shared publicly on Drive.

This uses Google's public embedded folder view, not the authenticated Drive API.
Source versions are limited to HTTP Last-Modified and length in this mode.
"""

import hashlib
import json
import mimetypes
import re
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC
from email.message import Message
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from urllib.parse import urlparse

import requests

from app.errors import ProductError
from app.services.media_types import media_mime

FOLDER_MIME = "application/vnd.google-apps.folder"
DOWNLOAD = "https://drive.usercontent.google.com/download"
IDENTIFIER = re.compile(r"^[a-zA-Z0-9_-]{3,200}$")


class PublicPage(HTMLParser):
    def __init__(self):
        super().__init__()
        self.entries = []
        self.title = ""
        self.container = False
        self.in_title = False
        self.link = None
        self.form = False
        self.confirmation = {}

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if "flip-entries" in attrs.get("class", "").split():
            self.container = True
        if tag == "title":
            self.in_title = True
        if tag == "a":
            parsed = urlparse(attrs.get("href", ""))
            if parsed.scheme == "https" and parsed.hostname == "drive.google.com":
                match = re.fullmatch(
                    r"/(?:drive/(?:u/\d+/)?folders|file/d)/([\w-]+)(?:/view)?/?", parsed.path
                )
                if match:
                    identity = match[1]
                    if IDENTIFIER.fullmatch(identity):
                        self.link = {
                            "id": identity,
                            "name": "",
                            "mimeType": FOLDER_MIME
                            if "/folders/" in parsed.path
                            else "application/octet-stream",
                        }
        if tag == "form":
            self.form = (
                attrs.get("id") == "download-form"
                and attrs.get("action", "").split("?", 1)[0] == DOWNLOAD
            )
        if (
            tag == "input"
            and self.form
            and attrs.get("name") in {"id", "export", "confirm", "uuid", "at"}
        ):
            self.confirmation[attrs["name"]] = attrs.get("value", "")

    def handle_data(self, value):
        if self.in_title:
            self.title += value
        if self.link is not None:
            self.link["name"] += value

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False
        if tag == "form":
            self.form = False
        if tag == "a" and self.link is not None:
            self.link["name"] = self.link["name"].strip()
            self.entries.append(self.link)
            self.link = None


def failure(retryable=False):
    return ProductError(
        "public_drive_unavailable",
        "The public Drive original or folder is unavailable. Check link sharing, download permission and Google quota.",
        retryable,
    )


def bounded_html(response):
    content = bytearray()
    for chunk in response.iter_content(65536):
        content.extend(chunk)
        if len(content) > 16 * 1024 * 1024:
            raise ProductError(
                "public_drive_page_large",
                "The public folder page exceeds the supported size. Use authenticated Drive access.",
            )
    page = PublicPage()
    page.feed(content.decode("utf-8", errors="replace"))
    return page


class PublicDrive:
    def folder(self, folder_id):
        if not IDENTIFIER.fullmatch(folder_id):
            raise ProductError("invalid_drive_id", "The Drive folder identifier is invalid.")
        try:
            with requests.get(
                "https://drive.google.com/embeddedfolderview",
                params={"id": folder_id},
                stream=True,
                timeout=(15, 60),
            ) as response:
                if response.status_code != 200:
                    raise failure(response.status_code in (429, 500, 502, 503, 504))
                page = bounded_html(response)
        except requests.RequestException:
            raise failure(True) from None
        # Never interpret an access page or changed markup as an empty trip.
        if not page.container or not page.title.strip():
            raise failure()
        entries = {row["id"]: row for row in page.entries if row["id"] != folder_id}
        return page.title.strip(), list(entries.values())

    @contextmanager
    def response(self, file_id, *, media=False, range_header=None, params=None):
        if not IDENTIFIER.fullmatch(file_id):
            raise ProductError("invalid_drive_id", "The Drive identifier is invalid.")
        if not media:
            raise ProductError("public_drive_metadata", "Use public Drive metadata lookup.")
        query = {"id": file_id, "export": "download"}
        headers = {"Accept-Encoding": "identity"}
        if range_header:
            headers["Range"] = range_header
        try:
            # Fresh anonymous sessions only. Never import the operator's browser cookies.
            with requests.Session() as session:
                for _ in range(3):
                    response = session.get(
                        DOWNLOAD, params=query, headers=headers, stream=True, timeout=(15, 90)
                    )
                    if response.status_code not in (200, 206):
                        status = response.status_code
                        response.close()
                        raise failure(status in (429, 500, 502, 503, 504))
                    if "text/html" not in response.headers.get("Content-Type", "").lower():
                        try:
                            yield response
                        finally:
                            response.close()
                        return
                    try:
                        page = bounded_html(response)
                    finally:
                        response.close()
                    if page.confirmation.get("id") != file_id or not page.confirmation.get(
                        "confirm"
                    ):
                        raise failure()
                    query.update(page.confirmation)
                raise failure()
        except requests.RequestException:
            raise failure(True) from None

    def stat(self, file_id):
        try:
            with self.response(file_id, media=True, range_header="bytes=0-0") as response:
                headers = response.headers
                match = re.fullmatch(r"bytes 0-0/(\d+)", headers.get("Content-Range", ""))
                size = int(match[1] if match else headers.get("Content-Length", "0"))
                modified = (
                    parsedate_to_datetime(headers.get("Last-Modified", ""))
                    .astimezone(UTC)
                    .isoformat()
                    .replace("+00:00", "Z")
                )
                message = Message()
                message["Content-Disposition"] = headers.get("Content-Disposition", "")
                name = message.get_filename()
                if not name or size <= 0:
                    raise ValueError()
                mime = (
                    mimetypes.guess_type(name)[0]
                    or headers.get("Content-Type", "application/octet-stream").split(";", 1)[0]
                )
                validator = headers.get("ETag") or f"{modified}:{size}"
                return {
                    "id": file_id,
                    "name": name,
                    "mimeType": media_mime(name, mime),
                    "size": str(size),
                    "modifiedTime": modified,
                    "version": f"public:{validator}",
                }
        except ProductError as error:
            # A folder cannot be downloaded as a file; initialization needs its metadata.
            if error.retryable:
                raise
            title, _ = self.folder(file_id)
            return {"id": file_id, "name": title, "mimeType": FOLDER_MIME}
        except (ValueError, TypeError, OverflowError):
            raise ProductError(
                "public_drive_validator",
                "The public original lacks reliable size/modification metadata. Use authenticated Drive access.",
            ) from None

    def page(self, folder_id, page_token=None):
        _, entries = self.folder(folder_id)
        fingerprint = hashlib.sha256(json.dumps(entries, sort_keys=True).encode()).hexdigest()
        offset = 0
        if page_token:
            try:
                raw, expected = page_token.split(":", 1)
                offset = int(raw)
                if offset <= 0 or expected != fingerprint:
                    raise ValueError()
            except (ValueError, AttributeError):
                raise ProductError(
                    "public_drive_changed",
                    "The public folder changed during import. Start a new synchronization.",
                ) from None
        selected = entries[offset : offset + 50]

        def metadata(row):
            if row["mimeType"] == FOLDER_MIME:
                return row
            for attempt in range(3):
                try:
                    value = self.stat(row["id"])
                    value["parents"] = [folder_id]
                    return value
                except ProductError as error:
                    if not error.retryable or attempt == 2:
                        raise
                    # A transient file request should not consume an entire
                    # multi-thousand-file scan's durable retry budget.
                    time.sleep(2**attempt)

        with ThreadPoolExecutor(max_workers=3) as executor:
            files = list(executor.map(metadata, selected))
        result = {"files": files}
        if offset + len(selected) < len(entries):
            result["nextPageToken"] = f"{offset + len(selected)}:{fingerprint}"
        return result
