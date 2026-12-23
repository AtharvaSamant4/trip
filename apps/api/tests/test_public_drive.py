from contextlib import contextmanager

import pytest

from app.errors import ProductError
from app.services.public_drive import DOWNLOAD, FOLDER_MIME, PublicDrive, PublicPage


def test_public_folder_parser_and_pagination_do_not_truncate_after_fifty(monkeypatch):
    page = PublicPage()
    page.feed(
        '<title>Our &amp; trip</title><div class="flip-entries">'
        + "".join(
            f'<a href="https://drive.google.com/file/d/photo-{i}/view">Photo {i}.jpg</a>'
            for i in range(121)
        )
        + '<a href="https://drive.google.com/drive/folders/nested-folder">Nested</a><a href="https://evil.example/file/d/not-allowed/view">Ignore</a></div>'
    )
    assert page.container and page.title == "Our & trip"
    assert len(page.entries) == 122
    drive = PublicDrive()
    monkeypatch.setattr(drive, "folder", lambda _: (page.title, page.entries))
    monkeypatch.setattr(
        drive,
        "stat",
        lambda identity: {"id": identity, "name": identity + ".jpg", "mimeType": "image/jpeg"},
    )
    found = []
    token = None
    for _ in range(3):
        result = drive.page("source-folder", token)
        found.extend(result["files"])
        token = result.get("nextPageToken")
    assert len(found) == 122 and token is None
    assert found[-1]["mimeType"] == FOLDER_MIME
    monkeypatch.setattr(drive, "folder", lambda _: (page.title, page.entries[:-1]))
    with pytest.raises(ProductError, match="folder changed"):
        drive.page("source-folder", "50:" + "0" * 64)


class Response:
    def __init__(self, content=b"", status=200, headers=None):
        self.content, self.status_code, self.headers = content, status, headers or {}
        self.closed = False

    def iter_content(self, _):
        yield self.content

    def close(self):
        self.closed = True

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


def test_public_large_file_confirmation_keeps_ranges_and_original_identity(monkeypatch):
    import app.services.public_drive as public

    confirmation = Response(
        (
            f'<form id="download-form" action="{DOWNLOAD}"><input name="id" value="test-photo"><input name="confirm" value="yes"></form>'
        ).encode(),
        headers={"Content-Type": "text/html"},
    )
    original = Response(b"original bytes", status=206, headers={"Content-Type": "image/jpeg"})
    responses = iter([confirmation, original])
    calls = []

    class Session:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def get(self, url, **kwargs):
            calls.append((url, dict(kwargs["params"]), kwargs["headers"]))
            return next(responses)

    monkeypatch.setattr(public.requests, "Session", Session)
    with PublicDrive().response("test-photo", media=True, range_header="bytes=12-25") as result:
        assert result is original
        assert b"".join(result.iter_content(1024)) == b"original bytes"
    assert confirmation.closed and original.closed
    assert len(calls) == 2 and all(
        call[0] == DOWNLOAD and call[1]["id"] == "test-photo" and call[2]["Range"] == "bytes=12-25"
        for call in calls
    )


def test_public_metadata_fences_changes_and_rejects_missing_modification_time(monkeypatch):
    drive = PublicDrive()
    headers = {
        "Content-Disposition": "attachment; filename*=UTF-8''reference.heic",
        "Content-Range": "bytes 0-0/1200",
        "Last-Modified": "Tue, 15 Dec 2026 06:47:25 GMT",
    }

    @contextmanager
    def response(*_, **__):
        yield Response(b"x", status=206, headers=headers)

    monkeypatch.setattr(drive, "response", response)
    first = drive.stat("test-photo")
    assert first["mimeType"].startswith("image/") and first["size"] == "1200"
    headers["Content-Disposition"] = 'attachment; filename="photo.DNG"'
    assert drive.stat("test-photo")["mimeType"] == "image/x-adobe-dng"
    headers["Content-Range"] = "bytes 0-0/1201"
    assert drive.stat("test-photo")["version"] != first["version"]
    headers.pop("Last-Modified")
    with pytest.raises(ProductError, match="modification metadata"):
        drive.stat("test-photo")


def test_public_access_or_changed_markup_is_never_an_empty_folder(monkeypatch):
    import app.services.public_drive as public

    monkeypatch.setattr(
        public.requests, "get", lambda *_, **__: Response(b"<title>Sign in</title>")
    )
    with pytest.raises(ProductError):
        PublicDrive().folder("test-folder")
    page = PublicPage()
    page.feed(
        '<form id="download-form" action="https://evil.example/download"><input name="id" value="test-photo"><input name="confirm" value="yes"></form>'
    )
    assert not page.confirmation


def test_public_page_retries_transient_metadata_and_never_skips_a_failed_file(monkeypatch):
    drive, calls = PublicDrive(), []
    monkeypatch.setattr(
        drive,
        "folder",
        lambda _: (
            "Trip",
            [{"id": "photo", "name": "a.jpg", "mimeType": "application/octet-stream"}],
        ),
    )
    monkeypatch.setattr("app.services.public_drive.time.sleep", lambda _: None)

    def stat(identity):
        calls.append(identity)
        if len(calls) < 3:
            raise ProductError("public_drive_unavailable", "Transient", True)
        return {"id": identity, "mimeType": "image/jpeg"}

    monkeypatch.setattr(drive, "stat", stat)
    assert len(drive.page("root")["files"]) == 1 and len(calls) == 3
    calls.clear()
    monkeypatch.setattr(
        drive,
        "stat",
        lambda _: (_ for _ in ()).throw(
            ProductError("public_drive_unavailable", "Unavailable", False)
        ),
    )
    with pytest.raises(ProductError):
        drive.page("root")
