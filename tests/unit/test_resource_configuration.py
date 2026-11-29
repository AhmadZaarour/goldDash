import pytest
from psycopg.conninfo import conninfo_to_dict
from sqlalchemy.engine import make_url

from tests.resources import isolated_test_resources, postgres_url_for_database, psycopg_dsn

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


@pytest.mark.parametrize("backend, tls", [("asyncpg", "ssl"), ("psycopg", "sslmode")])
def test_psycopg_dsn_preserves_tls_and_connection_options(backend, tls):
    original = make_url(
        f"postgresql+{backend}://review:fixture%40pw@sandbox.invalid/shop_test"
        f"?{tls}=require&target_session_attrs=read-write"
    )

    options = conninfo_to_dict(psycopg_dsn(original, "postgres"))

    assert options == {
        "user": "review",
        "password": "fixture@pw",
        "dbname": "postgres",
        "host": "sandbox.invalid",
        "sslmode": "require",
        "target_session_attrs": "read-write",
    }
    assert original.query[tls] == "require"


@pytest.mark.parametrize("query_key", ["database", "dbname"])
def test_postgres_url_uses_the_new_scratch_database(query_key):
    original = make_url(TEST_DATABASE).update_query_dict({query_key: "preferred_test"})

    scratch = postgres_url_for_database(original, "scratch_test")

    assert scratch.database == "scratch_test"
    assert query_key not in scratch.query
