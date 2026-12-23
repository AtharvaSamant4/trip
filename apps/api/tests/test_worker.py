from datetime import timedelta

from sqlalchemy import select

from app.db import AccessSession, Search, now


def test_expiry_cleanup_removes_searches_but_preserves_live_sessions(stack, monkeypatch):
    from app import worker

    _, factory, _, _ = stack
    with factory() as db:
        expired = AccessSession(
            token_hash="a" * 64,
            created_at=now() - timedelta(hours=2),
            expires_at=now() - timedelta(hours=1),
        )
        live = AccessSession(token_hash="b" * 64, expires_at=now() + timedelta(hours=1))
        db.add_all([expired, live])
        db.flush()
        db.add(Search(session_id=expired.id, consent_version="selfie-search-v1", reference_count=1))
        db.commit()
    monkeypatch.setattr(worker, "get_db", factory)
    worker.cleanup_sessions.run()
    with factory() as db:
        assert list(db.scalars(select(AccessSession.token_hash))) == ["b" * 64]
        assert list(db.scalars(select(Search))) == []
