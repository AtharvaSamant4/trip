import os

os.environ.update(
    {
        "APP_ENV": "test",
        "DEMO_MODE": "true",
        "OPEN_ACCESS": "false",
        "RECOGNITION_MODE": "enrolled",
        "TRIP_ACCESS_CODE": "test-private-code-2026",
        "DATABASE_URL": "sqlite://",
        "REDIS_URL": "redis://localhost:6379/0",
        "ALLOWED_ORIGINS": "http://localhost:3000",
        "COOKIE_SECURE": "false",
    }
)

import fakeredis
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import Base, database_session
from app.main import create_app, get_redis


@pytest.fixture
def stack():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )

    @event.listens_for(engine, "connect")
    def foreign_keys(connection, _):
        connection.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(engine)
    factory = sessionmaker(engine, expire_on_commit=False)
    app = create_app()

    def db_override():
        with factory() as db:
            yield db

    redis = fakeredis.FakeRedis()
    app.dependency_overrides[database_session] = db_override
    app.dependency_overrides[get_redis] = lambda: redis
    with TestClient(app, headers={"origin": "http://localhost:3000"}) as client:
        yield client, factory, redis, app
    engine.dispose()


@pytest.fixture
def client(stack):
    return stack[0]
