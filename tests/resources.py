"""Validate disposable resource settings before tests clear anything."""

import re

from redis.asyncio.connection import parse_url
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError


def postgres_database(url: str, setting: str) -> str:
    try:
        parsed = make_url(url)
    except (ArgumentError, ValueError):
        raise RuntimeError(f"{setting} must contain a valid PostgreSQL URL.") from None
    database = parsed.query.get("database", parsed.database)
    if parsed.get_backend_name() != "postgresql" or not isinstance(database, str) or not database:
        raise RuntimeError(f"{setting} must specify a PostgreSQL database name.")
    return database


def postgres_url_for_database(url: URL, database: str) -> URL:
    return url.difference_update_query(("database", "dbname")).set(database=database)


def psycopg_dsn(url: URL, database: str) -> str:
    url = postgres_url_for_database(url, database)
    if url.drivername == "postgresql+asyncpg" and "ssl" in url.query:
        sslmode = url.query.get("sslmode", url.query["ssl"])
        url = url.difference_update_query(("ssl",)).update_query_dict({"sslmode": sslmode})
    return url.set(drivername="postgresql").render_as_string(hide_password=False)


def isolated_test_resources(
    database_url: str,
    test_database_url: str | None,
    redis_url: str,
    test_redis_url: str | None,
) -> tuple[str, str, str]:
    if not test_database_url or not test_redis_url:
        raise RuntimeError("Set TEST_DATABASE_URL and TEST_REDIS_URL to disposable resources.")

    database = postgres_database(database_url, "DATABASE_URL")
    test_database = postgres_database(test_database_url, "TEST_DATABASE_URL")
    if "test" not in re.split(r"[^a-z0-9]+", test_database.lower()):
        raise RuntimeError("Use a separate PostgreSQL database with 'test' as a name component.")
    if test_database.casefold() == database.casefold():
        raise RuntimeError("TEST_DATABASE_URL must use a different PostgreSQL database name.")

    try:
        redis_database = parse_url(redis_url).get("db", 0)
        test_redis_database = parse_url(test_redis_url).get("db")
    except ValueError:
        raise RuntimeError("REDIS_URL and TEST_REDIS_URL must contain valid Redis URLs.") from None
    # Host aliases and proxies can identify the same server. Distinct logical
    # database numbers keep FLUSHDB scoped to the test database in that case.
    if (
        test_redis_database is None
        or test_redis_database < 0
        or test_redis_database == redis_database
    ):
        raise RuntimeError("TEST_REDIS_URL must select a different Redis database number.")

    return test_database_url, test_redis_url, test_database
