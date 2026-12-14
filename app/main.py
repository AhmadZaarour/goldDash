from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from redis.exceptions import RedisError
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.router import api_router
from app.core.config import Settings, settings
from app.core.database import EXPECTED_SCHEMA_REVISION, get_db
from app.core.redis import redis
from app.core.workspace import default_unit, in_workspace


def create_app(config: Settings | None = None) -> FastAPI:
    config = config or settings
    application = FastAPI(title=config.app_name, version=config.app_version)
    application.add_middleware(
        CORSMiddleware,
        allow_origins=config.cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "Idempotency-Key", "X-Business-Unit"],
        expose_headers=["X-Total-Count", "X-Limit", "X-Offset"],
    )

    @application.middleware("http")
    async def workspace_scope(request: Request, call_next):
        mode = config.workspace_mode
        unit = request.headers.get("X-Business-Unit", default_unit(mode))
        if unit not in {"factory", "showroom", "legacy"}:
            return JSONResponse(status_code=400, content={"detail": "Choose Factory or Showroom"})
        if mode != "both" and unit != mode:
            return JSONResponse(status_code=403, content={"detail": "Workspace is disabled"})
        if (
            unit == "legacy"
            and request.method not in {"GET", "HEAD", "OPTIONS"}
            and not request.url.path.startswith(
                ("/api/v1/auth/", "/api/v1/operations/legacy/assign")
            )
        ):
            return JSONResponse(
                status_code=403, content={"detail": "Unassigned history is read-only"}
            )
        with in_workspace(unit, mode=mode):
            return await call_next(request)

    @application.exception_handler(IntegrityError)
    async def integrity_conflict(request: Request, error: IntegrityError):
        return JSONResponse(
            status_code=409,
            content={"detail": "The operation conflicts with existing or referenced data"},
        )

    application.include_router(api_router)

    @application.get("/health")
    async def health_check() -> dict[str, str]:
        return {"status": "ok"}

    @application.get("/ready")
    async def readiness(db: AsyncSession = Depends(get_db)) -> dict[str, str]:
        try:
            revisions = set(await db.scalars(text("SELECT version_num FROM alembic_version")))
            if revisions != {EXPECTED_SCHEMA_REVISION}:
                raise HTTPException(503, "Database schema does not match the application")
            await redis.ping()
        except (SQLAlchemyError, RedisError) as error:
            raise HTTPException(503, "A required service is unavailable") from error
        return {"status": "ready"}

    return application


app = create_app()


def main() -> None:
    import uvicorn

    uvicorn.run("app.main:app")
