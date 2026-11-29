import asyncio
import getpass
import sys

from pydantic import ValidationError
from sqlalchemy.dialects.postgresql import insert

from app.core.database import AsyncSessionLocal
from app.core.security import hash_password
from app.models.user import User, UserRole, workspace_for_role
from app.schemas.user import UserCreate


async def create_admin(data: UserCreate) -> bool:
    async with AsyncSessionLocal() as db:
        admin_id = await db.scalar(
            insert(User)
            .values(
                email=data.email,
                username=data.username,
                password_hash=hash_password(data.password),
                role=UserRole.ADMIN,
                workspace_access=workspace_for_role(UserRole.ADMIN),
                is_active=True,
            )
            .on_conflict_do_nothing()
            .returning(User.id)
        )
        if admin_id is None:
            return False
        await db.commit()
        return True


def main() -> int:
    try:
        email = input("Admin email: ").strip().lower()
        username = input("Admin username: ").strip()
        password = getpass.getpass("Admin password: ")
        confirm_password = getpass.getpass("Confirm password: ")
    except (EOFError, KeyboardInterrupt):
        print("Administrator creation canceled.", file=sys.stderr)
        return 1

    if password != confirm_password:
        print("Passwords do not match.", file=sys.stderr)
        return 1

    try:
        data = UserCreate(
            email=email,
            username=username,
            password=password,
            role=UserRole.ADMIN,
        )
    except ValidationError as exc:
        for error in exc.errors(include_input=False, include_url=False, include_context=False):
            print(f"Invalid {error['loc'][0]}. {error['msg']}", file=sys.stderr)
        return 1

    if not asyncio.run(create_admin(data)):
        print("A user with this email or username already exists.", file=sys.stderr)
        return 1
    print(f"Admin user '{data.username}' created successfully.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
