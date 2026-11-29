from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from sqlalchemy import select

from app import cli
from app.core.security import verify_password
from app.models.user import User, UserRole
from app.schemas.user import UserCreate

TEST_PASSWORD = uuid4().hex


def enter_credentials(monkeypatch, email, username, confirmation=TEST_PASSWORD):
    monkeypatch.setattr("builtins.input", Mock(side_effect=[email, username]))
    monkeypatch.setattr(cli.getpass, "getpass", Mock(side_effect=[TEST_PASSWORD, confirmation]))


def test_bootstrap_validates_input_before_opening_database(monkeypatch, capsys):
    enter_credentials(monkeypatch, "invalid-email", "review-admin")
    open_database = Mock()
    monkeypatch.setattr(cli, "AsyncSessionLocal", open_database)

    assert cli.main() == 1
    open_database.assert_not_called()
    error = capsys.readouterr().err
    assert "Invalid email" in error
    assert TEST_PASSWORD not in error

    enter_credentials(monkeypatch, "review@example.com", "review-admin", "different-password")
    assert cli.main() == 1
    open_database.assert_not_called()
    assert "Passwords do not match." in capsys.readouterr().err


@pytest.mark.parametrize("created", [True, False])
def test_bootstrap_command_reports_creation_result(monkeypatch, capsys, created):
    enter_credentials(monkeypatch, " REVIEW@EXAMPLE.COM ", " review-admin ")
    store_admin = AsyncMock(return_value=created)
    monkeypatch.setattr(cli, "create_admin", store_admin)

    assert cli.main() == (0 if created else 1)
    store_admin.assert_awaited_once()
    (admin,) = store_admin.await_args.args
    assert admin.email == "review@example.com"
    assert admin.username == "review-admin"
    output = capsys.readouterr()
    if created:
        assert "Admin user 'review-admin' created successfully." in output.out
    else:
        assert "A user with this email or username already exists." in output.err


@pytest.mark.asyncio(loop_scope="session")
async def test_bootstrap_creates_admin_and_rejects_duplicates(monkeypatch, test_session_factory):
    monkeypatch.setattr(cli, "AsyncSessionLocal", test_session_factory)
    data = UserCreate(email="review@example.com", username="review-admin", password=TEST_PASSWORD)

    assert await cli.create_admin(data)

    for email, username in [
        ("review@example.com", "different-admin"),
        ("other@example.com", "review-admin"),
    ]:
        duplicate = UserCreate(email=email, username=username, password=TEST_PASSWORD)
        assert not await cli.create_admin(duplicate)

    async with test_session_factory() as db:
        (user,) = (await db.scalars(select(User))).all()
        assert user.email == "review@example.com"
        assert user.username == "review-admin"
        assert user.role == UserRole.ADMIN
        assert user.workspace_access == "both"
        assert user.is_active
        assert verify_password(TEST_PASSWORD, user.password_hash)
