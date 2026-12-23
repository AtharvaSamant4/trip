"""SQLite convenience for laptop demo only; PostgreSQL uses versioned SQL migrations."""

from app.config import get_settings
from app.db import Base, make_engine

if __name__ == "__main__":
    settings = get_settings()
    if not settings.database_url.startswith("sqlite"):
        raise SystemExit("Apply database/migrations/*.sql with psql for PostgreSQL")
    Base.metadata.create_all(make_engine(settings.database_url))
