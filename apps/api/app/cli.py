"""Private administrator CLI. There is deliberately no HTTP admin endpoint."""

import getpass
import json
import os
import uuid
from pathlib import Path

import psycopg
import typer
from argon2 import PasswordHasher
from cryptography.fernet import Fernet
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

from app.config import get_settings
from app.db import AuditEvent, ConsentRecord, Job, Media, Participant, Trip, get_db, now
from app.errors import ProductError

cli = typer.Typer(pretty_exceptions_enable=False, no_args_is_help=True)


@cli.command()
def hash_code():
    """Print an Argon2id hash; the plaintext is read privately and never logged."""
    value = getpass.getpass("Trip access code (12+ characters): ")
    if len(value) < 12 or value != getpass.getpass("Repeat access code: "):
        raise typer.BadParameter("Use matching codes with at least twelve characters.")
    typer.echo(PasswordHasher().hash(value))


@cli.command()
def generate_key():
    """Print a new staging-encryption key. Save it only in your server secret manager."""
    typer.echo(Fernet.generate_key().decode())


@cli.command()
def migrate(directory: Path = Path("../../database/migrations")):
    """Apply forward SQL migrations using a separate owner/migration connection."""
    import psycopg

    url = os.environ.get("MIGRATION_DATABASE_URL")
    if not url and not (os.environ.get("PGHOST") and os.environ.get("PGPASSWORD")):
        raise typer.BadParameter(
            "Set MIGRATION_DATABASE_URL to the owner's postgresql:// connection string."
        )
    with psycopg.connect(url or "", autocommit=True) as connection:
        connection.execute("SET search_path TO public,extensions")
        connection.execute("SELECT pg_advisory_lock(807261)")
        try:
            exists = connection.execute(
                "SELECT to_regclass('public.schema_migrations')"
            ).fetchone()[0]
            applied = (
                {row[0] for row in connection.execute("SELECT version FROM schema_migrations")}
                if exists
                else set()
            )
            files = sorted(directory.glob("*.sql"))
            if not files:
                raise typer.BadParameter(
                    "No SQL migrations found. Pass --directory with the repository migration path."
                )
            for path in files:
                if path.stem not in applied:
                    connection.execute(path.read_text(), prepare=False)
                    typer.echo(f"Applied {path.stem}")
        finally:
            connection.execute("SELECT pg_advisory_unlock(807261)")


@cli.command()
def create_db_login(name: str = "trip_backend"):
    """Create an INHERIT login in the restricted trip_app role. Password is not printed."""
    import psycopg
    from psycopg import sql

    url = os.environ.get("MIGRATION_DATABASE_URL")
    if not url:
        raise typer.BadParameter("Set MIGRATION_DATABASE_URL to the owner connection.")
    password = getpass.getpass("New backend database password (20+ characters): ")
    if len(password) < 20:
        raise typer.BadParameter("Use a random database password of at least twenty characters.")
    with psycopg.connect(url) as connection:
        connection.execute(
            sql.SQL(
                "CREATE ROLE {} LOGIN INHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS PASSWORD {} IN ROLE trip_app"
            ).format(sql.Identifier(name), sql.Literal(password))
        )
    typer.echo("Created restricted server login. Set DATABASE_URL with this login and TLS.")


@cli.command()
def local_bootstrap():
    """Compose-only migration service. Owner credentials are never passed to API/worker containers."""
    import psycopg
    from psycopg import sql

    migrate(Path(os.environ.get("MIGRATION_DIRECTORY", "/app/database/migrations")))
    password = os.environ.get("APP_DATABASE_PASSWORD", "")
    if len(password) < 20:
        raise typer.BadParameter(
            "Generate APP_DATABASE_PASSWORD with scripts/configure_local.py first."
        )
    with psycopg.connect(os.environ.get("MIGRATION_DATABASE_URL", "")) as connection:
        if not connection.execute("SELECT 1 FROM pg_roles WHERE rolname='trip_backend'").fetchone():
            connection.execute(
                sql.SQL(
                    "CREATE ROLE trip_backend LOGIN INHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS PASSWORD {} IN ROLE trip_app"
                ).format(sql.Literal(password))
            )
        else:
            connection.execute(
                sql.SQL("ALTER ROLE trip_backend PASSWORD {}").format(sql.Literal(password))
            )
    typer.echo("Database migrated; restricted local backend login configured.")


@cli.command()
def clear_sessions():
    """Invalidate all visitor access immediately, for code rotation or recovery."""
    from app.privacy import invalidate_sessions

    with get_db() as db:
        db.scalar(select(Trip).where(Trip.id.is_(True)).with_for_update())
        invalidate_sessions(db)
        db.add(AuditEvent(action="all_sessions_invalidated"))
        db.commit()
    typer.echo("All visitor sessions and export access were invalidated.")


