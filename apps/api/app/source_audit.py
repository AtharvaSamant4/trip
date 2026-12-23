"""Read-only recursive coverage audit, without downloading original media."""

import mimetypes
from collections import Counter, deque

from app.services.media_types import media_mime

FOLDER = "application/vnd.google-apps.folder"


def audit_source(drive, root: str, known: set[str]) -> dict:
    folders, visited, files, other, errors = deque([root]), {root}, set(), Counter(), Counter()
    scanned = 0
    while folders:
        identity = folders.popleft()
        try:
            if drive.public is not None:
                _, entries = drive.public.folder(identity)
            else:
                entries, token = [], None
                while True:
                    page = drive.page(identity, token)
                    entries.extend(page.get("files", []))
                    token = page.get("nextPageToken")
                    if not token:
                        break
            scanned += 1
            for row in entries:
                mime = row["mimeType"]
                if mime == FOLDER:
                    if row["id"] not in visited:
                        visited.add(row["id"])
                        folders.append(row["id"])
                    continue
                if mime == "application/octet-stream":
                    mime = mimetypes.guess_type(row["name"])[0] or mime
                mime = media_mime(row["name"], mime)
                if mime.startswith(("image/", "video/")):
                    files.add(row["id"])
                else:
                    other[mime] += 1
        except Exception as error:
            # No URLs, file names, provider bodies, keys or portraits in output.
            errors[getattr(error, "code", type(error).__name__)] += 1
    return {
        "folders_discovered": len(visited),
        "folders_scanned": scanned,
        "source_media": len(files),
        "missing_from_inventory": len(files - known),
        "inventory_not_listed": len(known - files),
        "other_file_types": dict(other),
        "errors": dict(errors),
        "complete": not errors and files == known,
    }
