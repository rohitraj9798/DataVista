"""Enforce normalized global uniqueness for user email addresses.

Revision ID: 20261221_0005
Revises: 20261220_0004
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20261221_0005"
down_revision: Union[str, Sequence[str], None] = "20261220_0004"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    duplicate = op.get_bind().execute(
        sa.text(
            "SELECT lower(btrim(email)) AS normalized_email "
            "FROM users "
            "WHERE email IS NOT NULL "
            "GROUP BY lower(btrim(email)) "
            "HAVING COUNT(*) > 1 "
            "LIMIT 1"
        )
    ).first()
    if duplicate is not None:
        raise RuntimeError(
            "Cannot add normalized user email uniqueness because duplicate "
            "normalized email addresses exist. Reconcile them explicitly "
            "before retrying."
        )

    op.drop_index("ix_users_email", table_name="users")
    op.execute(
        "CREATE UNIQUE INDEX ix_users_email "
        "ON users (lower(btrim(email)))"
    )


def downgrade() -> None:
    exact_duplicate = op.get_bind().execute(
        sa.text(
            "SELECT email "
            "FROM users "
            "WHERE email IS NOT NULL "
            "GROUP BY email "
            "HAVING COUNT(*) > 1 "
            "LIMIT 1"
        )
    ).first()
    if exact_duplicate is not None:
        raise RuntimeError(
            "Cannot restore the exact-email index because duplicate email "
            "addresses exist. Reconcile them explicitly before retrying."
        )

    op.drop_index("ix_users_email", table_name="users")
    op.create_index(
        "ix_users_email",
        "users",
        ["email"],
        unique=True,
    )
