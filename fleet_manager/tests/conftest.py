import asyncio
from collections.abc import AsyncGenerator

import pytest
import pytest_asyncio
import respx
from httpx import AsyncClient, ASGITransport
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.db.models import Base


TEST_DATABASE_URL = (
    "postgresql+asyncpg://fleet_user:fleet_password@localhost:5432/fleet_test"
)
TEST_REDIS_URL = "redis://localhost:6379"


@pytest.fixture(scope="session")
def event_loop():
    loop = asyncio.get_event_loop_policy().new_event_loop()
    yield loop
    loop.close()


@pytest_asyncio.fixture(scope="session")
async def db_engine():
    try:
        engine = create_async_engine(TEST_DATABASE_URL, poolclass=None, echo=False)
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        yield engine
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
        await engine.dispose()
    except Exception:
        yield None


@pytest_asyncio.fixture(scope="session")
async def session_maker(db_engine):
    if db_engine is None:
        return None
    return async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)


@pytest_asyncio.fixture
async def db_session(session_maker) -> AsyncGenerator[AsyncSession, None]:
    if session_maker is None:
        yield None
        return
    async with session_maker() as session:
        async with session.begin():
            yield session
            await session.rollback()


@pytest_asyncio.fixture
async def redis_client():
    import redis.asyncio as redis

    try:
        client = redis.from_url(TEST_REDIS_URL, decode_responses=True)
        await client.ping()
        yield client
        await client.flushdb()
        await client.close()
    except Exception:
        yield None


@pytest_asyncio.fixture
async def async_client():
    from app.main import app

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        yield client


@pytest.fixture
def respx_mock():
    with respx.mock:
        yield respx
