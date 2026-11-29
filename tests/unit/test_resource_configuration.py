import pytest

from tests.resources import isolated_test_resources

DATABASE = "postgresql+asyncpg://sandbox.invalid/shop"
TEST_DATABASE = "postgresql+asyncpg://sandbox.invalid/shop_test"
REDIS = "redis://sandbox.invalid/0"
TEST_REDIS = "redis://sandbox.invalid/1"


def test_accepts_dedicated_database_and_redis_selection():
    assert isolated_test_resources(DATABASE, TEST_DATABASE, REDIS, TEST_REDIS) == (
        TEST_DATABASE,
        TEST_REDIS,
        "shop_test",
    )


def test_checks_the_database_name():
    with pytest.raises(RuntimeError, match="test.*name component"):
        isolated_test_resources(
            DATABASE, "postgresql+asyncpg://test.invalid/shop", REDIS, TEST_REDIS
        )


def test_requires_distinct_postgresql_database_names():
    with pytest.raises(RuntimeError, match="different PostgreSQL database name"):
        isolated_test_resources(TEST_DATABASE, TEST_DATABASE, REDIS, TEST_REDIS)


def test_requires_an_explicit_different_redis_database_number():
    for url in ("redis://sandbox.invalid", REDIS):
        with pytest.raises(RuntimeError, match="different Redis database number"):
            isolated_test_resources(DATABASE, TEST_DATABASE, REDIS, url)


def test_requires_explicit_test_resources():
    with pytest.raises(RuntimeError, match="TEST_DATABASE_URL and TEST_REDIS_URL"):
        isolated_test_resources(DATABASE, TEST_DATABASE, REDIS, None)
