"""Whole-shop business table selection shared by the two reset actions."""

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import Base
from app.models import User, WorkspaceDeletion


def business_table_names(db: AsyncSession) -> str:
    preparer = db.bind.dialect.identifier_preparer
    preserved = {User.__table__, WorkspaceDeletion.__table__}
    return ", ".join(
        preparer.format_table(table)
        for table in Base.metadata.sorted_tables
        if table not in preserved
    )
