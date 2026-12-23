import io
import zipfile
from datetime import timedelta

from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import func, select

from app.db import AccessSession, Search, now
from app.main import COOKIE, MAX_REQUEST_BYTES


def unlock(client):
    response = client.post("/api/v1/access", json={"code": "test-private-code-2026"})
    assert response.status_code == 201, response.text
    return response


def photo():
    data = io.BytesIO()
    Image.new("RGB", (24, 24), "green").save(data, format="PNG")
    return ("selfie.png", data.getvalue(), "image/png")


def search(client, count=1):
    response = client.post(
        "/api/v1/searches",
        data={"consent": "true"},
        files=[("references", photo()) for _ in range(count)],
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def test_health_and_protected_routes(client):
    assert client.get("/health/live").json()["recognition"] == "mock"
    assert client.get("/health/ready").status_code == 200
    assert client.get("/api/v1/session").status_code == 401
    assert (
        client.post(
            "/api/v1/searches", data={"consent": "true"}, files={"references": photo()}
        ).status_code
        == 401
    )
    assert client.get("/api/v1/session").headers["cache-control"] == "no-store"


def test_origin_code_and_cookie_security(client):
    assert (
        client.post(
            "/api/v1/access", json={"code": "bad"}, headers={"origin": "https://evil.example"}
        ).status_code
        == 403
    )
    assert client.post("/api/v1/access", json={"code": "wrong"}).status_code == 401
    response = unlock(client)
    cookie = response.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie and "path=/api" in cookie
    assert client.get("/api/v1/session").status_code == 200


def test_consent_multiple_references_and_no_biometrics_stored(stack):
    client, factory, _, _ = stack
    unlock(client)
    assert (
        client.post(
            "/api/v1/searches", data={"consent": "false"}, files={"references": photo()}
        ).status_code
        == 422
    )
    search_id = search(client, 3)
    with factory() as db:
        row = db.scalar(select(Search))
        assert row.reference_count == 3
        assert row.consent_version == "selfie-search-v1"
        session = db.scalar(select(AccessSession))
        assert session.token_hash != client.cookies.get(COOKIE)
        assert len(session.token_hash) == 64
    result = client.get(f"/api/v1/searches/{search_id}").json()
    assert result["mode"] == "mock" and len(result["items"]) == 3


def test_validation_and_limits(client):
    unlock(client)
    for files, status in [
        ([("references", ("fake.jpg", b"not an image", "image/jpeg"))], 422),
        ([("references", photo())] * 4, 422),
        ([("references", ("big.png", b"x" * (4 * 1024 * 1024 + 1), "image/png"))], 413),
    ]:
        response = client.post("/api/v1/searches", data={"consent": "true"}, files=files)
        assert response.status_code == status, response.text
    assert (
        client.post("/api/v1/searches", content=b"x" * (MAX_REQUEST_BYTES + 1)).status_code == 413
    )


def test_original_and_selected_zip(client):
    unlock(client)
    search_id = search(client)
    original = client.get(f"/api/v1/searches/{search_id}/media/coast?download=true")
    assert original.status_code == 200
    assert b'viewBox="0 0 1200 800"' in original.content
    assert "attachment" in original.headers["content-disposition"]
    zip_response = client.post(
        f"/api/v1/searches/{search_id}/downloads", json={"media_ids": ["coast", "sunset", "coast"]}
    )
    with zipfile.ZipFile(io.BytesIO(zip_response.content)) as archive:
        assert archive.namelist() == ["01-the-coast.svg", "03-last-light.svg"]
        assert archive.read("01-the-coast.svg") == original.content
    assert (
        client.post(
            f"/api/v1/searches/{search_id}/downloads", json={"media_ids": ["../../secret"]}
        ).status_code
        == 404
    )


def test_session_isolation_expiry_and_deletion(stack):
    client, factory, _, app = stack
    unlock(client)
    search_id = search(client)
    with TestClient(app, headers={"origin": "http://localhost:3000"}) as stranger:
        unlock(stranger)
        assert stranger.get(f"/api/v1/searches/{search_id}").status_code == 404
        assert stranger.get(f"/api/v1/searches/{search_id}/media/coast").status_code == 404
        assert (
            stranger.post(
                f"/api/v1/searches/{search_id}/downloads", json={"media_ids": ["coast"]}
            ).status_code
            == 404
        )
    assert client.delete("/api/v1/session").status_code == 204
    assert client.get(f"/api/v1/searches/{search_id}").status_code == 401
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(Search)) == 0
        remaining = db.scalar(select(AccessSession))
        remaining.expires_at = now() - timedelta(seconds=1)
        db.commit()
    # Save and reuse an expired cookie to verify expiry server-side.
    with TestClient(app, headers={"origin": "http://localhost:3000"}) as expired:
        unlock(expired)
        with factory() as db:
            for session in db.scalars(select(AccessSession)):
                session.expires_at = now() - timedelta(seconds=1)
            db.commit()
        assert expired.get("/api/v1/session").status_code == 401


def test_access_rate_limit_and_queue_failure(client, stack):
    for _ in range(20):
        assert client.post("/api/v1/access", json={"code": "bad"}).status_code == 401
    assert client.post("/api/v1/access", json={"code": "test-private-code-2026"}).status_code == 429
    from redis.exceptions import ConnectionError

    from app.main import get_redis

    class Offline:
        def pipeline(self):
            raise ConnectionError()

    stack[3].dependency_overrides[get_redis] = lambda: Offline()
    assert client.post("/api/v1/access", json={"code": "bad"}).status_code == 503


def test_access_rotation_purges_old_searches(stack):
    client, factory, _, _ = stack
    unlock(client)
    search_id = search(client)
    unlock(client)
    assert client.get(f"/api/v1/searches/{search_id}").status_code == 404
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(Search)) == 0
        assert db.scalar(select(func.count()).select_from(AccessSession)) == 1
