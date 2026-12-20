"""Versioned, additive migrations for existing DataVista databases."""

from sqlalchemy import MetaData, Table, insert, inspect, literal, select, text
from sqlalchemy.schema import (
    CheckConstraint,
    CreateIndex,
    CreateTable,
    ForeignKeyConstraint,
    UniqueConstraint,
)

from .extensions import db

_REVISION = "20261214_saas_tenant_foundation"
_INTEGRITY_REVISION = "20261215_tenant_integrity_constraints"
_OBJECT_METADATA_REVISION = "20261218_temporary_object_metadata"
_OBJECT_PROCESSING_REVISION = "20261220_temporary_object_processing"
_OBJECT_RECONCILIATION_REVISION = "20261220_temporary_object_reconciliation"
_ADDITIONAL_TENANT_TABLES = ("stored_objects",)
_TENANT_TABLES = (
    "users",
    "customers",
    "products",
    "sellers",
    "orders",
    "order_items",
    "payments",
    "reviews",
    "dataset_imports",
    "imported_sales",
    "company_invites",
    "subscriptions",
    "audit_logs",
    "scheduled_reports",
    "error_events",
)
_LEGACY_DATA_TABLES = (
    "users",
    "customers",
    "products",
    "sellers",
    "orders",
    "order_items",
    "payments",
    "reviews",
    "dataset_imports",
    "imported_sales",
)
_ROLES = "'admin', 'business_owner', 'data_analyst', 'viewer'"
_BUSINESS_RELATIONSHIPS = (
    ("orders", "customer_id", "customers", "id"),
    ("order_items", "order_id", "orders", "id"),
    ("order_items", "product_id", "products", "id"),
    ("order_items", "seller_id", "sellers", "id"),
    ("payments", "order_id", "orders", "id"),
    ("reviews", "order_id", "orders", "id"),
    ("imported_sales", "dataset_import_id", "dataset_imports", "id"),
    ("stored_objects", "dataset_import_id", "dataset_imports", "id"),
    ("stored_objects", "created_by_user_id", "users", "id"),
    ("scheduled_reports", "dataset_import_id", "dataset_imports", "id"),
    ("company_invites", "invited_by_user_id", "users", "id"),
    ("audit_logs", "actor_user_id", "users", "id"),
    ("error_events", "actor_user_id", "users", "id"),
)
_REQUIRED_RELATIONSHIPS = (
    ("orders", "customer_id"),
    ("order_items", "order_id"),
    ("payments", "order_id"),
    ("reviews", "order_id"),
    ("imported_sales", "dataset_import_id"),
    ("scheduled_reports", "dataset_import_id"),
    ("company_invites", "invited_by_user_id"),
)
_EXPECTED_UNIQUES = {
    "companies": (("slug",),),
    "users": (("email",),),
    "customers": (("external_id",),),
    "products": (("external_id",),),
    "sellers": (("external_id",),),
    "orders": (("external_id",),),
    "reviews": (("external_id",),),
    "company_invites": (("token_hash",), ("company_id", "email")),
    "subscriptions": (
        ("company_id",),
        ("provider_customer_id",),
        ("provider_subscription_id",),
    ),
    "order_items": (("order_id", "item_number"),),
    "payments": (("order_id", "sequence"),),
    "imported_sales": (("dataset_import_id", "source_row"),),
    "stored_objects": (("object_key",),),
    "scheduled_reports": (
        ("company_id", "dataset_import_id", "cadence", "period_start"),
    ),
}


def _quote(identifier):
    return '"' + identifier.replace('"', '""') + '"'


def _table_count(connection, table_name):
    return int(
        connection.exec_driver_sql(
            f"SELECT COUNT(*) FROM {_quote(table_name)}"
        ).scalar_one()
    )


def _assert_unambiguous_legacy_ownership(connection, tables):
    if "companies" not in tables:
        raise RuntimeError(
            "Tenant migration refused: companies table is missing; legacy ownership "
            "cannot be established safely."
        )

    unassigned_tables = []
    assigned_company_ids = set()
    for table_name in _TENANT_TABLES:
        if table_name not in tables:
            continue
        columns = _column_names(connection, table_name)
        row_count = _table_count(connection, table_name)
        if not row_count:
            continue
        if "company_id" not in columns:
            unassigned_tables.append(table_name)
            continue
        rows = connection.exec_driver_sql(
            f"SELECT company_id FROM {_quote(table_name)}"
        )
        for row in rows:
            if row[0] is None:
                unassigned_tables.append(table_name)
            else:
                assigned_company_ids.add(int(row[0]))

    if "user" in tables and _table_count(connection, "user"):
        active_users = (
            _table_count(connection, "users") if "users" in tables else 0
        )
        if active_users == 0:
            unassigned_tables.append("user")

    if not unassigned_tables:
        return

    companies = connection.exec_driver_sql(
        "SELECT id, slug FROM companies ORDER BY id"
    ).fetchall()
    if not companies and not assigned_company_ids:
        return
    if (
        len(companies) == 1
        and companies[0][1] == "legacy-workspace"
        and assigned_company_ids.issubset({int(companies[0][0])})
    ):
        return

    raise RuntimeError(
        "Tenant migration refused: ownership is ambiguous for unassigned rows in "
        f"{sorted(set(unassigned_tables))}; no records were assigned."
    )