@cli.command()
def models(
    directory: Path = Path("./models"), backend: str = "arcface", accept_license: bool = False
):
    """Explicitly install models after reviewing MODEL_LICENSES.md; no weights are redistributed."""
    from app.model_setup import install

    if backend not in {"arcface", "sface"}:
        raise typer.BadParameter("Choose arcface or sface.")
    path = install(
        directory,
        backend,
        accept_license,
        os.environ.get("ARCFACE_MODEL_URL", ""),
        os.environ.get("ARCFACE_MODEL_SHA256", ""),
    )
    typer.echo(f"Installed verified local models. Set MODEL_MANIFEST={path}")


@cli.command()
def prepare_models():
    """Container startup: download only after explicit MODEL_LICENSE_ACCEPTED=true."""
    from app.model_setup import install
    from app.services.faces import manifest

    settings = get_settings()
    try:
        data, _ = manifest(settings.model_manifest, verify=True)
        if data["backend"] != settings.model_backend:
            raise ProductError(
                "model_backend",
                "The installed manifest uses a different backend. Install the selected licensed model explicitly, then re-enroll and rebuild.",
            )
        return
    except ProductError:
        if settings.model_manifest.exists():
            raise  # Never replace corrupt or mismatched weights silently.
    install(
        settings.model_manifest.parent,
        settings.model_backend,
        settings.model_license_accepted,
        settings.arcface_model_url,
        settings.arcface_model_sha256,
    )


@cli.command()
def init(title: str = "Trip Memories", folder_id: str = ""):
    """Initialize the singleton trip and exactly eight empty consent/enrollment slots."""
    with get_db() as db:
        trip = db.scalar(select(Trip).where(Trip.id.is_(True)).with_for_update())
        if not trip:
            trip = Trip(id=True)
            db.add(trip)
        trip.name = title
        if folder_id:
            from app.services.drive import ID, Drive

            if not ID.fullmatch(folder_id):
                raise typer.BadParameter("Use the folder ID, not a Drive URL.")
            metadata = Drive().stat(folder_id)
            if metadata["mimeType"] != "application/vnd.google-apps.folder":
                raise typer.BadParameter(
                    "The source must be a Drive folder shared with the service account."
                )
            if trip.drive_folder_id and trip.drive_folder_id != folder_id:
                from app.privacy import invalidate_media, invalidate_sessions

                trip.consent_epoch += 1
                trip.album_consented_at = None
                trip.album_revoked_at = now()
                trip.album_consent_version = None
                invalidate_sessions(db)
                for media in db.scalars(select(Media).where(Media.deleted_at.is_(None))):
                    media.deleted_at = now()
                    invalidate_media(db, media.id)
            trip.drive_folder_id = folder_id
        for slot in range(1, 9):
            if not db.scalar(select(Participant.id).where(Participant.slot == slot)):
                db.add(Participant(slot=slot, display_name=f"Participant {slot}"))
        db.add(AuditEvent(action="trip_initialized"))
        db.commit()
    typer.echo("Trip initialized. Eight slots are available; no consent is implied.")


@cli.command()
def enroll(
    slot: int,
    name: str,
    references: list[Path],
    notice_version: str = typer.Option(..., "--notice-version"),
    consent_received: bool = False,
):
    """Record personally verified consent and queue 3–5 reference selfies for enrollment."""
    from app.services.faces import pipeline_version
    from app.services.images import decode_image

    if not consent_received or not notice_version.strip():
        raise typer.BadParameter(
            "Obtain informed consent using PRIVACY.md, then pass --consent-received and --notice-version."
        )
    if slot not in range(1, 9) or not 3 <= len(references) <= 5:
        raise typer.BadParameter("Use participant slot 1–8 and three to five reference paths.")
    pipeline_version()
    images = []
    for path in references:
        if not path.is_file() or path.stat().st_size > 4 * 1024 * 1024:
            raise typer.BadParameter("Each reference must be a readable image at most 4 MiB.")
        data = path.read_bytes()
        decode_image(data, reference=True)
        images.append(data)
    submit_enrollment(slot, name, images, notice_version, consent_received)


