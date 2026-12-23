import json
import re
import threading
from contextlib import contextmanager
from pathlib import Path

import google.auth
from google.auth.exceptions import GoogleAuthError, TransportError
from google.auth.transport.requests import AuthorizedSession
from requests import RequestException

from app.config import get_settings
from app.errors import ProductError

FIELDS = "id,name,mimeType,size,modifiedTime,version,md5Checksum,trashed,parents"
ID = re.compile(r"^[a-zA-Z0-9_-]{3,200}$")


class Drive:
    def __init__(self, credentials_file: Path | None = None):
        self.public = None
        if get_settings().drive_access_mode == "public_link" and credentials_file is None:
            from app.services.public_drive import PublicDrive

            self.public = PublicDrive()
            return
        source = credentials_file or get_settings().drive_credentials_file
        inline = get_settings().drive_credentials_json
        if (not source or not source.is_file()) and not inline:
            raise ProductError("drive_setup", "Configure a private Google Drive credentials file.")
        try:
            if source and source.is_file():
                credentials, _ = google.auth.load_credentials_from_file(
                    str(source), scopes=["https://www.googleapis.com/auth/drive.readonly"]
                )
            else:
                credentials, _ = google.auth.load_credentials_from_dict(
                    json.loads(inline), scopes=["https://www.googleapis.com/auth/drive.readonly"]
                )
        except (ValueError, GoogleAuthError, OSError):
            raise ProductError(
                "drive_credentials",
                "The private Drive credentials could not be loaded. Ask the administrator to check setup.",
            ) from None
        self.session = AuthorizedSession(credentials)
        self.lock = threading.Lock()

    @contextmanager
    def response(self, file_id: str, *, media=False, range_header=None, params=None):
        if self.public is not None:
            with self.public.response(
                file_id, media=media, range_header=range_header, params=params
            ) as response:
                yield response
            return
        if not ID.fullmatch(file_id):
            raise ProductError("invalid_drive_id", "The configured Drive identifier is invalid.")
        query = {"supportsAllDrives": "true", **(params or {})}
        if media:
            query["alt"] = "media"
        headers = {"Accept-Encoding": "identity"} if media else {}
        if range_header:
            headers["Range"] = range_header
        try:
            with self.session.get(
                f"https://www.googleapis.com/drive/v3/files/{file_id}",
                params=query,
                headers=headers,
                stream=media,
                timeout=(15, 90),
            ) as response:
                if response.status_code not in (200, 206):
                    code = (
                        "drive_unavailable" if response.status_code in (403, 404) else "drive_retry"
                    )
                    raise ProductError(
                        code,
                        "The original is unavailable from Google Drive. Contact the administrator.",
                        retryable=response.status_code in (429, 500, 502, 503, 504),
                    )
                yield response
        except GoogleAuthError as error:
            raise ProductError(
                "drive_authorization",
                "Google Drive authorization failed. Ask the administrator to check server credentials.",
                isinstance(error, TransportError),
            ) from None
        except RequestException:
            raise ProductError(
                "drive_network", "Google Drive could not be reached. Please retry.", True
            ) from None

    def stat(self, file_id: str) -> dict:
        if self.public is not None:
            return self.public.stat(file_id)
        with self.response(file_id, params={"fields": FIELDS}) as response:
            return response.json()

    def page(self, folder_id: str, page_token: str | None = None) -> dict:
        if self.public is not None:
            return self.public.page(folder_id, page_token)
        if not ID.fullmatch(folder_id):
            raise ProductError("invalid_drive_id", "The Drive folder identifier is invalid.")
        params = {
            "q": f"'{folder_id}' in parents and trashed=false",
            "pageSize": 100,
            "fields": f"nextPageToken,files({FIELDS})",
            "supportsAllDrives": "true",
            "includeItemsFromAllDrives": "true",
        }
        if page_token:
            params["pageToken"] = page_token
        try:
            response = self.session.get(
                "https://www.googleapis.com/drive/v3/files", params=params, timeout=(15, 60)
            )
            try:
                if response.status_code != 200:
                    raise ProductError(
                        "drive_list",
                        "Unable to list the source folder. Check sharing and credentials.",
                        response.status_code in (429, 500, 502, 503, 504),
                    )
                return response.json()
            finally:
                response.close()
        except GoogleAuthError as error:
            raise ProductError(
                "drive_authorization",
                "Google Drive authorization failed. Ask the administrator to check server credentials.",
                isinstance(error, TransportError),
            ) from None
        except RequestException:
            raise ProductError(
                "drive_network", "Google Drive could not be reached. Please retry.", True
            ) from None

    def download(self, file_id: str, destination: Path, check=lambda: None) -> int:
        size = 0
        limit = get_settings().max_original_bytes
        with self.response(file_id, media=True) as response, destination.open("wb") as output:
            for chunk in response.iter_content(1024 * 1024):
                check()
                size += len(chunk)
                if size > limit:
                    raise ProductError("media_too_large", "The source exceeds MAX_ORIGINAL_BYTES.")
                output.write(chunk)
        return size