def _sqlite_unique_groups(connection, table_name):
    groups = {}
    for index in connection.exec_driver_sql(
        f"PRAGMA index_list({_quote(table_name)})"
    ):
        if not index[2]:
            continue
        index_name = index[1]
        columns = tuple(
            row[2]
            for row in connection.exec_driver_sql(
                f"PRAGMA index_info({_quote(index_name)})"
            )
        )
        groups.setdefault(columns, []).append(
            {
                "name": index_name,
                "sql": connection.exec_driver_sql(
                    "SELECT sql FROM sqlite_master WHERE type='index' AND name=?",
                    (index_name,),
                ).scalar_one_or_none(),
            }
        )
    return groups


def _integrity_migration_preflight(connection, tables):
    issues = []
    for table_name in (*_TENANT_TABLES, *_ADDITIONAL_TENANT_TABLES):
        if table_name not in tables:
            if table_name in _ADDITIONAL_TENANT_TABLES:
                continue
            issues.append(f"missing tenant table {table_name}")
            continue
        columns = _column_names(connection, table_name)
        if "company_id" not in columns:
            issues.append(f"missing {table_name}.company_id")
            continue
        null_count = connection.exec_driver_sql(
            f"SELECT COUNT(*) FROM {_quote(table_name)} WHERE company_id IS NULL"
        ).scalar_one()
        if null_count:
            issues.append(f"{table_name}.company_id has {null_count} NULL row(s)")
        invalid_company_count = connection.exec_driver_sql(
            f"SELECT COUNT(*) FROM {_quote(table_name)} AS child "
            "LEFT JOIN companies AS parent ON parent.id=child.company_id "
            "WHERE child.company_id IS NOT NULL AND parent.id IS NULL"
        ).scalar_one()
        if invalid_company_count:
            issues.append(
                f"{table_name}.company_id has {invalid_company_count} invalid reference(s)"
            )

    for child, child_column, parent, parent_column in _BUSINESS_RELATIONSHIPS:
        if child in _ADDITIONAL_TENANT_TABLES and child not in tables:
            continue
        if child not in tables or parent not in tables:
            issues.append(f"missing relationship table for {child}.{child_column}")
            continue
        child_columns = _column_names(connection, child)
        parent_columns = _column_names(connection, parent)
        if child_column not in child_columns or parent_column not in parent_columns:
            issues.append(f"missing relationship column for {child}.{child_column}")
            continue
        orphan_count = connection.exec_driver_sql(
            f"SELECT COUNT(*) FROM {_quote(child)} AS child "
            f"LEFT JOIN {_quote(parent)} AS parent "
            f"ON parent.{_quote(parent_column)}=child.{_quote(child_column)} "
            f"WHERE child.{_quote(child_column)} IS NOT NULL "
            f"AND parent.{_quote(parent_column)} IS NULL"
        ).scalar_one()
        if orphan_count:
            issues.append(
                f"{child}.{child_column} has {orphan_count} orphan reference(s)"
            )
        cross_tenant_count = connection.exec_driver_sql(
            f"SELECT COUNT(*) FROM {_quote(child)} AS child "
            f"JOIN {_quote(parent)} AS parent "
            f"ON parent.{_quote(parent_column)}=child.{_quote(child_column)} "
            f"WHERE child.{_quote(child_column)} IS NOT NULL "
            "AND child.company_id IS NOT NULL AND parent.company_id IS NOT NULL "
            "AND child.company_id != parent.company_id"
        ).scalar_one()
        if cross_tenant_count:
            issues.append(
                f"{child}.{child_column} has {cross_tenant_count} cross-tenant reference(s)"
            )

    for table_name, column_name in _REQUIRED_RELATIONSHIPS:
        if table_name in tables and column_name in _column_names(connection, table_name):
            null_count = connection.exec_driver_sql(
                f"SELECT COUNT(*) FROM {_quote(table_name)} "
                f"WHERE {_quote(column_name)} IS NULL"
            ).scalar_one()
            if null_count:
                issues.append(
                    f"{table_name}.{column_name} has {null_count} required NULL value(s)"
                )

    for table_name, groups in _EXPECTED_UNIQUES.items():
        if table_name not in tables:
            continue
        columns = _column_names(connection, table_name)
        for group in groups:
            if not set(group).issubset(columns):
                issues.append(f"missing identifier columns for {table_name}{group}")
                continue
            where = " AND ".join(f"{_quote(column)} IS NOT NULL" for column in group)
            grouped_columns = ", ".join(_quote(column) for column in group)
            duplicate_count = connection.exec_driver_sql(
                f"SELECT COUNT(*) FROM (SELECT 1 FROM {_quote(table_name)} "
                f"WHERE {where} GROUP BY {grouped_columns} HAVING COUNT(*) > 1)"
            ).scalar_one()
            if duplicate_count:
                issues.append(
                    f"{table_name}{group} has {duplicate_count} duplicate group(s)"
                )

    integrity = [
        row[0] for row in connection.exec_driver_sql("PRAGMA integrity_check")
    ]
    if integrity != ["ok"]:
        issues.append("SQLite integrity_check failed")
    if issues:
        raise RuntimeError(
            "P0.3 migration refused by read-only data preflight: "
            + "; ".join(issues)
        )


