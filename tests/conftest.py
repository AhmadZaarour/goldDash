import asyncio
import os
import subprocess
from collections.abc import AsyncGenerator
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import settings
from app.core.database import Base, get_db
from app.core.security import create_access_token, hash_password
from app.main import app
from app.models.user import User
from app.services import (
    gold_price,
    login_throttle,
    operations_service,
    purchase_service,
    sale_service,
    session_service,
)
from tests.resources import isolated_test_resources

PROJECT_ROOT = Path(__file__).resolve().parents[1]

TEST_DATABASE_URL, TEST_REDIS_URL, TEST_DATABASE = isolated_test_resources(
    settings.database_url, settings.test_database_url, settings.redis_url, settings.test_redis_url
)


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def test_engine() -> AsyncGenerator[AsyncEngine, None]:
    engine = create_async_engine(
        TEST_DATABASE_URL,
        echo=False,
        pool_pre_ping=True,
    )

    try:
        async with engine.connect() as connection:
            actual_database = await connection.scalar(text("SELECT current_database()"))
        if actual_database != TEST_DATABASE:
            raise RuntimeError("PostgreSQL did not connect to the configured test database.")
        # Exercise the same migrations used to deploy the application.
        migration_env = dict(os.environ, DATABASE_URL=TEST_DATABASE_URL)
        await asyncio.to_thread(
            subprocess.run,
            [str(PROJECT_ROOT / ".venv/bin/alembic"), "upgrade", "head"],
            cwd=PROJECT_ROOT,
            env=migration_env,
            check=True,
            capture_output=True,
        )
        yield engine
    finally:
        await engine.dispose()


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def test_session_factory(
    test_engine: AsyncEngine,
) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(
        bind=test_engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def test_redis() -> AsyncGenerator[Redis, None]:
    async with Redis.from_url(TEST_REDIS_URL, decode_responses=True) as redis:
        await redis.ping()
        yield redis


@pytest_asyncio.fixture(autouse=True, loop_scope="session")
async def isolate_test_state(
    test_session_factory: async_sessionmaker[AsyncSession],
    test_redis: Redis,
    monkeypatch,
) -> AsyncGenerator[None, None]:
    async with test_session_factory() as session:
        for table in reversed(Base.metadata.sorted_tables):
            await session.execute(table.delete())
        await session.commit()

    await test_redis.flushdb()
    monkeypatch.setattr(session_service, "redis", test_redis)
    monkeypatch.setattr(gold_price, "redis", test_redis)
    monkeypatch.setattr(login_throttle, "redis", test_redis)
    monkeypatch.setattr("app.main.redis", test_redis)

    try:
        yield
    finally:
        await test_redis.flushdb()


@pytest_asyncio.fixture(autouse=True, loop_scope="session")
async def purchase_market_quote(monkeypatch):
    values = {"gram_24k_usd": "100.5", "stale": False}

    async def quote():
        return {
            **values,
            "fetched_at": datetime.now(UTC).isoformat(),
        }

    monkeypatch.setattr(purchase_service, "get_quote", quote)
    monkeypatch.setattr(sale_service, "get_quote", quote)
    monkeypatch.setattr(operations_service, "get_quote", quote)
    from app.services import factory_service, supplier_ledger_service

    monkeypatch.setattr(factory_service, "get_quote", quote)

    monkeypatch.setattr(supplier_ledger_service, "get_quote", quote)
    return values


@pytest_asyncio.fixture(loop_scope="session")
async def client(
    test_session_factory: async_sessionmaker[AsyncSession],
) -> AsyncGenerator[AsyncClient, None]:
    async def override_get_db() -> AsyncGenerator[AsyncSession, None]:
        async with test_session_factory() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    async with test_session_factory() as db:
        admin = User(
            email=f"admin-{uuid4().hex}@example.com",
            username=f"admin-{uuid4().hex}",
            role="admin",
            password_hash=hash_password("FixtureAdminPassword123!"),
        )
        db.add(admin)
        await db.commit()
        token = create_access_token(str(admin.id))

    async def set_operation_key(request):
        if request.method == "POST" and request.url.path in {
            "/api/v1/purchases/item",
            "/api/v1/purchases/stock",
            "/api/v1/inventory/stocks/transfer",
        }:
            request.headers.setdefault("Idempotency-Key", str(uuid4()))

    transport = ASGITransport(app=app)

    try:
        async with AsyncClient(
            transport=transport,
            base_url="http://test",
            event_hooks={"request": [set_operation_key]},
        ) as client:
            client.headers["Authorization"] = f"Bearer {token}"
            client.test_session_factory = test_session_factory
            yield client
    finally:
        app.dependency_overrides.pop(get_db, None)
