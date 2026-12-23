import pytest
from pydantic import ValidationError

from app.config import Settings
from app.services.recognition import MockPhotoRecognitionService


def test_mock_is_explicit_and_reference_independent():
    service = MockPhotoRecognitionService()
    assert service.find_matches([]) == []
    assert service.find_matches([b"first reference"]) == service.find_matches([b"another"])
    assert all(item.filename.endswith(".svg") for item in service.find_matches([b"ref"]))


def test_production_rejects_insecure_defaults():
    with pytest.raises(ValidationError):
        Settings(
            app_env="production",
            trip_access_code="local-trip-demo-2026",
            database_url="sqlite://",
            redis_url="redis://localhost",
        )