def _model_unique_groups(table):
    groups = {
        tuple(column.name for column in constraint.columns)
        for constraint in table.constraints
        if isinstance(constraint, UniqueConstraint)
    }
    groups.update(
        tuple(column.name for column in index.columns)
        for index in table.indexes
        if index.unique
    )
    return groups


def _capture_rebuild_objects(connection, table_name, model_table):
    model_index_names = {index.name for index in model_table.indexes}
    indexes = []
    for row in connection.exec_driver_sql(
        "SELECT name, sql FROM sqlite_master "
        "WHERE type='index' AND tbl_name=? AND sql IS NOT NULL",
        (table_name,),
    ):
        if row[0] not in model_index_names:
            indexes.append(row[1])

    triggers = [
        row[0]
        for row in connection.exec_driver_sql(
            "SELECT sql FROM sqlite_master "
            "WHERE type='trigger' AND tbl_name=? AND sql IS NOT NULL ORDER BY name",
            (table_name,),
        )
    ]

    model_unique_groups = _model_unique_groups(model_table)
    extra_auto_unique_groups = []
    for columns, indexes_for_group in _sqlite_unique_groups(connection, table_name).items():
        if columns not in model_unique_groups and all(
            index["sql"] is None for index in indexes_for_group
        ):
            extra_auto_unique_groups.append(columns)
    expected_checks = {
        constraint.name: " ".join(str(constraint.sqltext).lower().split())
        for constraint in model_table.constraints
        if isinstance(constraint, CheckConstraint)
    }
    extra_checks = []
    for check in inspect(connection).get_check_constraints(table_name):
        normalized_sql = " ".join(check["sqltext"].lower().split())
        if expected_checks.get(check.get("name")) == normalized_sql:
            continue
        if check.get("name") in expected_checks:
            raise RuntimeError(
                f"P0.3 migration refused: check constraint {check['name']} on "
                f"{table_name} differs from its model definition."
            )
        extra_checks.append(check)

    expected_foreign_keys = {
        (foreign_key.parent.name, foreign_key.column.table.name, foreign_key.column.name)
        for foreign_key in model_table.foreign_keys
    }
    extra_foreign_keys = []
    for foreign_key in inspect(connection).get_foreign_keys(table_name):
        pairs = {
            (source, foreign_key["referred_table"], target)
            for source, target in zip(
                foreign_key["constrained_columns"], foreign_key["referred_columns"]
            )
        }
        if pairs.issubset(expected_foreign_keys):
            continue
        if foreign_key.get("referred_schema"):
            raise RuntimeError(
                f"P0.3 migration refused: foreign key on {table_name} references "
                "an external schema that cannot be rebuilt safely."
            )
        extra_foreign_keys.append(foreign_key)
    return indexes, triggers, extra_auto_unique_groups, extra_checks, extra_foreign_keys


def _assert_rebuild_schema_is_supported(connection, table_name, model_table):
    actual_columns = _column_names(connection, table_name)
    expected_columns = set(model_table.columns.keys())
    if actual_columns != expected_columns:
        raise RuntimeError(
            f"P0.3 migration refused: {table_name} columns differ from the model "
            f"(missing={sorted(expected_columns - actual_columns)}, "
            f"extra={sorted(actual_columns - expected_columns)})."
        )

    expected_foreign_columns = {
        (foreign_key.parent.name, foreign_key.column.table.name, foreign_key.column.name)
        for foreign_key in model_table.foreign_keys
    }
    expected_foreign_columns.update(
        (column, parent, target)
        for child, column, parent, target in _BUSINESS_RELATIONSHIPS
        if child == table_name
    )
    expected_foreign_columns.update(
        ("company_id", "companies", "id")
        for tenant_table in (_TENANT_TABLES if table_name in _TENANT_TABLES else ())
        if tenant_table == table_name
    )
    for foreign_key in inspect(connection).get_foreign_keys(table_name):
        pairs = {
            (source, foreign_key["referred_table"], target)
            for source, target in zip(
                foreign_key["constrained_columns"], foreign_key["referred_columns"]
            )
        }
        if pairs.issubset(expected_foreign_columns):
            continue
        if foreign_key.get("referred_schema"):
            raise RuntimeError(
                f"P0.3 migration refused: foreign key on {table_name} references "
                "an external schema that cannot be rebuilt safely."
            )


