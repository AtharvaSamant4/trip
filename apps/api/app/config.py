from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", extra="ignore", hide_input_in_errors=True, env_ignore_empty=True
    )
    app_env: Literal["development", "test", "production"] = "development"
    trip_access_code: str | None = None  # Test-mode compatibility only.
    trip_access_code_hash: str = ""
    demo_mode: bool = False
    open_access: bool = True
    recognition_mode: Literal["direct", "enrolled"] = "direct"
    drive_access_mode: Literal["private", "public_link"] = "private"
    source_folder_id: str = Field(default="", pattern=r"^(?:[a-zA-Z0-9_-]{3,200})?$")
    trip_title: str = "Trip Memories"
    trip_biometric_consent_confirmed: bool = False
    database_url: str
    redis_url: str
    allowed_origins: str = "http://localhost:3000"
    cookie_secure: bool = False
    session_ttl_minutes: int = Field(default=60, ge=5, le=1440)
    artifact_backend: Literal["local", "supabase"] = "local"
    artifact_dir: Path = Path("./data/artifacts")
    work_dir: Path = Path("./data/work")
    artifact_encryption_key: str = ""
    supabase_url: str = ""
    supabase_service_key: str = ""
    supabase_bucket: str = "trip-private"
    drive_credentials_file: Path | None = None
    drive_credentials_json: str = ""
    model_manifest: Path = Path("./models/manifest.json")
    similarity_threshold: float | None = Field(default=None, ge=-1, le=1)
    identity_margin: float = Field(default=0.05, ge=0, le=1)
    video_fps: float = Field(default=2, gt=0, le=10)
    appearance_gap_seconds: float = Field(default=1.5, ge=0.1, le=30)
    min_face_pixels: int = Field(default=60, ge=20)
    min_blur_variance: float = Field(default=30, ge=0)
    max_original_bytes: int = Field(default=2_000_000_000, gt=0)
    max_export_bytes: int = Field(default=4_000_000_000, gt=0)
    max_video_seconds: int = Field(default=7200, gt=0)
    video_timeout_seconds: int = Field(default=10800, gt=0)
    lease_seconds: int = Field(default=180, ge=30)
    max_job_attempts: int = Field(default=4, ge=1, le=10)
    staging_ttl_minutes: int = Field(default=30, ge=5)
    export_ttl_minutes: int = Field(default=60, ge=5)
    max_active_searches: int = Field(default=3, ge=1, le=10)
    media_worker_concurrency: int = Field(default=1, ge=1, le=8)
    clip_padding_seconds: float = Field(default=3, ge=0, le=30)
    max_clip_seconds: int = Field(default=120, ge=1, le=600)
    privacy_contact: str = "Contact the trip administrator to withdraw consent."
    drive_sync_interval_seconds: int = Field(default=900, ge=0)
    model_backend: Literal["arcface", "sface"] = "arcface"
    model_license_accepted: bool = False
    arcface_model_url: str = ""
    arcface_model_sha256: str = ""

    @property
    def origins(self) -> list[str]:
        return [origin.strip().rstrip("/") for origin in self.allowed_origins.split(",")]

    @model_validator(mode="after")
    def production_settings(self):
        if self.demo_mode and self.app_env != "test":
            raise ValueError("Synthetic fixtures are allowed only in test mode")
        if (
            not self.demo_mode
            and not self.open_access
            and not self.trip_access_code_hash.startswith("$argon2id$")
        ):
            raise ValueError("Set TRIP_ACCESS_CODE_HASH using the private CLI hash-code command")
        if not self.demo_mode and not self.artifact_encryption_key:
            raise ValueError(
                "Set ARTIFACT_ENCRYPTION_KEY using the private CLI generate-key command"
            )
        if not self.demo_mode:
            from cryptography.fernet import Fernet

            try:
                Fernet(self.artifact_encryption_key.encode())
            except (ValueError, TypeError):
                raise ValueError("ARTIFACT_ENCRYPTION_KEY must be a valid Fernet key") from None
        if self.app_env == "production":
            if not self.cookie_secure or any(not o.startswith("https://") for o in self.origins):
                raise ValueError("Production requires secure cookies and HTTPS origins")
            if self.demo_mode or self.trip_access_code:
                raise ValueError("Production accepts only a hashed access code and real processing")
            if not self.database_url.startswith("postgresql+psycopg://"):
                raise ValueError("Production requires PostgreSQL")
        if self.artifact_backend == "supabase" and not (
            self.supabase_url.startswith("https://") and self.supabase_service_key
        ):
            raise ValueError(
                "Supabase artifact storage requires its HTTPS URL and server service key"
            )
        if any(o == "*" or not o for o in self.origins):
            raise ValueError("Use explicit allowed origins")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
