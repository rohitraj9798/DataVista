"""Add processing lease metadata for temporary uploads.

Revision ID: 20261220_0003
Revises: 20261218_0002
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20261220_0003"
down_revision: Union[str, Sequence[str], None] = "20261218_0002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "stored_objects",
        sa.Column("processing_claim_id", sa.String(length=36), nullable=True),
    )
    op.add_column(
        "stored_objects",
        sa.Column("processing_lease_expires_at", sa.DateTime(), nullable=True),
    )
    op.add_column(
        "stored_objects",
        sa.Column(
            "processing_attempts",
            sa.Integer(),
            server_default="0",
            nullable=False,
        ),
    )
    op.create_index(
        "ix_stored_objects_processing_lease",
        "stored_objects",
        ["lifecycle_status", "processing_lease_expires_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_stored_objects_processing_lease",
        table_name="stored_objects",
    )
    op.drop_column("stored_objects", "processing_attempts")
    op.drop_column("stored_objects", "processing_lease_expires_at")
    op.drop_column("stored_objects", "processing_claim_id")