def _rebuild_tenant_tables(connection):
    from . import models  # noqa: F401

    metadata = db.Model.metadata
    captured_objects = {}
    row_counts = {}
    shadows = []
    for table_name in _TENANT_TABLES:
        model_table = metadata.tables[table_name]
        _assert_rebuild_schema_is_supported(connection, table_name, model_table)
        captured_objects[table_name] = _capture_rebuild_objects(
            connection, table_name, model_table
        )
        row_counts[table_name] = _table_count(connection, table_name)

    temporary_tables = {}
    try:
        for table_name in _TENANT_TABLES:
            model_table = metadata.tables[table_name]
            shadow_name = f"{table_name}__p03_new"
            shadow_table = model_table.to_metadata(metadata, name=shadow_name)
            shadows.append(shadow_table)
            temporary_tables[table_name] = shadow_table
            _, _, extra_unique_groups, extra_checks, extra_foreign_keys = (
                captured_objects[table_name]
            )
            for check in extra_checks:
                shadow_table.append_constraint(
                    CheckConstraint(check["sqltext"], name=check.get("name"))
                )
            for foreign_key in extra_foreign_keys:
                options = foreign_key.get("options") or {}
                kwargs = {
                    key: options[key]
                    for key in ("ondelete", "onupdate", "deferrable", "initially", "match")
                    if key in options
                }
                referred = [
                    f"{foreign_key['referred_table']}.{column}"
                    for column in foreign_key["referred_columns"]
                ]
                shadow_table.append_constraint(
                    db.ForeignKeyConstraint(
                        foreign_key["constrained_columns"],
                        referred,
                        name=foreign_key.get("name"),
                        **kwargs,
                    )
                )
            for index_number, unique_group in enumerate(extra_unique_groups):
                shadow_table.append_constraint(
                    UniqueConstraint(
                        *unique_group,
                        name=f"uq_p03_preserved_{table_name}_{index_number}",
                    )
                )
            connection.exec_driver_sql(
                str(CreateTable(shadow_table).compile(dialect=connection.dialect))
            )
            columns = ", ".join(
                _quote(column) for column in model_table.columns.keys()
            )
            connection.exec_driver_sql(
                f"INSERT INTO {_quote(shadow_name)} ({columns}) "
                f"SELECT {columns} FROM {_quote(table_name)}"
            )
            difference_count = connection.exec_driver_sql(
                f"SELECT COUNT(*) FROM ("
                f"SELECT {columns} FROM {_quote(table_name)} "
                f"EXCEPT SELECT {columns} FROM {_quote(shadow_name)})"
            ).scalar_one()
            reverse_difference_count = connection.exec_driver_sql(
                f"SELECT COUNT(*) FROM ("
                f"SELECT {columns} FROM {_quote(shadow_name)} "
                f"EXCEPT SELECT {columns} FROM {_quote(table_name)})"
            ).scalar_one()
            if difference_count or reverse_difference_count:
                raise RuntimeError(
                    f"P0.3 migration refused: copied rows differ for {table_name}."
                )

        for table_name in _TENANT_TABLES:
            shadow_name = temporary_tables[table_name].name
            connection.exec_driver_sql(f"DROP TABLE {_quote(table_name)}")
            connection.exec_driver_sql(
                f"ALTER TABLE {_quote(shadow_name)} RENAME TO {_quote(table_name)}"
            )

        for table_name in _TENANT_TABLES:
            model_table = metadata.tables[table_name]
            for index in model_table.indexes:
                connection.exec_driver_sql(
                    str(CreateIndex(index).compile(dialect=connection.dialect))
                )
            extra_indexes, triggers, _, _, _ = captured_objects[table_name]
            for index_sql in extra_indexes:
                connection.exec_driver_sql(index_sql)
            for trigger_sql in triggers:
                connection.exec_driver_sql(trigger_sql)

        for table_name, before_count in row_counts.items():
            after_count = _table_count(connection, table_name)
            if after_count != before_count:
                raise RuntimeError(
                    f"P0.3 migration refused: {table_name} row count changed "
                    f"from {before_count} to {after_count}."
                )
    finally:
        for shadow_table in shadows:
            metadata.remove(shadow_table)


def _column_names(connection, table_name):
    return {column["name"] for column in inspect(connection).get_columns(table_name)}


def _create_legacy_company(connection):
    row = connection.execute(
        text("SELECT id FROM companies WHERE slug = 'legacy-workspace'")
    ).first()
    if row:
        return int(row.id)
    return int(
        connection.execute(
            text(
                "INSERT INTO companies (name, slug, is_active, created_at) "
                "VALUES ('Legacy DataVista Workspace', 'legacy-workspace', 1, CURRENT_TIMESTAMP)"
            )
        ).lastrowid
    )


def _has_legacy_rows(connection, tables):
    for table_name in (*_LEGACY_DATA_TABLES, "user"):
        if table_name in tables:
            count = connection.execute(
                text(f'SELECT COUNT(*) FROM "{table_name}"')
            ).scalar_one()
            if count:
                return True
    return False


def _copy_legacy_users(connection, legacy_company_id, tables):
    if "user" not in tables or "users" not in tables or not legacy_company_id:
        return
    from .models import User

    active_user_count = connection.exec_driver_sql(
        "SELECT COUNT(*) FROM users"
    ).scalar_one()
    if active_user_count:
        return
    legacy_users = Table("user", MetaData(), autoload_with=connection)
    connection.execute(
        insert(User.__table__).from_select(
            ["id", "name", "email", "password_hash", "company_id"],
            select(
                legacy_users.c.id,
                legacy_users.c.name,
                legacy_users.c.email,
                legacy_users.c.password_hash,
                literal(legacy_company_id),
            ),
        )
    )


