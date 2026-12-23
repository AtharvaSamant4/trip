"""These tests are skipped unless real external credentials and dedicated test resources are supplied."""

import os
from pathlib import Path

import pytest

pytestmark = pytest.mark.external


@pytest.mark.skipif(
    not os.environ.get("LIVE_DRIVE_CREDENTIALS_FILE")
    or not os.environ.get("LIVE_DRIVE_TEST_FOLDER_ID")
    or not os.environ.get("LIVE_DRIVE_TEST_FILE_ID"),
    reason="Configure a dedicated Drive test folder, fixture file ID, and read-only service-account credentials.",
)
def test_live_drive_list_metadata_and_range(monkeypatch):
    from app.services.drive import Drive

    drive = Drive(Path(os.environ["LIVE_DRIVE_CREDENTIALS_FILE"]))
    root = os.environ["LIVE_DRIVE_TEST_FOLDER_ID"]
    file_id = os.environ["LIVE_DRIVE_TEST_FILE_ID"]
    folder = drive.stat(root)
    assert folder["mimeType"] == "application/vnd.google-apps.folder"
    assert "files" in drive.page(root)
    metadata = drive.stat(file_id)
    assert metadata["name"].startswith("trip-test-")
    assert root in metadata.get("parents", [])
    with drive.response(file_id, media=True, range_header="bytes=0-1023") as response:
        assert response.status_code == 206
        assert response.headers["Content-Range"].startswith("bytes 0-")
        assert len(b"".join(response.iter_content(1024))) <= 1024


@pytest.mark.skipif(
    not os.environ.get("LIVE_SUPABASE_URL") or not os.environ.get("LIVE_SUPABASE_SERVICE_KEY"),
    reason="Configure a dedicated private Supabase test bucket and server credentials.",
)
def test_live_private_supabase_put_get_delete(monkeypatch, tmp_path):
    import uuid

    from app.config import get_settings
    from app.services.storage import PrivateStore

    monkeypatch.setenv("ARTIFACT_BACKEND", "supabase")
    monkeypatch.setenv("SUPABASE_URL", os.environ["LIVE_SUPABASE_URL"])
    monkeypatch.setenv("SUPABASE_SERVICE_KEY", os.environ["LIVE_SUPABASE_SERVICE_KEY"])
    monkeypatch.setenv(
        "SUPABASE_BUCKET", os.environ.get("LIVE_SUPABASE_TEST_BUCKET", "trip-integration-private")
    )
    get_settings.cache_clear()
    private = PrivateStore()
    key = uuid.uuid4().hex
    try:
        private.ensure_private()
        private.put(key, b"synthetic integration fixture, no biometric data")
        assert private.get(key) == b"synthetic integration fixture, no biometric data"
    finally:
        private.delete(key)
        get_settings.cache_clear()
