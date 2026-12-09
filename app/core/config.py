import os
from functools import lru_cache
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "Gold Shop API"
    app_version: str = "0.1.0"
    debug: bool = False
    app_environment: Literal["development", "test", "production"] = "development"
    enable_dev_reset: bool = False
    workspace_delete_owner_id: int | None = Field(default=None, gt=0)
    report_timezone: str = "Asia/Beirut"

    @field_validator("report_timezone")
    @classmethod
    def valid_report_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as error:
            raise ValueError("REPORT_TIMEZONE must be an IANA timezone") from error
        return value

    item_image_dir: str = "var/item-images"
    item_image_storage: Literal["local", "vercel_blob"] = Field(
        default_factory=lambda: "vercel_blob" if os.environ.get("VERCEL") == "1" else "local"
    )
    database_pooling: bool = Field(default_factory=lambda: os.environ.get("VERCEL") != "1")
    cors_origins: list[str] = []

    database_url: str
    test_database_url: str | None = None

    redis_url: str = "redis://localhost:6379/0"
    test_redis_url: str | None = None

    algorithm: str = "HS256"

    secret_key: str
    access_token_expire_minutes: int = 30
    refresh_token_expire_days: int = 7

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