def _rebuild_sqlite_users(connection, legacy_company_id):
    columns = _column_names(connection, "users")
    company_expr = (
        f"COALESCE(company_id, {legacy_company_id})"
        if "company_id" in columns and legacy_company_id
        else ("company_id" if "company_id" in columns else str(legacy_company_id or "NULL"))
    )
    active_expr = "is_active" if "is_active" in columns else "1"
    created_expr = (
        "COALESCE(created_at, CURRENT_TIMESTAMP)"
        if "created_at" in columns
        else "CURRENT_TIMESTAMP"
    )
    connection.exec_driver_sql(
        f"""
        CREATE TABLE users__tenant_migration (
            id INTEGER NOT NULL PRIMARY KEY,
            name VARCHAR(80) NOT NULL,
            email VARCHAR(120) NOT NULL UNIQUE,
            password_hash VARCHAR(256) NOT NULL,
            role VARCHAR(24) NOT NULL DEFAULT 'business_owner',
            company_id INTEGER REFERENCES companies(id),
            is_active BOOLEAN NOT NULL DEFAULT 1,
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            CONSTRAINT ck_users_role CHECK (role IN ({_ROLES}))
        )
        """
    )
    connection.exec_driver_sql(
        f"""
        INSERT INTO users__tenant_migration
            (id, name, email, password_hash, role, company_id, is_active, created_at)
        SELECT id, name, email, password_hash,
               CASE role
                   WHEN 'business_manager' THEN 'business_owner'
                   WHEN 'analyst' THEN 'data_analyst'
                   ELSE role
               END,
               {company_expr}, {active_expr}, {created_expr}
        FROM users
        """
    )
    connection.exec_driver_sql("DROP TABLE users")
    connection.exec_driver_sql(
        "ALTER TABLE users__tenant_migration RENAME TO users"
    )
    connection.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS ix_users_company_id ON users (company_id)"
    )
    connection.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS ix_users_email ON users (email)"
    )


def _migrate_user_table(connection, dialect, legacy_company_id):
    columns = _column_names(connection, "users")
    if dialect == "sqlite":
        sql = connection.execute(
            text("SELECT sql FROM sqlite_master WHERE type='table' AND name='users'")
        ).scalar_one()
        if (
            "company_id" not in columns
            or "is_active" not in columns
            or "created_at" not in columns
            or "viewer" not in sql
        ):
            _rebuild_sqlite_users(connection, legacy_company_id)
        elif legacy_company_id:
            connection.execute(
                text(
                    "UPDATE users SET company_id = :company_id WHERE company_id IS NULL"
                ),
                {"company_id": legacy_company_id},
            )
            connection.execute(
                text(
                    "UPDATE users SET role = CASE role "
                    "WHEN 'business_manager' THEN 'business_owner' "
                    "WHEN 'analyst' THEN 'data_analyst' ELSE role END"
                )
            )
        return

    constraints = inspect(connection).get_check_constraints("users")
    if any(item.get("name") == "ck_users_role" for item in constraints):
        connection.exec_driver_sql(
            "ALTER TABLE users DROP CONSTRAINT ck_users_role"
            if dialect != "mysql"
            else "ALTER TABLE users DROP CHECK ck_users_role"
        )
    columns = _column_names(connection, "users")
    if "company_id" not in columns:
        connection.exec_driver_sql("ALTER TABLE users ADD COLUMN company_id INTEGER")
    if "is_active" not in columns:
        connection.exec_driver_sql(
            "ALTER TABLE users ADD COLUMN is_active BOOLEAN NOT NULL DEFAULT TRUE"
        )
    if "created_at" not in columns:
        connection.exec_driver_sql(
            "ALTER TABLE users ADD COLUMN created_at DATETIME DEFAULT CURRENT_TIMESTAMP"
        )
    if legacy_company_id:
        connection.execute(
            text(
                "UPDATE users SET company_id = :company_id WHERE company_id IS NULL"
            ),
            {"company_id": legacy_company_id},
        )
    connection.execute(
        text(
            "UPDATE users SET role = CASE role "
            "WHEN 'business_manager' THEN 'business_owner' "
            "WHEN 'analyst' THEN 'data_analyst' ELSE role END"
        )
    )
    connection.exec_driver_sql(
        f"ALTER TABLE users ADD CONSTRAINT ck_users_role CHECK (role IN ({_ROLES}))"
    )


def _ensure_company_foreign_key(connection, table_name, dialect):
    foreign_keys = inspect(connection).get_foreign_keys(table_name)
    if any(
        foreign_key.get("constrained_columns") == ["company_id"]
        and foreign_key.get("referred_table") == "companies"
        for foreign_key in foreign_keys
    ):
        return
    if dialect == "sqlite":
        return
    connection.exec_driver_sql(
        f'ALTER TABLE "{table_name}" ADD CONSTRAINT "fk_{table_name}_company_id" '
        "FOREIGN KEY (company_id) REFERENCES companies(id)"
    )


def _integrity_migration_applied(connection):
    tables = set(inspect(connection).get_table_names())
    if "schema_migrations" not in tables:
        return False
    return (
        connection.execute(
            text(
                "SELECT 1 FROM schema_migrations WHERE revision = :revision"
            ),
            {"revision": _INTEGRITY_REVISION},
        ).first()
        is not None
    )


