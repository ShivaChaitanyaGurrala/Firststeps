"""One-time (or after a model change) schema creation.

Deliberately NOT wired into app startup — booting the API shouldn't touch DDL
or require a live DB connection (that broke tests, which use their own
in-memory schema and should never need the real DATABASE_URL reachable).

Usage:
    python -m data_service.init_db
"""

from sqlalchemy import Engine, text

from data_service.db import engine
from data_service.models import Base


def create_extensions(bind: Engine) -> None:
    """Postgres extensions the queries rely on. pg_trgm (fuzzy title search
    in titles_service) is a "trusted" extension since PG 13, so the database
    owner (tmdb_app) can create it without superuser."""
    with bind.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))


def main() -> None:
    create_extensions(engine)
    Base.metadata.create_all(bind=engine)
    print(f"Tables created/verified against {engine.url}")


if __name__ == "__main__":
    main()
