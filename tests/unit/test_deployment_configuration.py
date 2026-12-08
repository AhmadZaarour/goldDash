import os
import subprocess
import sys
from pathlib import Path
from secrets import token_hex

from app.core.config import Settings


def runtime_settings():
    return Settings(
        _env_file=None,
        database_url="postgresql+psycopg://example.invalid/shop",
        secret_key=token_hex(32),
    )


def test_runtime_does_not_require_a_test_database(monkeypatch):
    monkeypatch.delenv("TEST_DATABASE_URL", raising=False)
    config = runtime_settings()
    assert config.test_database_url is None


def test_database_pooling_defaults_on_and_can_be_disabled(monkeypatch):
    monkeypatch.delenv("VERCEL", raising=False)
    monkeypatch.delenv("DATABASE_POOLING", raising=False)
    assert runtime_settings().database_pooling is True
    monkeypatch.setenv("DATABASE_POOLING", "false")
    assert runtime_settings().database_pooling is False


def test_vercel_uses_private_blob_and_disables_process_pooling(monkeypatch):
    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.delenv("ITEM_IMAGE_STORAGE", raising=False)
    monkeypatch.delenv("DATABASE_POOLING", raising=False)
    config = runtime_settings()
    assert config.item_image_storage == "vercel_blob"
    assert config.database_pooling is False

    monkeypatch.setenv("ITEM_IMAGE_STORAGE", "local")
    monkeypatch.setenv("DATABASE_POOLING", "true")
    config = runtime_settings()
    assert config.item_image_storage == "local"
    assert config.database_pooling is True


def test_local_image_storage_defaults_to_disk(monkeypatch):
    monkeypatch.delenv("VERCEL", raising=False)
    monkeypatch.delenv("ITEM_IMAGE_STORAGE", raising=False)
    assert runtime_settings().item_image_storage == "local"


def test_development_reset_requires_explicit_enablement(monkeypatch):
    monkeypatch.delenv("APP_ENVIRONMENT", raising=False)
    monkeypatch.delenv("ENABLE_DEV_RESET", raising=False)
    config = runtime_settings()
    assert config.app_environment == "development"
    assert config.enable_dev_reset is False

    monkeypatch.setenv("ENABLE_DEV_RESET", "true")
    assert runtime_settings().enable_dev_reset is True


def test_alembic_offline_accepts_encoded_database_password():
    # The initial revision can emit SQL without contacting a database.
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "2c70f3adcdd5", "--sql"],
        cwd=Path(__file__).resolve().parents[2],
        env={
            **os.environ,
            "DATABASE_URL": "postgresql+asyncpg://example:fixture%40pw@example.invalid/db",
        },
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    assert "CREATE TABLE users" in result.stdout
