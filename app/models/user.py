from datetime import datetime
from enum import StrEnum

from sqlalchemy import DateTime, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.core.workspace import workspace_mode


class UserRole(StrEnum):
    ADMIN = "admin"
    EMPLOYEE = "employee"
    CASHIER = "cashier"


def workspace_for_role(role: UserRole | str) -> str:
    return {
        UserRole.ADMIN: "both",
        UserRole.EMPLOYEE: "factory",
        UserRole.CASHIER: "showroom",
    }[role]


def enabled_roles() -> set[UserRole]:
    mode = workspace_mode()
    return {
        role
        for role in UserRole
        if role == UserRole.ADMIN or mode == "both" or workspace_for_role(role) == mode
    }


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(
        primary_key=True,
    )

    email: Mapped[str] = mapped_column(
        String(255),
        unique=True,
        index=True,
        nullable=False,
    )

    username: Mapped[str] = mapped_column(
        String(50),
        unique=True,
        index=True,
        nullable=False,
    )

    password_hash: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
    )

    role: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
        default=UserRole.EMPLOYEE,
    )

    workspace_access: Mapped[str] = mapped_column(
        String(20), nullable=False, default="showroom", server_default="showroom"
    )

    is_active: Mapped[bool] = mapped_column(
        default=True,
        nullable=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
