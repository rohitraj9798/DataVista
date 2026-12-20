"""Add tenant-scoped metadata for temporary uploaded objects.

Revision ID: 20261218_0002
Revises: 20261218_0001
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20261218_0002"
down_revision: Union[str, Sequence[str], None] = "20261218_0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_HEX_CHARACTERS_SQL = (
    "'0', '1', '2', '3', '4', '5', '6', '7', '8', '9', "
    "'a', 'b', 'c', 'd', 'e', 'f', 'A', 'B', 'C', 'D', 'E', 'F'"
)


def _hex_string_check(column_name: str, length: int) -> str:
    allowed = f"({column_name} IS NULL OR (length({column_name}) = {length} AND "
    characters = " AND ".join(
        f"substr({column_name}, {position}, 1) IN ({_HEX_CHARACTERS_SQL})"
        for position in range(1, length + 1)
    )
    return f"{allowed}{characters}))"


def _object_key_check() -> str:
    prefix = (
        "'tenants/' || CAST(company_id AS VARCHAR) "
        "|| '/temporary-uploads/'"
    )
    prefix_length = f"length({prefix})"
    characters = " AND ".join(
        "substr(object_key, "
        f"{prefix_length} + {position}, 1) IN ({_HEX_CHARACTERS_SQL})"
        for position in range(1, 33)
    )
    return (
        f"length(object_key) = {prefix_length} + 32 "
        f"AND substr(object_key, 1, {prefix_length}) = {prefix} "
        f"AND {characters}"
    )


def upgrade() -> None:
    op.create_table(
        "stored_objects",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("dataset_import_id", sa.Integer(), nullable=True),
        sa.Column("created_by_user_id", sa.Integer(), nullable=True),
        sa.Column("object_key", sa.String(length=512), nullable=False),
        sa.Column(
            "storage_provider",
            sa.String(length=32),
            server_default="cloudflare_r2",
            nullable=False,
        ),
        sa.Column(
            "purpose",
            sa.String(length=32),
            server_default="temporary_upload",
            nullable=False,
        ),
        sa.Column(
            "lifecycle_status",
            sa.String(length=24),
            server_default="pending",
            nullable=False,
        ),
        sa.Column("original_filename", sa.String(length=255), nullable=True),
        sa.Column("verified_content_type", sa.String(length=127), nullable=True),
        sa.Column("verified_size_bytes", sa.BigInteger(), nullable=True),
        sa.Column("checksum_sha256", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("upload_completed_at", sa.DateTime(), nullable=True),
        sa.Column("import_completed_at", sa.DateTime(), nullable=True),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.CheckConstraint(
            _object_key_check(),
            name="ck_stored_objects_object_key_format",
        ),
        sa.CheckConstraint(
            "storage_provider = 'cloudflare_r2'",
            name="ck_stored_objects_storage_provider",
        ),
        sa.CheckConstraint(
            "purpose = 'temporary_upload'",
            name="ck_stored_objects_purpose",
        ),
        sa.CheckConstraint(
            "lifecycle_status IN "
            "('pending', 'uploaded', 'processing', 'consumed', "
            "'delete_pending', 'deleted', 'failed')",
            name="ck_stored_objects_lifecycle_status",
        ),
        sa.CheckConstraint(
            "verified_size_bytes IS NULL OR verified_size_bytes >= 0",
            name="ck_stored_objects_verified_size",
        ),
        sa.CheckConstraint(
            _hex_string_check("checksum_sha256", 64),
            name="ck_stored_objects_checksum_sha256_hex",
        ),
        sa.CheckConstraint(
            "expires_at > created_at",
            name="ck_stored_objects_expiry_after_creation",
        ),
        sa.CheckConstraint(
            "lifecycle_status NOT IN ('uploaded', 'processing', 'consumed') OR "
            "(upload_completed_at IS NOT NULL AND "
            "verified_content_type IS NOT NULL AND verified_size_bytes IS NOT NULL)",
            name="ck_stored_objects_uploaded_metadata",
        ),
        sa.CheckConstraint(
            "lifecycle_status != 'consumed' OR import_completed_at IS NOT NULL",
            name="ck_stored_objects_consumed_timestamp",
        ),
        sa.CheckConstraint(
            "lifecycle_status != 'deleted' OR deleted_at IS NOT NULL",
            name="ck_stored_objects_deleted_timestamp",
        ),
        sa.ForeignKeyConstraint(
            ["company_id"],
            ["companies.id"],
            name="fk_stored_objects_company",
        ),
        sa.ForeignKeyConstraint(
            ["company_id", "dataset_import_id"],
            ["dataset_imports.company_id", "dataset_imports.id"],
            name="fk_stored_objects_company_dataset",
        ),
        sa.ForeignKeyConstraint(
            ["company_id", "created_by_user_id"],
            ["users.company_id", "users.id"],
            name="fk_stored_objects_company_creator",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("object_key", name="uq_stored_objects_object_key"),
    )
    op.create_index(
        "ix_stored_objects_company_id",
        "stored_objects",
        ["company_id"],
        unique=False,
    )
    op.create_index(
        "ix_stored_objects_dataset_import_id",
        "stored_objects",
        ["dataset_import_id"],
        unique=False,
    )
    op.create_index(
        "ix_stored_objects_created_by_user_id",
        "stored_objects",
        ["created_by_user_id"],
        unique=False,
    )
    op.create_index(
        "ix_stored_objects_lifecycle_expires_at",
        "stored_objects",
        ["lifecycle_status", "expires_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_stored_objects_lifecycle_expires_at",
        table_name="stored_objects",
    )
    op.drop_index(
        "ix_stored_objects_created_by_user_id",
        table_name="stored_objects",
    )
    op.drop_index(
        "ix_stored_objects_dataset_import_id",
        table_name="stored_objects",
    )
    op.drop_index(
        "ix_stored_objects_company_id",
        table_name="stored_objects",
    )
    op.drop_table("stored_objects")