def _upgrade_tenant_integrity_schema(connection):
    connection.exec_driver_sql("BEGIN IMMEDIATE")
    try:
        if _integrity_migration_applied(connection):
            connection.commit()
            return

        tables = set(inspect(connection).get_table_names())
        _integrity_migration_preflight(connection, tables)

        from .models import AuthRateLimit

        AuthRateLimit.__table__.create(connection, checkfirst=True)
        _rebuild_tenant_tables(connection)

        integrity = [
            row[0] for row in connection.exec_driver_sql("PRAGMA integrity_check")
        ]
        if integrity != ["ok"]:
            raise RuntimeError("P0.3 migration failed post-migration integrity_check.")
        foreign_key_violations = connection.exec_driver_sql(
            "PRAGMA foreign_key_check"
        ).fetchall()
        if foreign_key_violations:
            raise RuntimeError(
                "P0.3 migration failed post-migration foreign_key_check: "
                f"{len(foreign_key_violations)} violation(s)."
            )

        connection.execute(
            text(
                "INSERT INTO schema_migrations (revision, applied_at) "
                "VALUES (:revision, CURRENT_TIMESTAMP)"
            ),
            {"revision": _INTEGRITY_REVISION},
        )
        connection.commit()
    except Exception:
        connection.rollback()
        raise


def _assert_stored_object_metadata_schema(connection):
    from .models import StoredObject

    inspector = inspect(connection)
    if "stored_objects" not in set(inspector.get_table_names()):
        raise RuntimeError(
            "Temporary object metadata migration failed: stored_objects is missing."
        )

    columns = {
        column["name"]: column
        for column in inspector.get_columns("stored_objects")
    }
    required_columns = {
        "id",
        "company_id",
        "dataset_import_id",
        "created_by_user_id",
        "object_key",
        "storage_provider",
        "purpose",
        "lifecycle_status",
        "original_filename",
        "verified_content_type",
        "verified_size_bytes",
        "checksum_sha256",
        "created_at",
        "expires_at",
        "upload_completed_at",
        "import_completed_at",
        "deleted_at",
    }
    if not required_columns.issubset(columns):
        raise RuntimeError(
            "Temporary object metadata migration failed: required columns are missing."
        )
    required_nonnullable_columns = {
        "id",
        "company_id",
        "object_key",
        "storage_provider",
        "purpose",
        "lifecycle_status",
        "created_at",
        "expires_at",
    }
    optional_columns = {
        "dataset_import_id",
        "created_by_user_id",
        "original_filename",
        "verified_content_type",
        "verified_size_bytes",
        "checksum_sha256",
        "upload_completed_at",
        "import_completed_at",
        "deleted_at",
    }
    if (
        any(columns[name]["nullable"] for name in required_nonnullable_columns)
        or any(not columns[name]["nullable"] for name in optional_columns)
    ):
        raise RuntimeError(
            "Temporary object metadata migration failed: column nullability "
            "does not match the model."
        )
    expected_types = {
        "id": "VARCHAR(36)",
        "company_id": "INTEGER",
        "dataset_import_id": "INTEGER",
        "created_by_user_id": "INTEGER",
        "object_key": "VARCHAR(512)",
        "storage_provider": "VARCHAR(32)",
        "purpose": "VARCHAR(32)",
        "lifecycle_status": "VARCHAR(24)",
        "original_filename": "VARCHAR(255)",
        "verified_content_type": "VARCHAR(127)",
        "verified_size_bytes": "BIGINT",
        "checksum_sha256": "VARCHAR(64)",
        "created_at": "DATETIME",
        "expires_at": "DATETIME",
        "upload_completed_at": "DATETIME",
        "import_completed_at": "DATETIME",
        "deleted_at": "DATETIME",
    }
    if any(
        str(columns[name]["type"]).upper() != expected_type
        for name, expected_type in expected_types.items()
    ):
        raise RuntimeError(
            "Temporary object metadata migration failed: column types "
            "do not match the model."
        )
    primary_key = inspector.get_pk_constraint("stored_objects")
    if primary_key["constrained_columns"] != ["id"]:
        raise RuntimeError(
            "Temporary object metadata migration failed: the primary key is invalid."
        )

    def normalize_sql(expression):
        return " ".join(expression.lower().split())

    expected_checks = {
        constraint.name: normalize_sql(
            str(
                constraint.sqltext.compile(
                    dialect=connection.dialect,
                    compile_kwargs={"literal_binds": True},
                )
            )
        )
        for constraint in StoredObject.__table__.constraints
        if isinstance(constraint, CheckConstraint)
    }
    actual_checks = {
        constraint["name"]: normalize_sql(constraint["sqltext"])
        for constraint in inspector.get_check_constraints("stored_objects")
    }
    if any(actual_checks.get(name) != expression for name, expression in expected_checks.items()):
        raise RuntimeError(
            "Temporary object metadata migration failed: required check constraints "
            "are missing or mismatched."
        )

    foreign_keys = inspector.get_foreign_keys("stored_objects")
    actual_foreign_keys = {
        (
            foreign_key["referred_table"],
            frozenset(
                zip(
                    foreign_key["constrained_columns"],
                    foreign_key["referred_columns"],
                )
            ),
        )
        for foreign_key in foreign_keys
    }
    expected_foreign_keys = {
        ("companies", frozenset({("company_id", "id")})),
        (
            "dataset_imports",
            frozenset(
                {
                    ("company_id", "company_id"),
                    ("dataset_import_id", "id"),
                }
            ),
        ),
        (
            "users",
            frozenset(
                {
                    ("company_id", "company_id"),
                    ("created_by_user_id", "id"),
                }
            ),
        ),
    }
    if not expected_foreign_keys.issubset(actual_foreign_keys):
        raise RuntimeError(
            "Temporary object metadata migration failed: tenant-aware foreign keys "
            "are missing."
        )

    unique_groups = {
        tuple(constraint["column_names"])
        for constraint in inspector.get_unique_constraints("stored_objects")
    }
    unique_groups.update(
        tuple(index["column_names"])
        for index in inspector.get_indexes("stored_objects")
        if index["unique"]
    )
    if ("object_key",) not in unique_groups:
        raise RuntimeError(
            "Temporary object metadata migration failed: object_key must be unique."
        )

    indexes = {
        index["name"]: tuple(index["column_names"])
        for index in inspector.get_indexes("stored_objects")
    }
    expected_indexes = {
        "ix_stored_objects_company_id": ("company_id",),
        "ix_stored_objects_dataset_import_id": ("dataset_import_id",),
        "ix_stored_objects_created_by_user_id": ("created_by_user_id",),
        "ix_stored_objects_lifecycle_expires_at": (
            "lifecycle_status",
            "expires_at",
        ),
    }
    if any(indexes.get(name) != columns for name, columns in expected_indexes.items()):
        raise RuntimeError(
            "Temporary object metadata migration failed: required indexes are missing."
        )


