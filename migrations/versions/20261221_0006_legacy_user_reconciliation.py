"""Track explicit mappings from legacy users to active users.

Revision ID: 20261221_0006
Revises: 20261221_0005
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20261221_0006"
down_revision: Union[str, Sequence[str], None] = "20261221_0005"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "legacy_user_reconciliation",
        sa.Column("source_table", sa.String(length=64), nullable=False),
        sa.Column("source_user_id", sa.Integer(), nullable=False),
        sa.Column("target_user_id", sa.Integer(), nullable=False),
        sa.Column("resolution_state", sa.String(length=32), nullable=False),
        sa.Column("migration_revision", sa.String(length=80), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "source_table = 'user'",
            name="ck_legacy_user_reconciliation_source_table",
        ),
        sa.CheckConstraint(
            "resolution_state IN ('copied', 'manually_reconciled')",
            name="ck_legacy_user_reconciliation_resolution_state",
        ),
        sa.PrimaryKeyConstraint(
            "source_table",
            "source_user_id",
            name="pk_legacy_user_reconciliation",
        ),
        sa.UniqueConstraint(
            "target_user_id",
            name="uq_legacy_user_reconciliation_target_user_id",
        ),
        sa.ForeignKeyConstraint(
            ["target_user_id"],
            ["users.id"],
            name="fk_legacy_user_reconciliation_target_user",
            ondelete="RESTRICT",
        ),
    )


def downgrade() -> None:
    has_mappings = op.get_bind().execute(
        sa.text("SELECT 1 FROM legacy_user_reconciliation LIMIT 1")
    ).first()
    if has_mappings is not None:
        raise RuntimeError(
            "Cannot drop legacy user reconciliation mappings during downgrade. "
            "Export and review the mappings before retrying."
        )
    op.drop_table("legacy_user_reconciliation")
