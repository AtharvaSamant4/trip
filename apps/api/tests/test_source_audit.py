from types import SimpleNamespace

from app.errors import ProductError
from app.source_audit import FOLDER, audit_source


def test_independent_coverage_audit_recurses_deduplicates_and_reports_missing_raw():
    entries = {
        "root": [{"id": "nested", "name": "Nested", "mimeType": FOLDER}],
        "nested": [
            {"id": "root", "name": "Cycle", "mimeType": FOLDER},
            {"id": "raw", "name": "photo.dng", "mimeType": "application/octet-stream"},
            {"id": "video", "name": "clip.mov", "mimeType": "video/quicktime"},
        ],
    }
    public = SimpleNamespace(folder=lambda identity: (identity, entries[identity]))
    report = audit_source(SimpleNamespace(public=public), "root", {"video"})
    assert report["folders_scanned"] == 2 and report["source_media"] == 2
    assert report["missing_from_inventory"] == 1 and not report["complete"]
    assert audit_source(SimpleNamespace(public=public), "root", {"video", "raw"})["complete"]


def test_authenticated_audit_reads_every_page_and_never_calls_failed_folder_complete():
    calls = []

    def page(identity, token):
        calls.append((identity, token))
        if identity == "blocked":
            raise ProductError("drive_list", "Provider details stay private.")
        if token:
            return {"files": [{"id": "blocked", "name": "Blocked", "mimeType": FOLDER}]}
        return {
            "files": [{"id": "photo", "name": "a.jpg", "mimeType": "image/jpeg"}],
            "nextPageToken": "next",
        }

    report = audit_source(SimpleNamespace(public=None, page=page), "root", {"photo"})
    assert calls == [("root", None), ("root", "next"), ("blocked", None)]
    assert not report["complete"] and report["errors"] == {"drive_list": 1}
