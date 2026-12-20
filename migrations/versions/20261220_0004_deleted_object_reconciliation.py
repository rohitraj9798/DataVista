"""Track final cleanup of objects after PUT URLs expire.

Revision ID: 20261220_0004
Revises: 20261220_0003
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20261220_0004"
down_revision: Union[str, Sequence[str], None] = "20261220_0003"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "stored_objects",
        sa.Column("cleanup_reconciled_at", sa.DateTime(), nullable=True),
    )
    op.create_index(
        "ix_stored_objects_cleanup_reconciliation",
        "stored_objects",
        ["lifecycle_status", "cleanup_reconciled_at", "deleted_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_stored_objects_cleanup_reconciliation",
        table_name="stored_objects",
    )
    op.drop_column("stored_objects", "cleanup_reconciled_at")