def _upgrade_stored_object_metadata_schema(engine):
    from .models import StoredObject

    with engine.begin() as connection:
        tables = set(inspect(connection).get_table_names())
        if "schema_migrations" not in tables:
            raise RuntimeError(
                "Temporary object metadata migration requires schema_migrations."
            )
        applied = (
            connection.execute(
                text("SELECT 1 FROM schema_migrations WHERE revision = :revision"),
                {"revision": _OBJECT_METADATA_REVISION},
            ).first()
            is not None
        )
        table_exists = "stored_objects" in tables
        if not applied and not table_exists:
            StoredObject.__table__.create(connection, checkfirst=True)
            for index in StoredObject.__table__.indexes:
                index.create(bind=connection, checkfirst=True)
        _assert_stored_object_metadata_schema(connection)
        if not applied:
            connection.execute(
                text(
                    "INSERT INTO schema_migrations (revision, applied_at) "
                    "VALUES (:revision, CURRENT_TIMESTAMP)"
                ),
                {"revision": _OBJECT_METADATA_REVISION},
            )


def _upgrade_stored_object_processing_schema(engine):
    with engine.begin() as connection:
        tables = set(inspect(connection).get_table_names())
        if "stored_objects" not in tables or "schema_migrations" not in tables:
            raise RuntimeError(
                "Temporary object processing migration requires stored_objects "
                "and schema_migrations."
            )
        columns = _column_names(connection, "stored_objects")
        if "processing_lease_expires_at" not in columns:
            connection.exec_driver_sql(
                "ALTER TABLE stored_objects "
                "ADD COLUMN processing_lease_expires_at DATETIME"
            )
        if "processing_claim_id" not in columns:
            connection.exec_driver_sql(
                "ALTER TABLE stored_objects ADD COLUMN processing_claim_id VARCHAR(36)"
            )
        if "processing_attempts" not in columns:
            connection.exec_driver_sql(
                "ALTER TABLE stored_objects "
                "ADD COLUMN processing_attempts INTEGER NOT NULL DEFAULT 0"
            )
        indexes = {
            index["name"] for index in inspect(connection).get_indexes("stored_objects")
        }
        if "ix_stored_objects_processing_lease" not in indexes:
            connection.exec_driver_sql(
                "CREATE INDEX ix_stored_objects_processing_lease "
                "ON stored_objects (lifecycle_status, processing_lease_expires_at)"
            )
        applied = connection.execute(
            text("SELECT 1 FROM schema_migrations WHERE revision = :revision"),
            {"revision": _OBJECT_PROCESSING_REVISION},
        ).first()
        if not applied:
            connection.execute(
                text(
                    "INSERT INTO schema_migrations (revision, applied_at) "
                    "VALUES (:revision, CURRENT_TIMESTAMP)"
                ),
                {"revision": _OBJECT_PROCESSING_REVISION},
            )


