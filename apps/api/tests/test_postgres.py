"""Opt-in tests against a dedicated migrated PostgreSQL database, never a production DB."""

import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db import AccessSession, Job, now

URL = os.environ.get("TEST_PRODUCT_DATABASE_URL")
pytestmark = [
    pytest.mark.postgres,
    pytest.mark.skipif(
        not URL,
        reason="Set TEST_PRODUCT_DATABASE_URL and TEST_POSTGRES_OWNER_URL to a dedicated *_test database.",
    ),
]


@pytest.fixture
def connection(monkeypatch):
    from sqlalchemy.engine import make_url

    assert make_url(URL).database.endswith("_test")
    engine = create_engine(URL)
    factory = sessionmaker(engine, expire_on_commit=False)
    import app.db

    monkeypatch.setattr(app.db, "_factory", lambda: factory)
    yield factory, engine
    engine.dispose()


def test_actual_nonowner_role_rls_grants_and_ddl_denial(connection):
    from sqlalchemy import text
    from sqlalchemy.exc import DBAPIError

    factory, engine = connection
    with engine.connect() as db:
        row = db.execute(
            text("SELECT r.rolsuper,r.rolbypassrls FROM pg_roles r WHERE rolname=current_user")
        ).one()
        assert row == (False, False)
        assert db.execute(text("SELECT pg_has_role(current_user,'trip_app','member')")).scalar()
        assert (
            db.execute(
                text(
                    "SELECT count(*) FROM pg_policies WHERE schemaname='public' AND 'trip_app'=ANY(roles)"
                )
            ).scalar()
            >= 15
        )
        assert db.execute(text("SELECT count(*) FROM schema_migrations")).scalar() == 3
    with engine.begin() as db:
        with pytest.raises(DBAPIError):
            db.execute(text("ALTER TABLE participants ADD COLUMN unauthorized integer"))
    with engine.begin() as db:
        with pytest.raises(DBAPIError):
            db.execute(text("INSERT INTO schema_migrations(version) VALUES('unauthorized')"))
    with factory() as db:
        row = AccessSession(
            token_hash=uuid.uuid4().hex * 2, expires_at=now() + timedelta(minutes=5)
        )
        db.add(row)
        db.commit()
        assert db.get(AccessSession, row.id)
        db.delete(row)
        db.commit()


def test_postgres_concurrent_claim_expiry_and_stale_fence(connection):
    from app.errors import LeaseLost
    from app.jobs import Context, claim, enqueue

    factory, _ = connection
    with factory() as db:
        job = enqueue(db, "sync", f"concurrency:{uuid.uuid4()}", {})
        db.commit()
        identity = job.id
    with ThreadPoolExecutor(max_workers=2) as executor:
        tokens = list(executor.map(lambda _: claim(identity), range(2)))
    assert len([token for token in tokens if token]) == 1
    old = next(token for token in tokens if token)
    with factory() as db:
        db.get(Job, identity).lease_until = now() - timedelta(seconds=1)
        db.commit()
    replacement = claim(identity)
    assert replacement and replacement != old
    with factory() as db, pytest.raises(LeaseLost):
        Context(identity, old).fence(db)
    with factory() as db:
        db.delete(db.get(Job, identity))
        db.commit()


def test_anon_and_authenticated_have_no_application_table_grants(connection):
    import psycopg

    with psycopg.connect(os.environ["TEST_POSTGRES_OWNER_URL"]) as owner:
        for name in ("anon", "authenticated"):
            if owner.execute("SELECT 1 FROM pg_roles WHERE rolname=%s", (name,)).fetchone():
                assert not owner.execute(
                    "SELECT has_table_privilege(%s,'public.participant_references','SELECT')",
                    (name,),
                ).fetchone()[0]
