"""Record workspace deletions and pending photo cleanup."""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "m12026workspacedeletion"
down_revision = "l12026reconciliationvoid"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "workspace_deletions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("owner_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("backup_reference", sa.String(256), nullable=False),
        sa.Column(
            "deleted_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("pending_photos", JSONB(), nullable=False),
    )


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT 1 FROM workspace_deletions)")):
        raise RuntimeError("Archive workspace deletion records before downgrading")
    op.drop_table("workspace_deletions")
