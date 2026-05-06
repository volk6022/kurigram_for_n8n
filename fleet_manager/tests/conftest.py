import asyncio
import random
from collections.abc import AsyncGenerator
from datetime import datetime, timezone

import pytest
import pytest_asyncio
import respx
from httpx import AsyncClient, ASGITransport
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.db.models import Base, Account, ApiCredential, Proxy


TEST_DATABASE_URL = (
    "postgresql+asyncpg://fleet_user:fleet_password@localhost:5434/fleet_test"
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
        engine = create_async_engine(TEST_DATABASE_URL, poolclass=NullPool, echo=False)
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
async def async_client(session_maker):
    from app.main import app
    from app.api.deps import get_db_dep

    async def override_get_db():
        if session_maker is None:
            yield None
            return
        async with session_maker() as session:
            yield session

    app.dependency_overrides[get_db_dep] = override_get_db

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        yield client

    app.dependency_overrides.clear()


@pytest.fixture
def respx_mock():
    with respx.mock(assert_all_mocked=False):
        yield respx


@pytest.fixture
def account_factory(session_maker):
    """Returns an async factory coroutine for creating test accounts.

    Usage: ids = await account_factory(phone_country="RU", proxy_country="US")
    Returns: {"account_id": int, "proxy_id": int, "cred_id": int}
    """

    async def _make(
        *,
        phone_country: str = "RU",
        proxy_country: str = "RU",
        status: str = "active",
        warmup_tier: str = "ready",
        use_case: str = "reactions",
        flood_until: datetime | None = None,
        proxy_is_healthy: bool = True,
        proxy_state: str = "assigned",
        warmup_day: int = 0,
    ) -> dict:
        async with session_maker() as session:
            async with session.begin():
                cred = ApiCredential(
                    api_id=random.randint(10_000_000, 99_999_999),
                    api_hash="a" * 64,
                    account_count=0,
                )
                session.add(cred)
                await session.flush()

                proxy = Proxy(
                    url=(
                        f"socks5://user:pass@"
                        f"10.{random.randint(0,255)}.{random.randint(0,255)}"
                        f".{random.randint(1,254)}:1080"
                    ),
                    proxy_type="residential",
                    country=proxy_country,
                    tz_offset=10800 if proxy_country == "RU" else 0,
                    state=proxy_state,
                    is_healthy=proxy_is_healthy,
                )
                session.add(proxy)
                await session.flush()

                account = Account(
                    status=status,
                    warmup_tier=warmup_tier,
                    use_case=use_case,
                    phone=f"+7{random.randint(9_000_000_000, 9_999_999_999)}",
                    phone_country=phone_country,
                    session_string="test_session_string",
                    api_credential_id=cred.id,
                    proxy_id=proxy.id,
                    device_model="Samsung Galaxy S21",
                    system_version="12",
                    app_version="9.1.0",
                    lang_code="ru",
                    system_lang_code="ru-RU",
                    flood_until=flood_until,
                    warmup_day=warmup_day,
                )
                session.add(account)
                await session.flush()

                return {
                    "account_id": account.id,
                    "proxy_id": proxy.id,
                    "cred_id": cred.id,
                }

    return _make
