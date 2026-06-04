"""Honest fixtures for the 002-fix-extend TDD suite.

Unlike the legacy tests/conftest.py, these fixtures NEVER swallow infrastructure
errors and NEVER yield None on failure. If Postgres/Redis is unavailable a test
is explicitly skipped (with a reason) — it can never silently "pass" (FR-130).
"""
import os
import pathlib

import pytest

import app


APP_ROOT = pathlib.Path(list(app.__path__)[0]).resolve()         # .../fleet_manager/app
PROJECT_ROOT = APP_ROOT.parent                                   # .../fleet_manager


def read_source(relative_to_app: str) -> str:
    """Return the source text of a module file under app/ (for defect pinning)."""
    return (APP_ROOT / relative_to_app).read_text(encoding="utf-8")


@pytest.fixture(scope="session")
def database_url() -> str:
    return os.environ.get(
        "DATABASE_URL",
        "postgresql+asyncpg://fleet_user:fleet_password@localhost:5434/fleet_test",
    )


@pytest.fixture
async def pg_conn(database_url):
    """A live asyncpg-backed SQLAlchemy connection, or an explicit skip (never None)."""
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool

    engine = create_async_engine(database_url, poolclass=NullPool)
    try:
        async with engine.connect() as conn:
            yield conn
    except Exception as exc:  # noqa: BLE001 — translate to an honest skip, do not pass
        pytest.skip(f"PostgreSQL unavailable for integration test: {exc}")
    finally:
        await engine.dispose()


@pytest.fixture
async def redis_conn():
    import redis.asyncio as redis

    url = os.environ.get("REDIS_URL", "redis://localhost:6379")
    client = redis.from_url(url, decode_responses=True)
    try:
        await client.ping()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Redis unavailable for integration test: {exc}")
    yield client
    await client.flushdb()
    await client.aclose()
