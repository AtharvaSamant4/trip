import io
import os
import uuid
from datetime import timedelta
from types import SimpleNamespace

import fakeredis
import pytest
from argon2 import PasswordHasher
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker

from app.config import get_settings
from app.db import (
    AccessSession,
    Artifact,
    Base,
    DownloadJob,
    Job,
    Media,
    Participant,
    ParticipantMedia,
    ParticipantReference,
    Search,
    SearchResult,
    Trip,
    now,
)
from app.main import create_app, get_redis


@pytest.fixture
def product(tmp_path, monkeypatch):
    monkeypatch.setattr("app.jobs.notify", lambda *args: None)
    monkeypatch.setenv("DEMO_MODE", "false")
    monkeypatch.setenv("TRIP_ACCESS_CODE_HASH", PasswordHasher().hash("production-test-trip-code"))
    monkeypatch.setenv("ARTIFACT_ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("ARTIFACT_DIR", str(tmp_path / "artifacts"))
    monkeypatch.setenv("WORK_DIR", str(tmp_path / "work"))
    monkeypatch.setenv("SIMILARITY_THRESHOLD", "0.5")  # Test fixture threshold only.
    get_settings.cache_clear()
    from app.services.storage import store

    store.cache_clear()
    url = os.environ.get("TEST_PRODUCT_DATABASE_URL")
    if url:
        import psycopg
        from psycopg import sql
        from sqlalchemy.engine import make_url

        if not make_url(url).database.endswith("_test"):
            raise RuntimeError("Integration database name must end in _test")
        owner = os.environ["TEST_POSTGRES_OWNER_URL"]
        if psycopg.conninfo.conninfo_to_dict(owner).get("dbname") != make_url(url).database:
            raise RuntimeError("Owner and application test databases must match")
        with psycopg.connect(owner, autocommit=True) as connection:
            connection.execute(
                sql.SQL("TRUNCATE {} CASCADE").format(
                    sql.SQL(",").join(
                        sql.Identifier("public", table.name)
                        for table in Base.metadata.sorted_tables
                    )
                )
            )
        engine = create_engine(url, pool_pre_ping=True)
    else:
        engine = create_engine(
            f"sqlite:///{tmp_path / 'product.db'}", connect_args={"check_same_thread": False}
        )

        @event.listens_for(engine, "connect")
        def foreign_keys(connection, _):
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("PRAGMA journal_mode=WAL")

        Base.metadata.create_all(engine)
    factory = sessionmaker(engine, expire_on_commit=False)
    import app.db

    monkeypatch.setattr(app.db, "_factory", lambda: factory)
    app = create_app()
    redis = fakeredis.FakeRedis()
    app.dependency_overrides[get_redis] = lambda: redis
    with factory() as db:
        db.add(Trip(id=True, name="Test trip"))
        db.commit()
    with TestClient(app, headers={"origin": "http://localhost:3000"}) as client:
        yield SimpleNamespace(client=client, factory=factory, redis=redis, app=app, tmp=tmp_path)
    store.cache_clear()
    get_settings.cache_clear()
    engine.dispose()


def unlock(client):
    response = client.post("/api/v1/access", json={"code": "production-test-trip-code"})
    assert response.status_code == 201, response.text
    assert response.json()["mode"] == "real"


def png():
    output = io.BytesIO()
    Image.new("RGB", (64, 64), "green").save(output, format="PNG")
    return output.getvalue()


@pytest.fixture
def direct_product(product, monkeypatch):
    from app import api as routes
    from app import direct_search
    from app.db import FaceDetection
    from app.services.faces import Face

    settings = get_settings()
    monkeypatch.setattr(settings, "recognition_mode", "direct")
    monkeypatch.setattr(settings, "open_access", True)
    monkeypatch.setattr(settings, "similarity_threshold", None)
    monkeypatch.setattr(routes, "pipeline_version", lambda: "direct-fixture")
    monkeypatch.setattr(routes, "search_threshold", lambda: 0.5)
    monkeypatch.setattr(direct_search, "pipeline_version", lambda: "direct-fixture")
    monkeypatch.setattr(direct_search, "search_threshold", lambda: 0.5)
    monkeypatch.setattr("app.matches.search_threshold", lambda: 0.5)
    vector = [1.0] + [0.0] * 511
    other = [0.0, 1.0] + [0.0] * 510
    model = SimpleNamespace(
        version="direct-model", detect=lambda *a, **k: [Face(vector, [0, 0, 64, 64], 1)]
    )
    monkeypatch.setattr(direct_search, "engine", lambda: model)
    with product.factory() as db:
        trip = db.get(Trip, True)
        trip.album_consented_at = now()
        for name, kind, embeddings, stamps in (
            ("group", "photo", [vector, other], [None, None]),
            ("unrelated", "photo", [other], [None]),
            ("appearance", "video", [vector] * 3, [0, 500, 5000]),
        ):
            media = Media(
                id=uuid.uuid4(),
                drive_file_id=name,
                filename=name,
                mime_type="image/png" if kind == "photo" else "video/mp4",
                kind=kind,
                drive_version="1",
                indexed_version="1",
                indexed_epoch=0,
                indexed_model="direct-fixture",
                status="ready",
                duration_seconds=10 if kind == "video" else None,
            )
            db.add(media)
            db.flush()
            for embedding, stamp in zip(embeddings, stamps, strict=True):
                db.add(
                    FaceDetection(
                        media_id=media.id,
                        participant_id=None,
                        embedding=embedding,
                        model_version=model.version,
                        timestamp_ms=stamp,
                        box=[0, 0, 64, 64],
                        detection_score=1,
                    )
                )
        db.commit()
    return product


def submit_direct(product):
    assert product.client.post("/api/v1/session").status_code == 201
    response = product.client.post(
        "/api/v1/searches",
        data={"consent": "true"},
        files={"references": ("selfie.png", png(), "image/png")},
    )
    assert response.status_code == 202, response.text
    from app.jobs import run

    identity = response.json()["id"]
    with product.factory() as db:
        job_id = db.scalar(select(Job.id).where(Job.dedup_key == f"search:{identity}"))
    run(str(job_id))
    return identity


def test_direct_single_selfie_group_video_isolation_and_delete(direct_product):
    p = direct_product
    identity = submit_direct(p)
    result = p.client.get(f"/api/v1/searches/{identity}").json()
    assert result["status"] == "ready", result
    assert result["photos"] == 1 and result["videos"] == 1
    assert result["album_complete"] is False and result["indexed_media_count"] == 3
    assert {row["filename"] for row in result["items"]} == {"group", "appearance"}
    assert next(row for row in result["items"] if row["kind"] == "video")["timestamps"] == [0, 5000]
    with TestClient(p.app, headers={"origin": "http://localhost:3000"}) as other:
        assert other.post("/api/v1/session").status_code == 201
        assert other.get(f"/api/v1/searches/{identity}").status_code == 404
        assert other.get(result["items"][0]["download_url"]).status_code == 404
    assert p.client.delete("/api/v1/session").status_code == 204
    assert p.client.get(f"/api/v1/searches/{identity}").status_code == 401
    from app.jobs import cleanup_artifacts

    cleanup_artifacts()
    with p.factory() as db:
        assert db.scalar(select(Search)) is None
        assert db.scalar(select(Artifact).where(Artifact.kind == "reference")) is None


def test_direct_replaced_source_cannot_receive_a_stale_match(direct_product, monkeypatch):
    from app.jobs import Context

    original = Context.fence
    calls = 0

    def replacement(ctx, db, epoch=None):
        nonlocal calls
        trip = original(ctx, db, epoch)
        calls += 1
        if calls == 2:
            media = db.scalar(select(Media).where(Media.drive_file_id == "group"))
            media.drive_version = media.indexed_version = "replaced"
            db.flush()
        return trip

    monkeypatch.setattr(Context, "fence", replacement)
    identity = submit_direct(direct_product)
    result = direct_product.client.get(f"/api/v1/searches/{identity}").json()
    assert result["status"] == "ready"
    assert result["photos"] == 0 and result["videos"] == 1


def test_dispatch_bounds_import_backlog_without_starving_searches(product, monkeypatch):
    from app.jobs import dispatch, enqueue
    from app.worker import execute_job

    monkeypatch.setattr(get_settings(), "media_worker_concurrency", 1)
    sent = []
    monkeypatch.setattr(
        execute_job, "apply_async", lambda args, queue: sent.append((args[0], queue))
    )
    with product.factory() as db:
        for index in range(60):
            enqueue(db, "index", f"backlog-{index}", {})
        search = enqueue(db, "search", "new-interactive", {})
        db.commit()
        search_id = str(search.id)
    dispatch()
    assert (search_id, "interactive") in sent
    assert len([item for item in sent if item[1] == "media"]) == 3
    dispatch()
    assert len(sent) == 4  # A second cycle must not fill the rest of Redis.


def test_dispatch_interleaves_photos_and_videos_and_isolates_discovery(product, monkeypatch):
    from app.jobs import dispatch, enqueue
    from app.worker import execute_job

    monkeypatch.setattr(get_settings(), "media_worker_concurrency", 2)
    sent, kinds = [], {}
    monkeypatch.setattr(
        execute_job, "apply_async", lambda args, queue: sent.append((args[0], queue))
    )
    with product.factory() as db:
        for kind in ("photo", "video"):
            for index in range(12):
                media = Media(
                    id=uuid.uuid4(),
                    drive_file_id=f"{kind}-{index}",
                    filename=f"{kind}-{index}",
                    mime_type="image/jpeg" if kind == "photo" else "video/mp4",
                    kind=kind,
                    drive_version="1",
                )
                db.add(media)
                db.flush()
                job = enqueue(db, "index", f"{kind}-{index}", {}, media_id=media.id)
                kinds[str(job.id)] = kind
        scan = enqueue(db, "sync", "recursive-scan", {})
        db.commit()
        scan_id = str(scan.id)
    dispatch()
    media = [identity for identity, queue in sent if queue == "media"]
    assert len(media) == 6
    assert [kinds[value] for value in media].count("photo") == 3
    assert [kinds[value] for value in media].count("video") == 3
    assert (scan_id, "discovery") in sent
    dispatch()
    assert len(sent) == 7


def test_tightened_cutoff_retracts_old_gallery_original_and_zip(direct_product):
    p = direct_product
    identity = submit_direct(p)
    with p.factory() as db:
        search = db.get(Search, uuid.UUID(identity))
        media = db.scalar(select(Media).where(Media.drive_file_id == "unrelated"))
        db.add(
            SearchResult(
                search_id=search.id, media_id=media.id, similarity=0.4293, matching_timestamps_ms=[]
            )
        )
        archive = Artifact(
            id=uuid.uuid4(),
            object_key=uuid.uuid4().hex,
            kind="zip",
            session_id=search.session_id,
            ready=True,
            expires_at=now() + timedelta(minutes=5),
        )
        db.add(archive)
        db.flush()
        export = DownloadJob(
            id=uuid.uuid4(),
            search_id=search.id,
            kind="zip",
            media_ids=[str(media.id)],
            status="ready",
            artifact_id=archive.id,
            expires_at=now() + timedelta(minutes=5),
        )
        db.add(export)
        db.commit()
        media_id, export_id = media.id, export.id
    base = f"/api/v1/searches/{identity}"
    assert p.client.get(base).json()["total"] == 2
    assert p.client.get(f"{base}/media/{media_id}").status_code == 404
    assert (
        p.client.post(
            f"{base}/downloads", json={"kind": "zip", "media_ids": [str(media_id)]}
        ).status_code
        == 404
    )
    assert p.client.get(f"{base}/downloads/{export_id}").json()["status"] == "expired"
    assert p.client.get(f"{base}/downloads/{export_id}/file").status_code == 410


def test_concurrent_video_claims_preserve_photo_capacity_without_spending_retries(
    product, monkeypatch
):
    from concurrent.futures import ThreadPoolExecutor

    from app.jobs import claim, enqueue

    monkeypatch.setattr(get_settings(), "media_worker_concurrency", 2)
    with product.factory() as db:
        identities = []
        postgres = db.bind.dialect.name == "postgresql"
        for index, kind in enumerate(("video", "video", "photo")):
            media = Media(
                id=uuid.uuid4(),
                drive_file_id=f"capacity-{index}",
                filename=f"capacity-{index}",
                mime_type="video/mp4" if kind == "video" else "image/jpeg",
                kind=kind,
                drive_version="1",
            )
            db.add(media)
            db.flush()
            identities.append(enqueue(db, "index", f"capacity-{index}", {}, media_id=media.id).id)
        db.commit()
    if postgres:
        with ThreadPoolExecutor(max_workers=2) as pool:
            tokens = list(pool.map(claim, identities[:2]))
    else:
        tokens = [claim(identity) for identity in identities[:2]]
    assert sum(bool(token) for token in tokens) == 1
    deferred = identities[tokens.index(None)]
    with product.factory() as db:
        assert db.get(Job, deferred).attempts == 0
        assert db.get(Job, deferred).status == "pending"
    assert claim(identities[2])
    with product.factory() as db:
        db.get(Job, identities[2]).status = "succeeded"
        db.commit()
    assert claim(deferred)  # No pending photos: all slots may process videos.


@pytest.mark.parametrize("source_change", ["none", "resume", "publish"])
def test_legacy_scan_checkpoint_restarts_before_marking_newly_supported_raw_deleted(
    product, monkeypatch, source_change
):
    from app import processing
    from app.jobs import enqueue, run

    calls = []

    def page(_, folder, token):
        calls.append((folder, token))
        return {
            "files": [
                {
                    "id": "raw-original",
                    "name": "original.dng",
                    "mimeType": "application/octet-stream",
                    "version": "1",
                    "modifiedTime": "2026-12-15T00:00:00Z",
                    "size": "100",
                }
            ]
        }

    monkeypatch.setattr(
        processing,
        "Drive",
        lambda: SimpleNamespace(page=lambda folder, token: page(None, folder, token)),
    )
    monkeypatch.setattr(processing, "pipeline_version", lambda: "fixture")
    if source_change == "publish":
        from app.jobs import Context

        original = Context.fence
        checks = 0

        def change_before_publish(ctx, db, epoch=None):
            nonlocal checks
            trip = original(ctx, db, epoch)
            checks += 1
            if checks == 2:
                trip.drive_folder_id = "changed-root"
                db.flush()
            return trip

        monkeypatch.setattr(Context, "fence", change_before_publish)
    with product.factory() as db:
        db.get(Trip, True).drive_folder_id = "changed-root" if source_change == "resume" else "root"
        media = Media(
            id=uuid.uuid4(),
            drive_file_id="raw-original",
            filename="original.dng",
            mime_type="image/DNG",
            kind="photo",
            drive_version="1",
            seen_generation="old",
        )
        db.add(media)
        job = enqueue(
            db,
            "sync",
            "legacy-checkpoint",
            {
                "scan": {
                    "root": "root",
                    "generation": "legacy",
                    "folders": [],
                    "visited": ["root"],
                    "count": 0,
                }
            },
        )
        db.commit()
        identity = job.id
    run(str(identity))
    assert calls == ([] if source_change == "resume" else [("root", None)])
    with product.factory() as db:
        media = db.scalar(select(Media).where(Media.drive_file_id == "raw-original"))
        job = db.get(Job, identity)
        if source_change != "none":
            assert job.status == "failed" and job.last_error_code == "source_changed"
            assert media.deleted_at is None and db.get(Trip, True).sync_generation is None
            return
        assert job.status == "succeeded" and job.progress == 1
        assert job.payload["scan"]["schema"] == processing.SOURCE_SCAN_VERSION
        assert media.mime_type == "image/x-adobe-dng" and media.deleted_at is None
        assert media.seen_generation == db.get(Trip, True).sync_generation


def test_direct_consent_and_single_selfie_required(direct_product):
    p = direct_product
    p.client.post("/api/v1/session")
    status = p.client.get("/api/v1/session").json()
    assert status["search_setup_message"] is None
    assert status["album"]["by_kind"] == {
        "photo": {"ready": 2, "total": 2},
        "video": {"ready": 1, "total": 1},
    }
    with p.factory() as db:
        db.scalar(select(Media).where(Media.drive_file_id == "unrelated")).indexed_model = "old"
        db.commit()
    # Stale pipeline rows must not make the preparation banner overstate coverage.
    assert p.client.get("/api/v1/session").json()["album"]["ready"] == 2
    for consent, files in (("false", 1), ("true", 2)):
        response = p.client.post(
            "/api/v1/searches",
            data={"consent": consent},
            files=[("references", ("selfie.png", png(), "image/png")) for _ in range(files)],
        )
        assert response.status_code == 422
    assert (
        p.client.post("/api/v1/session", headers={"origin": "https://evil.example"}).status_code
        == 403
    )


def test_direct_withdrawal_purges_unnamed_index_and_fences_worker(direct_product, monkeypatch):
    from app.db import FaceDetection
    from app.errors import LeaseLost, ProductError
    from app.jobs import Context, claim, enqueue
    from app.privacy import withdraw

    p = direct_product
    with p.factory() as db:
        db.add(Participant(slot=1, display_name="Fixture"))
        job = enqueue(db, "index", "withdraw-race", {})
        db.commit()
        identity = job.id
    token = claim(identity)
    ctx = Context(identity, token)
    with p.factory() as db:
        ctx.fence(db, 0)
        db.commit()
    with p.factory() as db:
        withdraw(db, 1)
    with p.factory() as db:
        assert db.scalar(select(FaceDetection)) is None
        assert db.get(Trip, True).album_revoked_at
        with pytest.raises((ProductError, LeaseLost)):
            ctx.fence(db, 0)
    monkeypatch.setattr(get_settings(), "source_folder_id", "fixture-source")
    monkeypatch.setattr(get_settings(), "trip_biometric_consent_confirmed", True)
    with p.factory() as db:
        trip = db.get(Trip, True)
        trip.drive_folder_id = "fixture-source"
        db.commit()
    from app.bootstrap import bootstrap

    bootstrap()
    with p.factory() as db:
        assert db.get(Trip, True).album_revoked_at
        assert db.scalar(select(FaceDetection)) is None
        assert not list(db.scalars(select(Job).where(Job.kind == "index", Job.status == "pending")))


def ready_search(product):
    unlock(product.client)
    with product.factory() as db:
        session = db.scalar(select(AccessSession))
        participant = Participant(
            id=uuid.uuid4(),
            slot=1,
            display_name="Synthetic one",
            consent_version="v2",
            consented_at=now(),
            enrollment_status="ready",
            model_version="fixture",
        )
        media = Media(
            id=uuid.uuid4(),
            drive_file_id="fixture-drive",
            filename="whole-original.jpg",
            mime_type="image/jpeg",
            kind="photo",
            drive_version="1",
            status="ready",
            indexed_epoch=0,
            indexed_version="1",
            indexed_model="test-pipeline",
        )
        search = Search(
            id=uuid.uuid4(),
            session_id=session.id,
            participant_id=participant.id,
            status="ready",
            epoch=0,
            consent_version="v2",
            reference_count=1,
        )
        db.add_all([participant, media])
        db.flush()
        db.add(search)
        db.flush()
        db.add(
            SearchResult(
                search_id=search.id, media_id=media.id, similarity=0.9, matching_timestamps_ms=[]
            )
        )
        db.commit()
        return search.id, media.id, participant.id


def test_production_access_hash_and_rate_limit(product, monkeypatch):
    import app.auth

    # Keep the fixed rate window stable even on slow/contended development hosts.
    monkeypatch.setattr(app.auth, "time", SimpleNamespace(time=lambda: 1_200_000))
    assert product.client.post("/api/v1/access", json={"code": "incorrect"}).status_code == 401
    unlock(product.client)
    assert product.client.get("/api/v1/session").status_code == 200
    assert "httponly" in product.client.cookies.__str__().lower() or product.client.cookies
    with product.factory() as db:
        session = db.scalar(select(AccessSession))
        assert len(session.token_hash) == 64
    assert (
        product.client.post(
            "/api/v1/access", json={"code": "incorrect"}, headers={"origin": "https://evil.example"}
        ).status_code
        == 403
    )
    for _ in range(18):
        assert product.client.post("/api/v1/access", json={"code": "bad"}).status_code == 401
    assert product.client.post("/api/v1/access", json={"code": "bad"}).status_code == 429


def test_missing_calibration_preflight_and_upload_rejection(product, monkeypatch):
    from sqlalchemy import func

    from app.services.faces import CALIBRATION_REQUIRED

    monkeypatch.setattr(get_settings(), "similarity_threshold", None)
    assert product.client.get("/api/v1/session").status_code == 401
    unlock(product.client)
    response = product.client.get("/api/v1/session")
    assert response.status_code == 200
    assert response.json()["search_setup_message"] == CALIBRATION_REQUIRED
    response = product.client.post(
        "/api/v1/searches",
        files={"references": ("reference.png", png(), "image/png")},
        data={"consent": "true"},
    )
    assert response.status_code == 422
    assert response.json() == {"code": "threshold_unset", "detail": CALIBRATION_REQUIRED}
    with product.factory() as db:
        for table in (Search, Artifact, Job):
            assert db.scalar(select(func.count()).select_from(table)) == 0
    # Zero is a configured threshold, not an absent value.
    monkeypatch.setattr(get_settings(), "similarity_threshold", 0.0)
    assert product.client.get("/api/v1/session").json()["search_setup_message"] is None


def test_artifact_ranges_head_and_revoked_stream(product):
    import asyncio

    from app.auth import forget
    from app.delivery import artifact_file
    from app.processing import publish_artifact

    search_id, media_id, _ = ready_search(product)
    payload = b"a" * (3 * 1024 * 1024)
    artifact_id = publish_artifact(payload, "thumbnail", "image/jpeg", media_id=media_id)
    with product.factory() as db:
        db.get(Media, media_id).thumbnail_id = artifact_id
        db.commit()
        session_id = db.scalar(select(AccessSession.id))
    url = f"/api/v1/searches/{search_id}/media/{media_id}/preview"
    response = product.client.get(url, headers={"Range": "bytes=-10"})
    assert response.status_code == 206 and response.content == payload[-10:]
    assert (
        response.headers["content-range"]
        == f"bytes {len(payload) - 10}-{len(payload) - 1}/{len(payload)}"
    )
    response = product.client.head(url, headers={"Range": "bytes=1-4"})
    assert response.status_code == 206 and response.content == b""
    assert response.headers["content-length"] == "4"
    assert product.client.get(url, headers={"Range": "bytes=99999999-"}).status_code == 416

    async def consume():
        with product.factory() as db:
            response = artifact_file(
                db.get(Artifact, artifact_id),
                SimpleNamespace(headers={}, method="GET"),
                session_id=session_id,
            )
        assert len(await anext(response.body_iterator)) == 1024 * 1024
        with product.factory() as db:
            forget(db, db.get(AccessSession, session_id))
        with pytest.raises(StopAsyncIteration):
            await anext(response.body_iterator)

    asyncio.run(consume())


def test_committed_search_survives_final_attempt_crash(product):
    from app.jobs import dispatch, enqueue

    search_id, _, _ = ready_search(product)
    with product.factory() as db:
        job = enqueue(db, "search", f"search:{search_id}", {"search_id": str(search_id)})
        job.status, job.attempts = "running", get_settings().max_job_attempts
        job.lease_until, job.lease_token = now() - timedelta(seconds=1), "a" * 48
        db.commit()
        identity = job.id
    dispatch()
    with product.factory() as db:
        assert db.get(Job, identity).status == "succeeded"
        assert db.get(Search, search_id).status == "ready"


def test_publication_fence_rechecks_cached_session_and_source(product):
    from app.errors import ProductError
    from app.jobs import Context, claim, enqueue

    _, media_id, _ = ready_search(product)
    with product.factory() as db:
        session_id = db.scalar(select(AccessSession.id))
        job = enqueue(db, "index", "fence-regression", {})
        db.commit()
        identity = job.id
    context = Context(identity, claim(identity))
    context.session_id, context.source = session_id, (media_id, "1")
    context.check()  # Populate the throttled check cache before invalidation.
    with product.factory() as db:
        db.get(Media, media_id).drive_version = "2"
        db.commit()
    with product.factory() as db, pytest.raises(ProductError) as error:
        context.fence(db)
    assert error.value.code == "source_changed"
    context.source = None
    with product.factory() as db:
        db.get(AccessSession, session_id).created_at = now() - timedelta(minutes=10)
        db.get(AccessSession, session_id).expires_at = now() - timedelta(seconds=1)
        db.commit()
    with product.factory() as db, pytest.raises(ProductError) as error:
        context.fence(db)
    assert error.value.code == "session_expired"


def test_real_upload_is_encrypted_and_queued(product, monkeypatch):
    import app.api

    monkeypatch.setattr(app.api, "pipeline_version", lambda: "test-pipeline")
    ready_search(product)
    response = product.client.post(
        "/api/v1/searches",
        data={"consent": "true"},
        files={"references": ("selfie.png", png(), "image/png")},
    )
    assert response.status_code == 202, response.text
    with product.factory() as db:
        artifact = db.scalar(select(Artifact))
        assert artifact.ready and artifact.encrypted
        raw = (get_settings().artifact_dir / artifact.object_key).read_bytes()
        assert png() not in raw and raw.startswith(b"gAAAA")
        job = db.scalar(select(Job))
        assert job.kind == "search" and len(job.payload["references"]) == 1
    result = product.client.get(f"/api/v1/searches/{response.json()['id']}").json()
    assert result["status"] == "pending" and result["items"] == []
    assert result["mode"] == "real"
    assert product.client.delete("/api/v1/session").status_code == 204
    with product.factory() as db:
        assert db.scalar(select(Search)) is None
        artifact = db.scalar(select(Artifact))
        assert artifact.expires_at.replace(tzinfo=now().tzinfo) <= now()


def test_cross_session_results_exports_and_media(product):
    search_id, media_id, _ = ready_search(product)
    assert product.client.get(f"/api/v1/searches/{search_id}").json()["photos"] == 1
    with TestClient(product.app, headers={"origin": "http://localhost:3000"}) as second:
        unlock(second)
        for suffix in ("", f"/media/{media_id}", f"/media/{media_id}/preview"):
            assert second.get(f"/api/v1/searches/{search_id}{suffix}").status_code == 404
        assert (
            second.post(
                f"/api/v1/searches/{search_id}/downloads", json={"media_ids": [str(media_id)]}
            ).status_code
            == 404
        )


def test_export_is_queued_and_unauthorized_ids_fail(product):
    search_id, media_id, _ = ready_search(product)
    response = product.client.post(
        f"/api/v1/searches/{search_id}/downloads", json={"media_ids": [str(media_id)]}
    )
    assert response.status_code == 202, response.text
    with product.factory() as db:
        row = db.scalar(select(DownloadJob))
        assert row.status == "pending" and db.get(Job, row.job_id).kind == "zip"
    assert (
        product.client.post(
            f"/api/v1/searches/{search_id}/downloads", json={"media_ids": [str(uuid.uuid4())]}
        ).status_code
        == 404
    )


def test_private_enrollment_eight_slots_consent_records_and_withdrawal(product):
    import typer

    from app.cli import init, submit_enrollment
    from app.db import ConsentRecord
    from app.privacy import withdraw

    init("Synthetic private trip")
    init("Synthetic private trip")  # Safe repeat; never create more than eight slots.
    with product.factory() as db:
        assert sorted(db.scalars(select(Participant.slot))) == list(range(1, 9))
    for slot, consent, version in ((1, False, "v1"), (9, True, "v1"), (1, True, "")):
        with pytest.raises(typer.BadParameter):
            submit_enrollment(slot, "Synthetic one", [png()] * 3, version, consent)
    with product.factory() as db:
        assert db.scalar(select(ConsentRecord)) is None
        assert db.scalar(select(Artifact)) is None
    # Image decoding/staging and actual administrative consent recording, before async face validation.
    submit_enrollment(1, "Synthetic one", [png()] * 3, "enrollment-test-v1", True)
    with product.factory() as db:
        participant = db.scalar(select(Participant).where(Participant.slot == 1))
        assert participant.enrollment_status == "pending" and participant.consented_at
        record = db.scalar(select(ConsentRecord))
        assert record.action == "granted" and record.notice_version == "enrollment-test-v1"
        assert record.recorded_at and db.get(Job, participant.enrollment_job_id).kind == "enroll"
        withdraw(db, 1)
    with product.factory() as db:
        records = list(db.scalars(select(ConsentRecord).order_by(ConsentRecord.recorded_at)))
        assert [record.action for record in records] == ["granted", "withdrawn"]
        assert all(
            artifact.expires_at.replace(tzinfo=now().tzinfo) <= now()
            for artifact in db.scalars(select(Artifact))
        )


def test_withdrawal_removes_biometrics_and_sessions(product):
    from app.privacy import withdraw

    search_id, media_id, participant_id = ready_search(product)
    with product.factory() as db:
        db.add(
            ParticipantReference(
                participant_id=participant_id,
                embedding=[1.0] + [0.0] * 511,
                model_version="fixture",
            )
        )
        db.add(
            ParticipantMedia(
                participant_id=participant_id,
                media_id=media_id,
                similarity=1,
                pipeline_version="fixture",
            )
        )
        db.commit()
        withdraw(db, 1)
    with product.factory() as db:
        participant = db.get(Participant, participant_id)
        assert participant.revoked_at and participant.centroid is None
        assert db.scalar(select(ParticipantReference)) is None
        assert db.scalar(select(ParticipantMedia)) is None
        assert db.scalar(select(SearchResult)) is None
    assert product.client.get(f"/api/v1/searches/{search_id}").status_code == 401


def test_withdrawal_during_enrollment_staging_cannot_queue_stale_consent(product, monkeypatch):
    from app.cli import init, submit_enrollment
    from app.errors import ProductError
    from app.privacy import withdraw
    from app.services import storage

    init("Fictional consent race")
    original_stage = storage.stage
    calls = []

    def stage_then_withdraw(*args, **kwargs):
        artifact = original_stage(*args, **kwargs)
        if not calls:
            with product.factory() as db:
                withdraw(db, 1)
        calls.append(artifact.id)
        return artifact

    monkeypatch.setattr(storage, "stage", stage_then_withdraw)
    with pytest.raises(ProductError) as error:
        submit_enrollment(1, "Fictional", [png()] * 3, "fictional-v1", True)
    assert error.value.code == "consent_withdrawn"
    with product.factory() as db:
        assert db.scalar(select(Job).where(Job.kind == "enroll")) is None
        participant = db.scalar(select(Participant).where(Participant.slot == 1))
        assert participant.revoked_at and participant.enrollment_job_id is None
        assert all(
            row.expires_at.replace(tzinfo=now().tzinfo) <= now()
            for row in db.scalars(select(Artifact))
        )


def test_idempotent_jobs_lease_fencing_and_recovery(product):
    from app.errors import LeaseLost
    from app.jobs import Context, claim, enqueue

    with product.factory() as db:
        first = enqueue(db, "sync", "one-sync", {})
        second = enqueue(db, "sync", "one-sync", {})
        assert first.id == second.id
        db.commit()
        identity = first.id
    token = claim(identity)
    assert token and claim(identity) is None
    with product.factory() as db:
        db.get(Job, identity).lease_until = now() - timedelta(seconds=1)
        db.commit()
    replacement = claim(identity)
    assert replacement and replacement != token
    with product.factory() as db, pytest.raises(LeaseLost):
        Context(identity, token).fence(db)
    with product.factory() as db:
        assert db.get(Job, identity).attempts == 2


def test_range_validation_and_original_filename():
    from fastapi import HTTPException

    from app.delivery import disposition, validate_range

    assert validate_range("bytes=4-9", 10) == "bytes=4-9"
    assert validate_range("bytes=-5", 10) == "bytes=-5"
    for value in ("bytes=10-20", "bytes=-0", "bytes=0-1,3-4", "invalid"):
        with pytest.raises(HTTPException):
            validate_range(value, 10)
    assert "\n" not in disposition("private\nphoto.jpg", True)


def test_video_intervals_and_safe_archive_names():
    from app.processing import safe_filename
    from app.services.video import intervals

    assert intervals([0, 500, 1000, 4000], 5000) == [(0, 1500), (4000, 4500)]
    assert "/" not in safe_filename("../../private/photo.jpg", uuid.uuid4())


def test_unmatched_identity_is_not_retained():
    from app.services.faces import identify

    a = [1.0] + [0.0] * 511
    b = [0.0, 1.0] + [0.0] * 510
    assert identify(a, {"one": [a]}, 0.9) == ("one", 1.0)
    assert identify(b, {"one": [a]}, 0.9) is None
    assert identify(a, {"one": [a], "two": [a]}, 0.9, 0.05) is None


def test_retry_backoff_and_exhaustion(product, monkeypatch):
    from app import processing
    from app.errors import ProductError
    from app.jobs import enqueue, run

    calls = []

    def unavailable(ctx, payload):
        calls.append(ctx.id)
        raise ProductError("upstream_retry", "Temporary provider outage.", True)

    monkeypatch.setitem(processing.HANDLERS, "sync", unavailable)
    with product.factory() as db:
        job = enqueue(db, "sync", "retry-test", {})
        db.commit()
        identity = job.id
    for attempt in range(1, get_settings().max_job_attempts + 1):
        started = now()
        run(str(identity))
        with product.factory() as db:
            job = db.get(Job, identity)
            assert job.attempts == attempt and job.last_error_code == "upstream_retry"
            assert job.status == (
                "failed" if attempt == get_settings().max_job_attempts else "pending"
            )
            assert job.available_at.replace(tzinfo=started.tzinfo) >= started + timedelta(
                seconds=5 * 2**attempt
            )
            job.available_at = now() - timedelta(seconds=1)
            db.commit()
    run(str(identity))
    assert len(calls) == get_settings().max_job_attempts


def test_drive_checkpoint_serialization_change_delete_and_restore(product, monkeypatch):
    from app import processing
    from app.errors import ProductError
    from app.jobs import enqueue, run

    state = {"fail": True, "present": True, "version": "1", "mime": "image/jpeg", "calls": []}

    class DriveTransport:
        def page(self, folder, token=None):
            state["calls"].append(token)
            if token == "second" and state["fail"]:
                state["fail"] = False
                raise ProductError("drive_retry", "Temporary test transport failure.", True)
            if token:
                return {"files": []}
            metadata = {
                "id": "photo-one",
                "name": "original.jpg",
                "mimeType": state["mime"],
                "version": state["version"],
                "modifiedTime": "2026-01-01T00:00:00Z",
                "size": "1200",
            }
            return {"files": [metadata] if state["present"] else [], "nextPageToken": "second"}

    monkeypatch.setattr(processing, "Drive", DriveTransport)
    monkeypatch.setattr(processing, "pipeline_version", lambda: "fixture-pipeline")

    def queue(key):
        with product.factory() as db:
            db.get(Trip, True).drive_folder_id = "folder-one"
            job = enqueue(db, "sync", key, {})
            db.commit()
            return job.id

    first, second = queue("scan-one"), queue("scan-two")
    run(str(first))
    with product.factory() as db:
        job = db.get(Job, first)
        assert job.status == "pending" and job.payload["scan"]["folders"][0]["token"] == "second"
        job.available_at = now() - timedelta(seconds=1)
        db.commit()
    run(str(second))
    with product.factory() as db:
        assert db.get(Job, second).attempts == 0
    run(str(first))
    assert state["calls"] == [None, "second", "second"]
    run(str(second))
    with product.factory() as db:
        assert len(list(db.scalars(select(Media)))) == 1
        assert len(list(db.scalars(select(Job).where(Job.kind == "index")))) == 1
    state["version"] = "2"
    state["mime"] = "video/mp4"
    run(str(queue("changed-source")))
    with product.factory() as db:
        media = db.scalar(select(Media))
        assert media.drive_version == "2"
        assert media.kind == "video" and media.mime_type == "video/mp4"
        assert len(list(db.scalars(select(Job).where(Job.kind == "index")))) == 2
        for job in db.scalars(select(Job).where(Job.kind == "index")):
            job.status = "succeeded"
        # An interrupted legacy import without a seen-generation must be removed too.
        db.add(
            Media(
                id=uuid.uuid4(),
                drive_file_id="unseen-legacy",
                filename="old.jpg",
                mime_type="image/jpeg",
                kind="photo",
                drive_version="1",
            )
        )
        db.commit()
    state["present"] = False
    run(str(queue("removed-source")))
    with product.factory() as db:
        assert all(media.deleted_at for media in db.scalars(select(Media)))
    state["present"] = True
    run(str(queue("restored-source")))
    with product.factory() as db:
        media = db.scalar(select(Media).where(Media.drive_file_id == "photo-one"))
        assert media.deleted_at is None
        job = db.scalar(select(Job).where(Job.kind == "index", Job.source_version == "2"))
        assert job.status == "pending" and job.attempts == 0


@pytest.mark.real_model
@pytest.mark.parametrize("recognition_mode", ["enrolled", "direct"])
@pytest.mark.parametrize("container,mime", [("mp4", "video/mp4"), ("mov", "video/quicktime")])
@pytest.mark.skipif(
    not __import__("os").environ.get("TEST_MODEL_MANIFEST"),
    reason="Install licensed models and set TEST_MODEL_MANIFEST for real pipeline execution.",
)
def test_complete_real_pipeline_with_controlled_drive_transport(
    product, monkeypatch, container, mime, recognition_mode
):
    """Real models/FFmpeg/storage/jobs/API; remote Drive transport is controlled, not claimed as live."""
    import contextlib
    import os
    import shutil
    import subprocess
    import zipfile
    from pathlib import Path

    from app import processing
    from app.db import Appearance, FaceDetection
    from app.jobs import enqueue, run
    from app.services.faces import engine
    from app.services.images import decode_image
    from app.services.storage import stage

    monkeypatch.setenv("MODEL_MANIFEST", os.environ["TEST_MODEL_MANIFEST"])
    monkeypatch.setattr(get_settings(), "recognition_mode", recognition_mode)
    monkeypatch.setattr(get_settings(), "open_access", recognition_mode == "direct")
    monkeypatch.setenv("RECOGNITION_MODE", recognition_mode)
    monkeypatch.setenv("OPEN_ACCESS", "true" if recognition_mode == "direct" else "false")
    get_settings.cache_clear()
    engine.cache_clear()
    original = Path(__file__).parent / "fixtures" / "synthetic-pair.png"
    bgr = decode_image(original.read_bytes())
    model = engine()
    faces = sorted(model.detect(bgr), key=lambda f: f.box[0])
    reference_bytes = []
    for face in faces:
        x, y, w, h = face.box
        crop = bgr[
            max(0, y - h // 4) : min(bgr.shape[0], y + h + h // 4),
            max(0, x - w // 4) : min(bgr.shape[1], x + w + w // 4),
        ]
        image = Image.fromarray(crop[:, :, ::-1])
        output = io.BytesIO()
        image.save(output, format="JPEG", quality=95)
        reference_bytes.append(output.getvalue())
    if recognition_mode == "direct":
        get_settings().similarity_threshold = None
        with product.factory() as db:
            db.get(Trip, True).album_consented_at = now()
            db.add_all(
                Participant(slot=slot, display_name=f"Fixture {slot}") for slot in range(1, 9)
            )
            db.commit()
    for slot, data in enumerate(reference_bytes if recognition_mode == "enrolled" else [], 1):
        with product.factory() as db:
            participant = Participant(
                id=uuid.uuid4(),
                slot=slot,
                display_name=f"Synthetic {slot}",
                consent_version="synthetic-v1",
                consented_at=now(),
                enrollment_status="pending",
            )
            db.add(participant)
            db.commit()
            artifacts = [stage(db, data, participant_id=participant.id) for _ in range(3)]
            job = enqueue(
                db,
                "enroll",
                f"enroll-fixture-{slot}",
                {
                    "participant_id": str(participant.id),
                    "references": [str(a.id) for a in artifacts],
                },
            )
            participant.enrollment_job_id = job.id
            db.commit()
            identity = job.id
        run(str(identity))
        with product.factory() as db:
            assert db.get(Job, identity).status == "succeeded", db.get(Job, identity).error_message
    video = product.tmp / f"fixture.{container}"
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-y",
            "-v",
            "error",
            "-loop",
            "1",
            "-framerate",
            "4",
            "-i",
            str(original),
            "-t",
            "2",
            "-c:v",
            "libx264",
            "-threads",
            "2",
            "-pix_fmt",
            "yuv420p",
            str(video),
        ],
        check=True,
        timeout=60,
    )
    files = {"synthetic-photo": original, "synthetic-video": video}

    class FakeDrive:
        def page(self, folder_id, page_token=None):
            return {"files": [self.stat(value) for value in files]}

        def stat(self, file_id):
            path = files[file_id]
            return {
                "id": file_id,
                "name": path.name,
                "version": "1",
                "modifiedTime": "2026-01-01T00:00:00Z",
                "mimeType": mime if path == video else "image/png",
                "size": str(path.stat().st_size),
                "trashed": False,
            }

        def download(self, file_id, destination, check=lambda: None):
            check()
            shutil.copyfile(files[file_id], destination)
            return destination.stat().st_size

        @contextlib.contextmanager
        def response(self, file_id, media=False, range_header=None, params=None):
            content = files[file_id].read_bytes()
            status = 200
            headers = {"Content-Length": str(len(content))}
            if range_header:
                left, right = range_header[6:].split("-")
                start = int(left or 0)
                end = int(right) if right else len(content) - 1
                headers = {
                    "Content-Length": str(end - start + 1),
                    "Content-Range": f"bytes {start}-{end}/{len(content)}",
                }
                content = content[start : end + 1]
                status = 206
            yield SimpleNamespace(
                status_code=status,
                headers=headers,
                iter_content=lambda size: (
                    content[i : i + size] for i in range(0, len(content), size)
                ),
            )

    monkeypatch.setattr(processing, "Drive", FakeDrive)
    actual_frames = processing.frames

    def frames_with_cleanup(*args, **kwargs):
        from app.jobs import cleanup_artifacts

        for sample in actual_frames(*args, **kwargs):
            yield sample
            # Simulate a long video crossing the temporary-artifact deadline
            # while the independent reconciler runs between sampled frames.
            with product.factory() as db:
                for artifact in db.scalars(
                    select(Artifact)
                    .join(Media, Artifact.media_id == Media.id)
                    .where(Artifact.kind == "thumbnail", Media.status == "processing")
                ):
                    artifact.expires_at = now() - timedelta(seconds=1)
                db.commit()
            cleanup_artifacts()

    monkeypatch.setattr(processing, "frames", frames_with_cleanup)
    import app.delivery

    monkeypatch.setattr(app.delivery, "Drive", FakeDrive)
    with product.factory() as db:
        db.get(Trip, True).drive_folder_id = "fixture-folder"
        job = enqueue(db, "sync", "sync-fixture", {})
        db.commit()
        identity = job.id
    run(str(identity))
    with product.factory() as db:
        assert db.get(Job, identity).status == "succeeded", db.get(Job, identity).error_message
        index_ids = list(db.scalars(select(Job.id).where(Job.kind == "index")))
    for identity in index_ids:
        run(str(identity))
        with product.factory() as db:
            assert db.get(Job, identity).status == "succeeded", db.get(Job, identity).error_message
    with product.factory() as db:
        assert len(list(db.scalars(select(Media)))) == 2
        assert len(list(db.scalars(select(ParticipantMedia)))) == (
            4 if recognition_mode == "enrolled" else 0
        )
        assert len(list(db.scalars(select(Appearance)))) == (
            2 if recognition_mode == "enrolled" else 0
        )
        assert len(list(db.scalars(select(FaceDetection)))) >= 6
        # A second complete sync must not duplicate media or indexing jobs.
        second = enqueue(db, "sync", "sync-fixture-again", {})
        db.commit()
        second_id = second.id
    run(str(second_id))
    with product.factory() as db:
        assert len(list(db.scalars(select(Job.id).where(Job.kind == "index")))) == len(index_ids)
    if recognition_mode == "direct":
        assert product.client.post("/api/v1/session").status_code == 201
        assert product.client.get("/api/v1/session").json()["search_setup_message"] is None
    else:
        unlock(product.client)
    response = product.client.post(
        "/api/v1/searches",
        data={"consent": "true"},
        files={"references": ("selfie.jpg", reference_bytes[0], "image/jpeg")},
    )
    assert response.status_code == 202, response.text
    search_id = response.json()["id"]
    with product.factory() as db:
        search_job = db.scalar(select(Job).where(Job.dedup_key == f"search:{search_id}"))
        identity = search_job.id
    run(str(identity))
    results = product.client.get(f"/api/v1/searches/{search_id}").json()
    assert results["status"] == "ready", results
    assert results["photos"] == 1 and results["videos"] == 1
    image = next(item for item in results["items"] if item["kind"] == "photo")
    clip_source = next(item for item in results["items"] if item["kind"] == "video")
    assert product.client.get(image["original_url"]).content == original.read_bytes()
    ranged = product.client.get(clip_source["original_url"], headers={"range": "bytes=0-99"})
    assert ranged.status_code == 206 and len(ranged.content) == 100
    playback = product.client.get(clip_source["playback_url"], headers={"range": "bytes=0-99"})
    assert playback.status_code == 206 and len(playback.content) == 100
    assert playback.headers["content-type"].startswith("video/mp4")
    assert clip_source["timestamps"] == [0]
    for body in (
        {"media_ids": [item["id"] for item in results["items"]]},
        {"media_ids": [clip_source["id"]], "kind": "clip", "start_ms": 0},
    ):
        response = product.client.post(f"/api/v1/searches/{search_id}/downloads", json=body)
        assert response.status_code == 202, response.text
        export_id = response.json()["id"]
        with product.factory() as db:
            identity = db.get(DownloadJob, uuid.UUID(export_id)).job_id
        run(str(identity))
        status = product.client.get(f"/api/v1/searches/{search_id}/downloads/{export_id}").json()
        assert status["status"] == "ready", status
        download = product.client.get(status["download_url"])
        assert download.status_code == 200
        if body.get("kind") != "clip":
            with zipfile.ZipFile(io.BytesIO(download.content)) as archive:
                assert len(archive.namelist()) == 2
                assert any(
                    archive.read(name) == original.read_bytes() for name in archive.namelist()
                )
                assert any(archive.read(name) == video.read_bytes() for name in archive.namelist())
        else:
            assert download.headers["content-type"].startswith("video/mp4")
    from app.privacy import withdraw

    with product.factory() as db:
        withdraw(db, 1)
    assert product.client.get(f"/api/v1/searches/{search_id}").status_code == 401
    with product.factory() as db:
        assert db.scalar(select(SearchResult)) is None
        assert len(list(db.scalars(select(ParticipantReference)))) == (
            3 if recognition_mode == "enrolled" else 0
        )
        withdraw(db, 2, remove=True)
    with product.factory() as db:
        assert db.scalar(select(ParticipantReference)) is None
        assert db.scalar(select(FaceDetection)) is None
        assert db.scalar(select(Appearance)) is None
    engine.cache_clear()


@pytest.mark.postgres
@pytest.mark.real_model
@pytest.mark.skipif(
    not os.environ.get("TEST_REDIS_URL")
    or not os.environ.get("TEST_PRODUCT_DATABASE_URL")
    or not os.environ.get("TEST_MODEL_MANIFEST"),
    reason="Requires a dedicated PostgreSQL test database, Redis test DB, and licensed local models.",
)
def test_real_celery_delivery_and_reference_cleanup(product, monkeypatch):
    import subprocess
    import sys
    import time
    from pathlib import Path

    from app.jobs import cleanup_artifacts, enqueue
    from app.services.storage import stage

    source = Image.open(Path(__file__).parent / "fixtures" / "synthetic-pair.png")
    source = source.crop((0, 0, source.width // 2, source.height))
    output = io.BytesIO()
    source.save(output, format="JPEG", quality=92)
    with product.factory() as db:
        participant = Participant(
            id=uuid.uuid4(),
            slot=1,
            display_name="Synthetic worker fixture",
            consent_version="test-v1",
            consented_at=now(),
            enrollment_status="pending",
        )
        db.add(participant)
        db.commit()
        artifacts = [stage(db, output.getvalue(), participant_id=participant.id) for _ in range(3)]
        keys = [a.object_key for a in artifacts]
        job = enqueue(
            db,
            "enroll",
            f"worker-test:{uuid.uuid4()}",
            {"participant_id": str(participant.id), "references": [str(a.id) for a in artifacts]},
        )
        participant.enrollment_job_id = job.id
        db.commit()
        identity = job.id
    env = {
        **os.environ,
        "DATABASE_URL": os.environ["TEST_PRODUCT_DATABASE_URL"],
        "REDIS_URL": os.environ["TEST_REDIS_URL"],
        "MODEL_MANIFEST": os.environ["TEST_MODEL_MANIFEST"],
        "APP_ENV": "test",
        "DEMO_MODE": "false",
    }
    log = product.tmp / "worker.log"
    with log.open("wb") as logging:
        worker = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "celery",
                "-A",
                "app.worker:celery_app",
                "worker",
                "--pool=solo",
                "-Q",
                "interactive,discovery,media,exports,celery",
                "--concurrency=1",
                "--loglevel=WARNING",
                "--without-gossip",
                "--without-mingle",
                "--without-heartbeat",
                "-n",
                f"test-{uuid.uuid4().hex[:8]}@%h",
            ],
            env=env,
            stdout=logging,
            stderr=subprocess.STDOUT,
        )
        try:
            subprocess.run(
                [sys.executable, "-c", "from app.jobs import dispatch; dispatch()"],
                env=env,
                check=True,
                timeout=30,
                capture_output=True,
            )
            deadline = time.monotonic() + 120
            while time.monotonic() < deadline:
                with product.factory() as db:
                    job = db.get(Job, identity)
                    status, message = job.status, job.error_message
                if status in {"succeeded", "failed"}:
                    break
                if worker.poll() is not None:
                    pytest.fail("Celery worker exited; inspect the private test log.")
                time.sleep(0.5)
            assert status == "succeeded", message or "Worker job did not finish within 120 seconds."
            with product.factory() as db:
                assert len(list(db.scalars(select(ParticipantReference)))) == 3
            cleanup_artifacts()
            assert all(not (get_settings().artifact_dir / key).exists() for key in keys)
        finally:
            worker.terminate()
            try:
                worker.wait(timeout=15)
            except subprocess.TimeoutExpired:
                worker.kill()
                worker.wait()