def _upgrade_stored_object_reconciliation_schema(engine):
    with engine.begin() as connection:
        tables = set(inspect(connection).get_table_names())
        if "stored_objects" not in tables or "schema_migrations" not in tables:
            raise RuntimeError(
                "Temporary object reconciliation migration requires stored_objects "
                "and schema_migrations."
            )
        if "cleanup_reconciled_at" not in _column_names(connection, "stored_objects"):
            connection.exec_driver_sql(
                "ALTER TABLE stored_objects ADD COLUMN cleanup_reconciled_at DATETIME"
            )
        indexes = {
            index["name"] for index in inspect(connection).get_indexes("stored_objects")
        }
        if "ix_stored_objects_cleanup_reconciliation" not in indexes:
            connection.exec_driver_sql(
                "CREATE INDEX ix_stored_objects_cleanup_reconciliation "
                "ON stored_objects "
                "(lifecycle_status, cleanup_reconciled_at, deleted_at)"
            )
        applied = connection.execute(
            text("SELECT 1 FROM schema_migrations WHERE revision = :revision"),
            {"revision": _OBJECT_RECONCILIATION_REVISION},
        ).first()
        if not applied:
            connection.execute(
                text(
                    "INSERT INTO schema_migrations (revision, applied_at) "
                    "VALUES (:revision, CURRENT_TIMESTAMP)"
                ),
                {"revision": _OBJECT_RECONCILIATION_REVISION},
            )


def upgrade_tenant_schema(engine):
    """Apply the tenant foundation once and assign pre-existing rows to a legacy tenant."""
    dialect = engine.dialect.name
    if dialect != "sqlite":
        raise RuntimeError(
            "P0.3 tenant integrity migration is implemented for SQLite only; "
            "no non-SQLite migration was applied."
        )
    with engine.connect() as connection:
        connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
        connection.commit()

        try:
            existing_tables = set(inspect(connection).get_table_names())
            foundation_applied = False
            if "schema_migrations" in existing_tables:
                foundation_applied = (
                    connection.execute(
                        text(
                            "SELECT 1 FROM schema_migrations WHERE revision = :revision"
                        ),
                        {"revision": _REVISION},
                    ).first()
                    is not None
                )
            if not foundation_applied:
                _assert_unambiguous_legacy_ownership(connection, existing_tables)
            connection.commit()

            with connection.begin():
                connection.exec_driver_sql(
                    "CREATE TABLE IF NOT EXISTS schema_migrations "
                    "(revision VARCHAR(80) PRIMARY KEY, applied_at DATETIME NOT NULL)"
                )
                applied = connection.execute(
                    text(
                        "SELECT 1 FROM schema_migrations WHERE revision = :revision"
                    ),
                    {"revision": _REVISION},
                ).first()
                if not applied:
                    tables = set(inspect(connection).get_table_names())
                    has_legacy_rows = _has_legacy_rows(connection, tables)
                    company_row = connection.execute(
                        text(
                            "SELECT id FROM companies WHERE slug = 'legacy-workspace'"
                        )
                    ).first()
                    legacy_company_id = (
                        int(company_row.id)
                        if company_row
                        else (
                            _create_legacy_company(connection)
                            if has_legacy_rows
                            else None
                        )
                    )

                    if "users" in tables:
                        _migrate_user_table(connection, dialect, legacy_company_id)
                        _copy_legacy_users(
                            connection, legacy_company_id, tables
                        )

                    for table_name in _TENANT_TABLES:
                        if table_name not in tables:
                            continue
                        if table_name == "users":
                            _ensure_company_foreign_key(
                                connection, table_name, dialect
                            )
                            continue
                        columns = _column_names(connection, table_name)
                        if "company_id" not in columns:
                            suffix = (
                                " INTEGER REFERENCES companies(id)"
                                if dialect == "sqlite"
                                else " INTEGER NULL"
                            )
                            connection.exec_driver_sql(
                                f'ALTER TABLE "{table_name}" ADD COLUMN company_id{suffix}'
                            )
                        if legacy_company_id:
                            connection.execute(
                                text(
                                    f'UPDATE "{table_name}" SET company_id = :company_id '
                                    "WHERE company_id IS NULL"
                                ),
                                {"company_id": legacy_company_id},
                            )
                        _ensure_company_foreign_key(
                            connection, table_name, dialect
                        )
                        index_name = f"ix_{table_name}_company_id"
                        indexes = {
                            item["name"]
                            for item in inspect(connection).get_indexes(table_name)
                        }
                        if index_name not in indexes:
                            connection.exec_driver_sql(
                                f'CREATE INDEX "{index_name}" ON "{table_name}" (company_id)'
                            )

                    if legacy_company_id and "subscriptions" in tables:
                        connection.execute(
                            text(
                                "INSERT INTO subscriptions "
                                "(company_id, plan, status, created_at, updated_at) "
                                "SELECT :company_id, 'free', 'active', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP "
                                "WHERE NOT EXISTS (SELECT 1 FROM subscriptions WHERE company_id = :company_id)"
                            ),
                            {"company_id": legacy_company_id},
                        )

                    connection.execute(
                        text(
                            "INSERT INTO schema_migrations (revision, applied_at) "
                            "VALUES (:revision, CURRENT_TIMESTAMP)"
                        ),
                        {"revision": _REVISION},
                    )
            _upgrade_tenant_integrity_schema(connection)
        finally:
            if connection.in_transaction():
                connection.rollback()
            connection.exec_driver_sql("PRAGMA foreign_keys=ON")
            connection.commit()
    _upgrade_stored_object_metadata_schema(engine)
    _upgrade_stored_object_processing_schema(engine)
    _upgrade_stored_object_reconciliation_schema(engine)
