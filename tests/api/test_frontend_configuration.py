from pathlib import Path

import pytest
from alembic.script import ScriptDirectory
from httpx import ASGITransport, AsyncClient
from redis.exceptions import RedisError

from app.core.config import settings
from app.main import create_app

pytestmark = pytest.mark.asyncio(loop_scope="session")
MIGRATIONS = Path(__file__).resolve().parents[2] / "alembic"


async def test_cors_allows_only_configured_origins_and_exposes_pagination():
    application = create_app(
        settings.model_copy(update={"cors_origins": ["http://localhost:5173"]})
    )
    async with AsyncClient(
        transport=ASGITransport(app=application), base_url="http://test"
    ) as client:
        allowed = await client.options(
            "/api/v1/inventory/items",
            headers={
                "Origin": "http://localhost:5173",
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "authorization,idempotency-key",
            },
        )
        assert allowed.status_code == 200
        assert allowed.headers["access-control-allow-origin"] == "http://localhost:5173"
        blocked = await client.options(
            "/api/v1/inventory/items",
            headers={
                "Origin": "https://unconfigured.example",
                "Access-Control-Request-Method": "GET",
            },
        )
        assert blocked.status_code == 400
        assert "access-control-allow-origin" not in blocked.headers
        health = await client.get("/health", headers={"Origin": "http://localhost:5173"})
        assert health.json() == {"status": "ok"}
        assert "X-Total-Count" in health.headers["access-control-expose-headers"]
        put = await client.options(
            "/api/v1/gold-price/settings",
            headers={
                "Origin": "http://localhost:5173",
                "Access-Control-Request-Method": "PUT",
                "Access-Control-Request-Headers": "authorization,content-type,x-business-unit",
            },
        )
        assert put.status_code == 200
        assert put.headers["access-control-allow-origin"] == "http://localhost:5173"


async def test_readiness_requires_current_migration(client, monkeypatch):
    import app.main

    migrations = ScriptDirectory(str(MIGRATIONS))
    assert app.main.EXPECTED_SCHEMA_REVISION == migrations.get_current_head()
    assert (await client.get("/ready")).json() == {"status": "ready"}

    monkeypatch.setattr(app.main, "EXPECTED_SCHEMA_REVISION", "another-revision")
    response = await client.get("/ready")
    assert response.status_code == 503
    assert response.json() == {"detail": "Database schema does not match the application"}


async def test_readiness_detects_redis_failure(client, monkeypatch):
    import app.main

    async def unavailable():
        raise RedisError("internal details must not be exposed")

    monkeypatch.setattr(app.main.redis, "ping", unavailable)
    response = await client.get("/ready")
    assert response.status_code == 503
    assert response.json() == {"detail": "A required service is unavailable"}


async def test_openapi_operation_ids_are_unique_and_retired_books_deprecated(client):
    schema = (await client.get("/openapi.json")).json()
    ids = []
    for path, operations in schema["paths"].items():
        for operation in operations.values():
            if isinstance(operation, dict) and "operationId" in operation:
                ids.append(operation["operationId"])
                if "Book" in path:
                    assert operation["deprecated"] is True
    assert len(ids) == len(set(ids))