def submit_enrollment(slot, name, images, notice_version, consent_received):
    from app.jobs import enqueue
    from app.services.images import decode_image
    from app.services.storage import stage

    if (
        not consent_received
        or not notice_version.strip()
        or slot not in range(1, 9)
        or not 3 <= len(images) <= 5
    ):
        raise typer.BadParameter(
            "Explicit consent, notice version, slot 1–8 and 3–5 references are required."
        )
    for data in images:
        decode_image(data, reference=True)
    with get_db() as db:
        db.scalar(select(Trip).where(Trip.id.is_(True)).with_for_update())
        participant = db.scalar(
            select(Participant).where(Participant.slot == slot).with_for_update()
        )
        if not participant:
            raise typer.BadParameter("Initialize the trip first.")
        if participant.enrollment_status == "ready":
            # Re-enrollment first removes old vectors; it never changes consented identity in place.
            from app.privacy import withdraw

            withdraw(db, slot)
            db.scalar(select(Trip).where(Trip.id.is_(True)).with_for_update())
            db.refresh(participant, with_for_update=True)
        reservation = uuid.uuid4()
        participant.enrollment_job_id = reservation
        participant.display_name, participant.consent_version = name[:100], notice_version[:100]
        participant.consented_at, participant.revoked_at = now(), None
        participant.enrollment_status, participant.updated_at = "pending", now()
        db.add(
            ConsentRecord(
                participant_id=participant.id, action="granted", notice_version=notice_version
            )
        )
        db.commit()
        artifacts = [stage(db, data, participant_id=participant.id) for data in images]
        db.scalar(select(Trip).where(Trip.id.is_(True)).with_for_update())
        current = db.scalar(
            select(Participant)
            .where(Participant.id == participant.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if (
            not current
            or current.revoked_at is not None
            or current.enrollment_job_id != reservation
        ):
            from app.processing import retire_references

            retire_references(db, {"references": [str(row.id) for row in artifacts]})
            db.commit()
            raise ProductError(
                "consent_withdrawn",
                "Enrollment consent was withdrawn or replaced during upload. Obtain fresh consent before resubmitting.",
            )
        job = enqueue(
            db,
            "enroll",
            f"enroll:{participant.id}:{uuid.uuid4()}",
            {
                "participant_id": str(participant.id),
                "references": [str(row.id) for row in artifacts],
            },
        )
        participant.enrollment_job_id = job.id
        db.commit()
        typer.echo(
            f"Enrollment job {job.id}. Inspect status; processing requires a worker and scheduler."
        )


@cli.command()
def enroll_stdin(
    slot: int,
    name: str,
    notice_version: str = typer.Option(..., "--notice-version"),
    consent_received: bool = False,
):
    """Read a bounded ZIP of 3–5 references from stdin; never extract filenames or retain raw files."""
    import io
    import sys
    import zipfile

    from app.services.faces import pipeline_version

    pipeline_version()
    raw = sys.stdin.buffer.read(22 * 1024 * 1024 + 1)
    if len(raw) > 22 * 1024 * 1024:
        raise typer.BadParameter("Reference archive exceeds 22 MiB.")
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            files = [item for item in archive.infolist() if not item.is_dir()]
            if not 3 <= len(files) <= 5 or any(item.file_size > 4 * 1024 * 1024 for item in files):
                raise typer.BadParameter("Include 3–5 reference photos, each at most 4 MiB.")
            images = []
            for item in files:
                with archive.open(item) as source:
                    data = source.read(4 * 1024 * 1024 + 1)
                if len(data) > 4 * 1024 * 1024:
                    raise typer.BadParameter("A reference exceeds 4 MiB.")
                images.append(data)
    except zipfile.BadZipFile:
        raise typer.BadParameter("Invalid reference ZIP.") from None
    submit_enrollment(slot, name, images, notice_version, consent_received)


@cli.command()
def sync():
    """Queue a recursive, checkpointed Drive resynchronization."""
    from app.jobs import enqueue

    with get_db() as db:
        job = enqueue(db, "sync", f"manual-sync:{uuid.uuid4()}", {})
        db.commit()
        typer.echo(str(job.id))


@cli.command()
def audit_source():
    """Compare every accessible nested source folder with the inventory, read-only."""
    from app.services.drive import Drive
    from app.source_audit import audit_source as audit

    with get_db() as db:
        trip = db.get(Trip, True)
        if not trip or not trip.drive_folder_id:
            raise typer.BadParameter("Configure the source folder first.")
        root = trip.drive_folder_id
        known = set(db.scalars(select(Media.drive_file_id).where(Media.deleted_at.is_(None))))
    report = audit(Drive(), root, known)
    typer.echo(json.dumps(report, indent=2))
    if not report["complete"]:
        raise typer.Exit(1)


@cli.command()
def index(kind: str = "all", rebuild: bool = False):
    """Queue photo/video indexing; --rebuild creates a new epoch and invalidates old searches."""
    from app.privacy import invalidate_sessions, schedule_indexes
    from app.services.faces import pipeline_version

    if kind not in {"all", "photo", "video"}:
        raise typer.BadParameter("Choose all, photo, or video.")
    if rebuild and kind != "all":
        raise typer.BadParameter("A rebuild changes the whole trip index epoch; use --kind all.")
    with get_db() as db:
        trip = db.scalar(select(Trip).where(Trip.id.is_(True)).with_for_update())
        if not trip:
            raise typer.BadParameter("Initialize the trip first.")
        if rebuild:
            trip.consent_epoch += 1
            invalidate_sessions(db)
        count = schedule_indexes(
            db, pipeline_version(), ("photo", "video") if kind == "all" else (kind,)
        )
        db.commit()
        typer.echo(f"Queued {count} media assets.")


@cli.command()
def withdraw_album():
    """Withdraw album processing consent and erase its entire unnamed biometric index."""
    from app.privacy import withdraw_album as erase

    with get_db() as db:
        erase(db)
    typer.echo("Album face processing withdrawn. Biometric index erased and sessions invalidated.")


@cli.command()
def revoke(slot: int, delete_participant: bool = False):
    """Personally verify the withdrawal request, then erase associated biometrics and invalidate exports."""
    from app.privacy import withdraw

    with get_db() as db:
        withdraw(db, slot, delete_participant)
    typer.echo(
        "Consent revoked. Biometric rows removed; private artifact deletion is queued immediately."
    )


@cli.command()
def retry(job_id: uuid.UUID):
    """Retry a terminal job; expired references require fresh enrollment/search instead."""
    with get_db() as db:
        job = db.get(Job, job_id)
        if not job or job.status != "failed":
            raise typer.BadParameter("Choose an existing failed job.")
        if job.last_error_code in {"superseded_index", "session_invalidated"}:
            raise typer.BadParameter(
                "This job was superseded or its session ended. Start a fresh search or rebuild instead."
            )
        if job.kind in {"enroll", "search"}:
            raise typer.BadParameter(
                "Submit fresh references. Failed biometric uploads are deleted, not reused."
            )
        if job.kind == "sync":
            job.payload = {key: value for key, value in job.payload.items() if key != "scan"}
        job.status, job.attempts, job.available_at = "pending", 0, now()
        job.dispatched_at, job.lease_token, job.lease_until = None, None, None
        job.last_error_code, job.error_message = None, None
        db.commit()
    typer.echo("Job queued for reconciliation.")


@cli.command()
def status():
    """Inspect consent/enrollment and processing status without exposing biometric vectors."""
    with get_db() as db:
        participants = [
            {
                "slot": p.slot,
                "name": p.display_name,
                "status": p.enrollment_status,
                "consented": bool(p.consented_at and not p.revoked_at),
            }
            for p in db.scalars(select(Participant).order_by(Participant.slot))
        ]
        jobs = [
            {
                "id": str(j.id),
                "kind": j.kind,
                "status": j.status,
                "completed": j.progress,
                "total": j.total,
                "attempts": j.attempts,
                "error_code": j.last_error_code,
            }
            for j in db.scalars(select(Job).order_by(Job.created_at.desc()).limit(50))
        ]
        media = dict(db.execute(select(Media.status, func.count()).group_by(Media.status)).all())
        typer.echo(
            json.dumps({"participants": participants, "media": media, "jobs": jobs}, indent=2)
        )


@cli.command()
def storage_init():
    """Create/verify a PRIVATE Supabase bucket. Never create a public bucket."""
    from app.services.storage import store

    private = store()
    if get_settings().artifact_backend == "local":
        typer.echo("Local private artifact directory is ready.")
        return
    bucket = get_settings().supabase_bucket
    with private._client() as client:
        response = client.get(f"/storage/v1/bucket/{bucket}")
        if response.status_code == 404:
            response = client.post(
                "/storage/v1/bucket", json={"id": bucket, "name": bucket, "public": False}
            )
            if response.status_code not in (200, 201):
                raise ProductError(
                    "bucket_setup", "Private bucket creation failed. Check service credentials."
                )
            response = client.get(f"/storage/v1/bucket/{bucket}")
        if response.status_code != 200 or response.json().get("public") is not False:
            raise ProductError("bucket_public", "The artifact bucket must exist and be private.")
    typer.echo(
        "Verified private artifact bucket. Configure upload limits for your export size on the chosen plan."
    )


def main():
    try:
        cli()
    except ProductError as error:
        typer.echo(f"{error.code}: {error.message}", err=True)
        raise SystemExit(1) from None
    except (SQLAlchemyError, psycopg.Error) as error:
        typer.echo(
            f"database_operation_failed ({type(error).__name__}): Check the private database connection, migrations and role grants.",
            err=True,
        )
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
